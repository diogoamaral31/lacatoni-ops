"""ADR-0006 / PE-210 (primeira versão): a proposta aprovada vira encomenda de produção; o que se conclui numa área
liberta-se logo na seguinte, tamanho a tamanho; os transferes são por encomenda e abrem as Aplicações; quando tudo
está embalado, a proposta fica pronta a faturar (`a_registar_sage`)."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from lacatoni_ops import producao
from lacatoni_ops.catalogo import AcaoValidacao, ArtigoSage, importar_artigos
from lacatoni_ops.comercial import (
    Decisao,
    EstadoProposta,
    Personalizacao,
    adicionar_linha,
    cancelar_proposta,
    criar_versao,
    decidir_versao,
    enviar_versao,
    estado_proposta_db,
    gerar_skus_da_versao,
    validar_skus_das_versoes,
)
from lacatoni_ops.comunicacao import CanalInApp
from lacatoni_ops.platform.authz import Papel, Recusado
from lacatoni_ops.worker.ciclo import ciclo
from tests.helpers import novo_utilizador
from tests.integration.test_geracao_skus import Fluxo
from tests.integration.test_lote3 import armazem

pytestmark = pytest.mark.db


def aprovada(conn: psycopg.Connection, processo: str = "sublimado") -> Fluxo:
    """Proposta aprovada com dois artigos novos (M e L, 5 de cada) e os SKUs validados: em produção."""
    f = Fluxo(conn)
    conn.execute("UPDATE malha SET processo_padrao = %s WHERE codigo = 'MA'", (processo,))
    f.aprovar()
    ids = gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    validar_skus_das_versoes(conn, sku_ids=list(ids.values()), acao=AcaoValidacao.APROVAR,
                             validador=novo_utilizador(conn, Papel.VALIDADOR_SKU))
    return f


def personalizada(conn: psycopg.Connection) -> Fluxo:
    """v2 com um artigo do Sage de corte (CO), 2 peças e 4 personalizações (2 nomes e 2 números)."""
    f = Fluxo(conn)
    decidir_versao(conn, versao_id=f.vid, decisao=Decisao.NAO_APROVAR, autor=f.ana, evidencia="x")
    v2 = criar_versao(conn, proposta_id=f.pid, autor=f.ana)
    conn.execute("DELETE FROM proposta_linha WHERE versao_id = %s", (v2,))
    row = conn.execute("INSERT INTO sku (codigo) VALUES ('26LC012COAZBRXL') RETURNING id").fetchone()
    assert row
    importar_artigos(conn, [ArtigoSage("26LC012COAZBRXL", "PACAB")])
    adicionar_linha(conn, versao_id=v2, linha_key="a", cor="AZBR", tamanho="XL", qtd=2, preco_unit=Decimal("9.50"),
                    sku_id=row[0], personalizacoes=[
                        Personalizacao("NOME", "Rui"), Personalizacao("NUMC", "7"), Personalizacao("NOME", "Zé"),
                        Personalizacao("NUMC", "8")])
    enviar_versao(conn, versao_id=v2, autor=f.ana, email_envio_id="<v2@y>")
    decidir_versao(conn, versao_id=v2, decisao=Decisao.APROVAR, autor=f.ana, evidencia="ok")
    f.vid = v2
    return f


def ops(conn: psycopg.Connection, oid: int) -> dict[tuple[str, str], int]:
    """(tamanho ou 'encomenda', área) -> id da operação."""
    return {(t or "encomenda", a): int(i) for i, t, a in conn.execute(
        "SELECT o.id, i.tamanho, o.area FROM operacao o LEFT JOIN ordem_item i ON i.id = o.item_id"
        " WHERE o.ordem_id = %s ORDER BY i.tamanho, o.passo", (oid,))}


def disponivel(conn: psycopg.Connection, area: str) -> dict[str, int]:
    return {(c.tamanho or "encomenda"): c.disponivel for c in producao.carteira(conn, area)}


def test_an_approved_proposal_becomes_a_production_order_with_one_item_per_line(conn: psycopg.Connection) -> None:
    f = aprovada(conn)
    assert estado_proposta_db(conn, f.pid) == EstadoProposta.EM_PRODUCAO
    oid = producao.lancar(conn, f.pid)
    assert oid is not None and producao.lancar(conn, f.pid) == oid              # repetir não duplica
    itens = conn.execute("SELECT tamanho, qtd, roteiro, personalizado FROM ordem_item WHERE ordem_id = %s"
                         " ORDER BY tamanho", (oid,)).fetchall()
    assert itens == [("TL", 5, "sublimado", False), ("TM", 5, "sublimado", False)]
    areas = [a for (a,) in conn.execute("SELECT o.area FROM operacao o JOIN ordem_item i ON i.id = o.item_id"
                                        " WHERE i.tamanho = 'TM' ORDER BY o.passo")]
    assert areas == ["design", "impressao", "calandra", "corte_posicional", "envio_confeccao", "confeccao",
                     "embalamento"]                                             # sem personalizações: sem Aplicações
    assert [o.prioridade for o in producao.ordens(conn)] == [1]


def test_routes_come_from_the_catalogue_and_from_the_code(conn: psycopg.Connection) -> None:
    f = aprovada(conn, processo="merchandise")
    oid = producao.lancar(conn, f.pid)
    assert oid
    assert {r for (r,) in conn.execute("SELECT roteiro FROM ordem_item WHERE ordem_id = %s", (oid,))} == {"mercadoria"}
    g = personalizada(conn)                                                      # malha CO fora do catálogo
    oid2 = producao.lancar(conn, g.pid)
    assert conn.execute("SELECT roteiro, personalizado FROM ordem_item WHERE ordem_id = %s",
                        (oid2,)).fetchone() == ("corte", True)
    assert producao.roteiro(processo=None, malha="CO", categoria="MERC") == "mercadoria"
    assert producao.roteiro(processo=None, malha="CO", categoria="PACAB") == "corte"
    assert producao.roteiro(processo=None, malha="PO", categoria=None) == "sublimado"


def test_what_is_finished_in_one_area_is_released_in_the_next_size_by_size(conn: psycopg.Connection) -> None:
    f = aprovada(conn)
    oid = producao.lancar(conn, f.pid)
    assert oid
    o = ops(conn, oid)
    rui = novo_utilizador(conn, Papel.PRODUCAO)
    assert disponivel(conn, "design") == {"TM": 5, "TL": 5}
    assert disponivel(conn, "impressao") == {}
    producao.concluir(conn, operacao_id=o[("TM", "design")], qtd=3, autor=rui)
    assert disponivel(conn, "design") == {"TM": 2, "TL": 5}
    assert disponivel(conn, "impressao") == {"TM": 3}
    with pytest.raises(ValueError, match="disponível"):
        producao.concluir(conn, operacao_id=o[("TM", "impressao")], qtd=4, autor=rui)
    with pytest.raises(ValueError):
        producao.concluir(conn, operacao_id=o[("TM", "impressao")], qtd=0, autor=rui)
    with pytest.raises(Recusado):
        producao.concluir(conn, operacao_id=o[("TM", "impressao")], qtd=1, autor=f.ana)


def test_transfers_are_per_order_and_open_the_applications(conn: psycopg.Connection) -> None:
    f = personalizada(conn)
    oid = producao.lancar(conn, f.pid)
    assert oid
    o = ops(conn, oid)
    rui = novo_utilizador(conn, Papel.PRODUCAO)
    assert conn.execute("SELECT necessaria FROM operacao WHERE id = %s", (o[("encomenda", "transferes")],)
                        ).fetchone() == (4,)
    for area in ("design", "corte_estendimento", "envio_confeccao", "confeccao"):
        producao.concluir(conn, operacao_id=o[("XL", area)], qtd=2, autor=rui)
    assert disponivel(conn, "aplicacoes") == {}                                  # faltam os transferes
    producao.concluir(conn, operacao_id=o[("encomenda", "transferes")], qtd=3, autor=rui)
    assert disponivel(conn, "aplicacoes") == {}
    producao.concluir(conn, operacao_id=o[("encomenda", "transferes")], qtd=1, autor=rui)
    assert disponivel(conn, "aplicacoes") == {"XL": 2}


def test_packing_everything_makes_the_proposal_ready_to_invoice(conn: psycopg.Connection) -> None:
    f = aprovada(conn, processo="merchandise")
    oid = producao.lancar(conn, f.pid)
    assert oid
    rui = novo_utilizador(conn, Papel.PRODUCAO)
    o = ops(conn, oid)
    for t in ("TM", "TL"):
        for area in ("compras", "armazem", "embalamento"):
            assert estado_proposta_db(conn, f.pid) == EstadoProposta.EM_PRODUCAO
            producao.concluir(conn, operacao_id=o[(t, area)], qtd=5, autor=rui)
    assert conn.execute("SELECT estado FROM ordem_producao WHERE id = %s", (oid,)).fetchone() == ("concluida",)
    assert estado_proposta_db(conn, f.pid) == EstadoProposta.A_REGISTAR_SAGE
    assert conn.execute("SELECT de, para FROM evento WHERE tipo = 'producao_concluida' AND proposta_id = %s",
                        (f.pid,)).fetchone() == ("em_producao", "a_registar_sage")
    assert producao.ordens(conn)[0].estado == "concluida"


def test_a_correction_is_a_reversal_with_a_reason_and_only_if_nothing_moved_on(conn: psycopg.Connection) -> None:
    f = aprovada(conn)
    oid = producao.lancar(conn, f.pid)
    assert oid
    o = ops(conn, oid)
    rui = novo_utilizador(conn, Papel.PRODUCAO)
    m1 = producao.concluir(conn, operacao_id=o[("TM", "design")], qtd=3, autor=rui)
    producao.concluir(conn, operacao_id=o[("TM", "impressao")], qtd=2, autor=rui)
    with pytest.raises(ValueError, match="avançaram"):
        producao.reverter(conn, movimento_id=m1, motivo="engano", autor=rui)
    m2 = producao.concluir(conn, operacao_id=o[("TL", "design")], qtd=4, autor=rui)
    with pytest.raises(ValueError, match="motivo"):
        producao.reverter(conn, movimento_id=m2, motivo=" ", autor=rui)
    r = producao.reverter(conn, movimento_id=m2, motivo="contei mal", autor=rui)
    assert disponivel(conn, "design")["TL"] == 5
    with pytest.raises(ValueError):
        producao.reverter(conn, movimento_id=m2, motivo="outra vez", autor=rui)
    with pytest.raises(ValueError):
        producao.reverter(conn, movimento_id=r, motivo="reverter a reversão", autor=rui)
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE movimento_producao SET qtd = 1 WHERE id = %s", (m2,))


def test_a_new_approved_version_suspends_the_old_order(conn: psycopg.Connection) -> None:
    f = personalizada(conn)
    antiga = producao.lancar(conn, f.pid)
    v3 = criar_versao(conn, proposta_id=f.pid, autor=f.ana)
    enviar_versao(conn, versao_id=v3, autor=f.ana, email_envio_id="<v3@y>")
    assert producao.lancar(conn, f.pid) == antiga                               # alteração em curso: nada muda
    decidir_versao(conn, versao_id=v3, decisao=Decisao.APROVAR, autor=f.ana, evidencia="ok")
    nova = producao.lancar(conn, f.pid)
    assert nova and nova != antiga
    assert conn.execute("SELECT estado, motivo FROM ordem_producao WHERE id = %s", (antiga,)).fetchone() == (
        "suspensa", "substituída pela versão 3")
    assert [o.id for o in producao.ordens(conn) if o.estado == "em_curso"] == [nova]


def test_planning_reorders_the_global_queue(conn: psycopg.Connection) -> None:
    ids = []
    for _ in range(3):
        oid = producao.lancar(conn, aprovada(conn).pid)
        assert oid
        ids.append(oid)
    marta = novo_utilizador(conn, Papel.PLANEAMENTO)
    producao.mover(conn, ordem_id=ids[2], posicao=1, autor=marta)
    assert [o.id for o in producao.ordens(conn)] == [ids[2], ids[0], ids[1]]
    assert [o.prioridade for o in producao.ordens(conn)] == [1, 2, 3]
    with pytest.raises(Recusado):
        producao.mover(conn, ordem_id=ids[0], posicao=1, autor=novo_utilizador(conn, Papel.PRODUCAO))


def test_the_worker_launches_what_is_missing(conn: psycopg.Connection) -> None:
    f, g = aprovada(conn), aprovada(conn)
    assert producao.lancar_pendentes(conn) == 2
    assert producao.lancar_pendentes(conn) == 0
    assert {o.proposta_id for o in producao.ordens(conn)} == {f.pid, g.pid}


def test_cancelling_the_proposal_suspends_its_order(conn: psycopg.Connection) -> None:
    f, g = aprovada(conn), aprovada(conn)
    oid, outra = producao.lancar(conn, f.pid), producao.lancar(conn, g.pid)
    assert oid and outra
    cancelar_proposta(conn, proposta_id=f.pid, motivo="o cliente desistiu", autor=f.ana)
    assert producao.lancar(conn, f.pid) is None
    assert conn.execute("SELECT estado, motivo FROM ordem_producao WHERE id = %s", (oid,)).fetchone() \
        == ("suspensa", "proposta cancelada: o cliente desistiu")
    assert [(o.id, o.prioridade) for o in producao.ordens(conn) if o.estado == "em_curso"] == [(outra, 1)]
    assert disponivel(conn, "design") == {"TM": 5, "TL": 5}                     # só a outra encomenda


def test_the_worker_suspends_the_orders_of_cancelled_proposals(conn: psycopg.Connection) -> None:
    f = aprovada(conn)
    oid = producao.lancar(conn, f.pid)
    cancelar_proposta(conn, proposta_id=f.pid, motivo="desistiu", autor=f.ana)
    assert producao.lancar_pendentes(conn) == 1
    assert conn.execute("SELECT estado FROM ordem_producao WHERE id = %s", (oid,)).fetchone() == ("suspensa",)
    assert producao.lancar_pendentes(conn) == 0


def test_the_worker_cycle_launches_production_before_the_sage(conn: psycopg.Connection, tmp_path: Path) -> None:
    f = aprovada(conn)
    r = ciclo(conn, canal=CanalInApp(conn), armazem=armazem(tmp_path))
    assert r is not None and r.erros == [] and r.lancadas == 1
    assert [o.proposta_id for o in producao.ordens(conn)] == [f.pid]
