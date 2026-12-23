"""PE-201: a fila de comandos para o Sage nasce na mesma transação que o estado `a_registar_sage` (pronta a
faturar: produção concluída, ADR-0006). Aqui com a opção B (`sage.documento_pela_api`): também leva a encomenda."""
from __future__ import annotations

from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import producao, sage
from lacatoni_ops.catalogo import AcaoValidacao, ArtigoSage, importar_artigos
from lacatoni_ops.comercial import (
    Decisao,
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
from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.platform.flags import set_flag
from tests.helpers import novo_utilizador, produzir
from tests.integration.test_geracao_skus import Fluxo
from tests.integration.test_web_api import api, h
from tests.sage_falso import ligar_escrita

pytestmark = pytest.mark.db
__all__ = ["api"]


def pronta(conn: psycopg.Connection, codigo_sage: str | None = "C001") -> Fluxo:
    """Uma proposta aprovada, com os SKUs validados e a produção feita: em `a_registar_sage`, ainda sem comandos."""
    f = Fluxo(conn)
    conn.execute("UPDATE cliente SET codigo_sage = %s WHERE id = (SELECT cliente_id FROM proposta WHERE id = %s)",
                 (codigo_sage and f"{codigo_sage}{f.pid}", f.pid))
    f.aprovar()
    ids = gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    validar_skus_das_versoes(conn, sku_ids=list(ids.values()), acao=AcaoValidacao.APROVAR,
                             validador=novo_utilizador(conn, Papel.VALIDADOR_SKU))
    set_flag(conn, "sage.documento_pela_api", True, autor="teste")
    produzir(conn, f.pid)
    return f


def comandos(conn: psycopg.Connection, pid: int) -> list[tuple[str, str, str]]:
    return [(r[0], r[1], r[2]) for r in conn.execute(
        "SELECT tipo, referencia, estado FROM sage_comando WHERE proposta_id = %s ORDER BY seq", (pid,))]


def test_commands_follow_the_order_of_dependencies(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    f = pronta(conn)
    r = sage.sincronizar_comandos(conn, f.pid)
    assert (r.criados, r.bloqueio) == (6, None)
    refs = [c[1] for c in comandos(conn, f.pid)]
    assert [len(x) for x in refs[:5]] == [7, 9, 13, 15, 15] and refs[5].endswith("/1")
    deps = {a: b for a, b in conn.execute(
        "SELECT c.referencia, array_agg(d.referencia ORDER BY d.seq) FROM sage_comando c"
        " JOIN sage_comando_dependencia x ON x.comando_id = c.id JOIN sage_comando d ON d.id = x.depende_de"
        " GROUP BY c.referencia")}
    assert deps == {refs[1]: [refs[0]], refs[2]: [refs[1]], refs[3]: [refs[2]], refs[4]: [refs[2]],
                    refs[5]: [refs[3], refs[4]]}
    chaves = [r[0] for r in conn.execute("SELECT idempotency_key FROM sage_comando ORDER BY seq")]
    numero = refs[5].rsplit("/", 1)[0]
    assert chaves[0] == f"{numero}/1/CRIAR_ARTIGO/{refs[0]}"
    assert sage.sincronizar_comandos(conn, f.pid).criados == 0                  # repetir não duplica


def test_the_order_has_the_lines_prices_and_personalisations(conn: psycopg.Connection,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    f = Fluxo(conn)
    conn.execute("UPDATE cliente SET codigo_sage = 'C77'")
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
    set_flag(conn, "sage.documento_pela_api", True, autor="teste")
    produzir(conn, f.pid)
    assert sage.sincronizar_comandos(conn, f.pid).criados == 1                  # o artigo já existe no Sage
    row = conn.execute("SELECT payload FROM sage_comando").fetchone()
    assert row and row[0]["cliente_sage"] == "C77" and row[0]["ref_externa"].endswith("/2")
    assert [(x["ordem"], x["tipo"], x["codigo"], x["qtd"], x.get("valor")) for x in row[0]["linhas"]] == [
        (1, "artigo", "26LC012COAZBRXL", 2, None), (2, "personalizacao", "NOME", 1, "Rui"),
        (3, "personalizacao", "NUMC", 1, "7"), (4, "personalizacao", "NOME", 1, "Zé"),
        (5, "personalizacao", "NUMC", 1, "8")]
    assert Decimal(row[0]["linhas"][0]["preco_unit"]) == Decimal("9.5")


def test_off_by_default_and_blocked_without_customer_code_or_signer(conn: psycopg.Connection,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    f = pronta(conn, codigo_sage=None)
    assert sage.sincronizar_comandos(conn, f.pid) == sage.Sincronizacao()       # desligada: nada acontece
    assert sage.bloqueio_do_registo(conn, f.pid) is None
    set_flag(conn, "sage.escrita", True, autor="teste")
    r = sage.sincronizar_comandos(conn, f.pid)
    assert r.criados == 0 and r.bloqueio and "código Sage" in r.bloqueio
    conn.execute("UPDATE cliente SET codigo_sage = 'C9'")
    r = sage.sincronizar_comandos(conn, f.pid)
    assert r.criados == 0 and r.bloqueio and "KMS" in r.bloqueio                # sem quem assine, não se enfileira
    assert comandos(conn, f.pid) == []
    ligar_escrita(conn, monkeypatch)
    assert sage.sincronizar_pendentes(conn) == 6                               # o worker apanha as que ficaram para trás
    assert sage.sincronizar_pendentes(conn) == 0


def test_a_shared_article_is_created_once_and_survives_the_other_proposal(conn: psycopg.Connection,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    f, g = pronta(conn), pronta(conn)
    cod = conn.execute("SELECT s.codigo FROM linha_sku ls JOIN sku s ON s.id = ls.sku_id JOIN proposta_linha l"
                       " ON l.id = ls.linha_id WHERE l.versao_id = %s ORDER BY s.codigo", (f.vid,)).fetchall()
    # a segunda proposta usa exatamente os artigos da primeira
    conn.execute("SET session_replication_role = replica")
    for (lid,), (c,) in zip(conn.execute("SELECT l.id FROM proposta_linha l JOIN linha_sku ls ON ls.linha_id = l.id"
                                         " JOIN sku s ON s.id = ls.sku_id WHERE l.versao_id = %s ORDER BY s.codigo",
                                         (g.vid,)).fetchall(), cod, strict=True):
        conn.execute("UPDATE linha_sku SET sku_id = (SELECT id FROM sku WHERE codigo = %s) WHERE linha_id = %s", (c, lid))
    conn.execute("SET session_replication_role = origin")
    assert sage.sincronizar_comandos(conn, f.pid).criados == 6
    assert sage.sincronizar_comandos(conn, g.pid).criados == 1                  # só a encomenda
    criar_versao(conn, proposta_id=f.pid, autor=f.ana)                          # pronta a faturar já não se cancela:
    cancelar_proposta(conn, proposta_id=f.pid, motivo="x", autor=f.ana)         # só depois de pedir alteração (C04)
    assert sage.sincronizar_comandos(conn, f.pid).cancelados == 1               # os artigos fazem falta à outra
    assert {e for _, _, e in comandos(conn, f.pid)[:5]} == {"PENDENTE"}
    criar_versao(conn, proposta_id=g.pid, autor=g.ana)
    cancelar_proposta(conn, proposta_id=g.pid, motivo="x", autor=g.ana)
    sage.sincronizar_comandos(conn, g.pid)
    assert sage.sincronizar_comandos(conn, f.pid).cancelados == 5


def test_a_new_approved_version_replaces_the_waiting_commands(conn: psycopg.Connection,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    f = pronta(conn)
    sage.sincronizar_comandos(conn, f.pid)
    v2 = criar_versao(conn, proposta_id=f.pid, autor=f.ana)
    sage.sincronizar_comandos(conn, f.pid)
    assert {c[2] for c in comandos(conn, f.pid)} == {"PENDENTE"}                # só muda quando a nova for aprovada
    enviar_versao(conn, versao_id=v2, autor=f.ana, email_envio_id="<v2@y>")
    decidir_versao(conn, versao_id=v2, decisao=Decisao.APROVAR, autor=f.ana, evidencia="ok")
    gerar_skus_da_versao(conn, versao_id=v2, verificacao_sage_ok=True)
    assert estado_proposta_db(conn, f.pid) == "em_producao"
    conn.execute("UPDATE sage_comando SET estado = 'EXECUTANDO', lease_ate = now() + interval '5 min'"
                 " WHERE tipo = 'CRIAR_ENCOMENDA'")
    assert sage.sincronizar_comandos(conn, f.pid) == sage.Sincronizacao()      # em voo: os artigos de que depende ficam
    produzir(conn, f.pid)
    r = sage.sincronizar_comandos(conn, f.pid)
    assert r.criados == 0 and r.bloqueio and "resultado" in r.bloqueio          # o que está em voo espera-se
    conn.execute("UPDATE sage_comando SET estado = 'PENDENTE', lease_ate = NULL WHERE tipo = 'CRIAR_ENCOMENDA'")
    r = sage.sincronizar_comandos(conn, f.pid)
    assert (r.criados, r.cancelados) == (6, 6)


def test_over_http_the_end_of_production_and_the_commands_are_one_transaction(
        api: TestClient, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    set_flag(conn, "sage.documento_pela_api", True, autor="teste")
    f = Fluxo(conn)
    conn.execute("UPDATE cliente SET codigo_sage = 'C1'")
    f.aprovar()
    ids = list(gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True).values())
    val = novo_utilizador(conn, Papel.VALIDADOR_SKU)
    assert api.post("/api/skus/validar", headers=h(val.id), json={"ids": ids, "acao": "aprovado"}).status_code == 200
    assert comandos(conn, f.pid) == [] and estado_proposta_db(conn, f.pid) == "em_producao"   # nada vai para o Sage
    [ordem] = [o for o in producao.ordens(conn) if o.proposta_id == f.pid]                    # mas nasce a encomenda
    rui = novo_utilizador(conn, Papel.PRODUCAO)
    *antes, (ultima, n) = conn.execute("SELECT id, necessaria FROM operacao WHERE ordem_id = %s"
                                       " ORDER BY item_id NULLS FIRST, passo", (ordem.id,)).fetchall()
    for op, q in antes:
        producao.concluir(conn, operacao_id=op, qtd=q, autor=rui)

    class Avariado:
        def assinar(self, **_: object) -> str:
            raise ValueError("o KMS respondeu mal")
    with monkeypatch.context() as m:
        m.setattr("lacatoni_ops.sage.comandos.assinador_do_ambiente", Avariado)
        r = api.post(f"/api/producao/operacoes/{ultima}/concluir", headers=h(rui.id), json={"qtd": n})
        assert r.status_code == 422
    assert comandos(conn, f.pid) == [] and estado_proposta_db(conn, f.pid) == "em_producao"
    assert conn.execute("SELECT concluida FROM operacao WHERE id = %s", (ultima,)).fetchone() == (0,)

    r = api.post(f"/api/producao/operacoes/{ultima}/concluir", headers=h(rui.id), json={"qtd": n})
    assert r.status_code == 201 and r.json()["estado"] == "a_registar_sage"
    assert len(comandos(conn, f.pid)) == 6


def test_the_owner_sees_why_it_is_stuck(api: TestClient, conn: psycopg.Connection,
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    f = pronta(conn, codigo_sage=None)
    r = api.get(f"/api/propostas/{f.pid}", headers=h(f.ana.id)).json()
    assert "código Sage" in r["sage_bloqueio"]


def test_the_app_cannot_rewrite_a_command(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    f = pronta(conn)
    sage.sincronizar_comandos(conn, f.pid)
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE sage_comando SET payload = '{}'")
    with pytest.raises(psycopg.errors.UniqueViolation):                         # um só escritor (D22)
        conn.execute("UPDATE sage_comando SET estado = 'EXECUTANDO', lease_ate = now()")
