"""PE-108: pipeline comercial (estado em lote, espera, realce, filtros, paginação, desempenho)."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import psycopg
import pytest

from lacatoni_ops.comercial import (
    Decisao,
    adicionar_linha,
    cancelar_proposta,
    criar_proposta,
    criar_versao,
    decidir_versao,
    enviar_versao,
)
from lacatoni_ops.comercial.eventos import emitir_evento
from lacatoni_ops.design import estado_proposta, estados_em_lote
from lacatoni_ops.pipeline import Nivel, definir_limiar, limiares, nivel_de, pipeline
from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from lacatoni_ops.platform.calendario import horas_uteis_entre
from tests.helpers import novo_cliente, novo_pedido_artigo, novo_sku, novo_utilizador, produzir

pytestmark = pytest.mark.db


def proposta(conn: psycopg.Connection, dono: Utilizador, cliente: int | None = None, *,
             artigo_novo: bool = False) -> tuple[int, int]:
    pid = criar_proposta(conn, cliente_id=cliente or novo_cliente(conn), comercial=dono).id
    vid = criar_versao(conn, proposta_id=pid, autor=dono)
    adicionar_linha(conn, versao_id=vid, linha_key="k", cor="AZBR", tamanho="M", qtd=5, preco_unit=Decimal(9),
                    **({"pedido_artigo_id": novo_pedido_artigo(conn)} if artigo_novo else {"sku_id": novo_sku(conn)}))
    return pid, vid


def enviar(conn: psycopg.Connection, dono: Utilizador, vid: int) -> None:
    enviar_versao(conn, versao_id=vid, autor=dono, email_envio_id=f"<m{vid}@x>")


def test_batch_states_match_the_one_by_one_derivation(conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    p1, _ = proposta(conn, ana)                                   # em_preparacao
    p2, _ = proposta(conn, ana, artigo_novo=True)                 # aguarda_design
    p3, v3 = proposta(conn, ana)
    enviar(conn, ana, v3)                                         # aguarda_cliente
    p4, v4 = proposta(conn, ana)
    enviar(conn, ana, v4)
    decidir_versao(conn, versao_id=v4, decisao=Decisao.APROVAR, autor=ana, evidencia="ok")  # em_producao
    p5, _ = proposta(conn, ana)
    cancelar_proposta(conn, proposta_id=p5, motivo="x", autor=ana)  # cancelada
    p6, _ = proposta(conn, ana, artigo_novo=True)
    ids = [p1, p2, p3, p4, p5, p6]
    lote = estados_em_lote(conn, ids)
    assert lote == {i: estado_proposta(conn, i) for i in ids}
    assert len({e.value for e in lote.values()}) >= 5


def test_pipeline_shows_state_who_waits_and_working_hours(conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    cli = novo_cliente(conn)
    pid, vid = proposta(conn, ana, cli)
    enviar(conn, ana, vid)
    # força o último evento para sexta 10:00 (Lisboa, UTC+0 em janeiro) e mede na segunda 10:00
    sexta = datetime(2027, 1, 8, 10, 0, tzinfo=UTC)
    conn.execute("ALTER TABLE evento DISABLE TRIGGER evento_no_update_delete")
    conn.execute("UPDATE evento SET ocorrido_em = %s WHERE proposta_id = %s", (sexta, pid))
    conn.execute("ALTER TABLE evento ENABLE TRIGGER evento_no_update_delete")
    segunda = datetime(2027, 1, 11, 10, 0, tzinfo=UTC)
    [linha] = pipeline(conn, ana, agora=segunda).itens
    nome_cliente = conn.execute("SELECT nome FROM cliente WHERE id = %s", (cli,)).fetchone()
    assert nome_cliente and linha.estado == "aguarda_cliente" and linha.espera_de == nome_cliente[0]
    assert linha.id == pid and linha.horas_uteis == round(horas_uteis_entre(sexta, segunda), 1)
    assert linha.horas_uteis == 9.0                                              # sex 10:00–18:00 (8 h) + seg 09:00–10:00 (1 h)
    assert linha.nivel == Nivel.OK


def test_level_follows_configurable_thresholds(conn: psycopg.Connection) -> None:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    lim = limiares(conn)["aguarda_cliente"]
    assert nivel_de(lim.atencao_h - 0.1, lim) == Nivel.OK
    assert nivel_de(lim.atencao_h, lim) == Nivel.ATENCAO
    assert nivel_de(lim.critico_h, lim) == Nivel.CRITICO
    definir_limiar(conn, autor=adm, estado="aguarda_cliente", atencao_h=1, critico_h=2)
    assert limiares(conn)["aguarda_cliente"].critico_h == 2
    with pytest.raises(ValueError):
        definir_limiar(conn, autor=adm, estado="aguarda_cliente", atencao_h=5, critico_h=5)
    with pytest.raises(ValueError):
        definir_limiar(conn, autor=adm, estado="cancelada", atencao_h=1, critico_h=2)
    with pytest.raises(Recusado):
        definir_limiar(conn, autor=novo_utilizador(conn, Papel.COMERCIAL), estado="aguarda_cliente",
                       atencao_h=1, critico_h=2)
    assert conn.execute("SELECT count(*) FROM auditoria WHERE objeto_tipo = 'pipeline_limiar'").fetchone() == (1,)


def test_only_active_proposals_and_commercial_sees_only_own(conn: psycopg.Connection) -> None:
    ana, rui = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.COMERCIAL)
    des = novo_utilizador(conn, Papel.DESIGN)
    p_ana, _ = proposta(conn, ana)
    p_rui, _ = proposta(conn, rui)
    p_canc, _ = proposta(conn, ana)
    cancelar_proposta(conn, proposta_id=p_canc, motivo="x", autor=ana)
    assert [i.id for i in pipeline(conn, ana).itens] == [p_ana]
    assert {i.id for i in pipeline(conn, des).itens} == {p_ana, p_rui}


def test_filters_and_server_side_pagination(conn: psycopg.Connection) -> None:
    ana, rui = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.COMERCIAL)
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    cli = novo_cliente(conn)
    ids = [proposta(conn, ana, cli)[0] for _ in range(5)]
    rui_id = proposta(conn, rui)[0]
    design_id = proposta(conn, ana, artigo_novo=True)[0]
    assert pipeline(conn, adm, comercial_id=rui.id).total == 1
    assert {i.id for i in pipeline(conn, adm, cliente_id=cli).itens} == set(ids)
    assert [i.id for i in pipeline(conn, adm, estado="aguarda_design").itens] == [design_id]
    p1, p2 = pipeline(conn, adm, tam=4), pipeline(conn, adm, tam=4, pagina=2)
    assert len(p1.itens) == 4 and p1.total == 7 and len(p2.itens) == 3
    assert {i.id for i in p1.itens} | {i.id for i in p2.itens} == {*ids, rui_id, design_id}
    with pytest.raises(ValueError):
        pipeline(conn, adm, estado="cancelada")
    with pytest.raises(ValueError):
        pipeline(conn, adm, pagina=0)


def test_non_transition_events_do_not_reset_the_waiting_clock(conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    pid, vid = proposta(conn, ana)
    enviar(conn, ana, vid)
    antigo = datetime(2027, 1, 4, 10, 0, tzinfo=UTC)
    conn.execute("ALTER TABLE evento DISABLE TRIGGER evento_no_update_delete")
    conn.execute("UPDATE evento SET ocorrido_em = %s WHERE proposta_id = %s", (antigo, pid))
    conn.execute("ALTER TABLE evento ENABLE TRIGGER evento_no_update_delete")
    for i, tipo in enumerate(("preco_editado", "email_enviado", "duvida_registada", "flag")):
        emitir_evento(conn, tipo=tipo, chave=f"x{i}", proposta_id=pid, ocorrido_em=datetime(2027, 1, 11, 9, 0, tzinfo=UTC))
    [linha] = pipeline(conn, ana, agora=datetime(2027, 1, 11, 10, 0, tzinfo=UTC)).itens
    assert linha.desde == antigo and linha.horas_uteis > 24


def test_a_proposal_with_an_active_sage_document_is_registered_and_leaves_the_pipeline(conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    pid, vid = proposta(conn, ana)
    enviar(conn, ana, vid)
    decidir_versao(conn, versao_id=vid, decisao=Decisao.APROVAR, autor=ana, evidencia="ok")
    assert pipeline(conn, ana).total == 0                                       # em produção: fora do pipeline
    produzir(conn, pid)
    assert [i.estado for i in pipeline(conn, ana).itens] == ["a_registar_sage"]
    conn.execute("INSERT INTO proposta_sage_doc (proposta_id, versao_id, ref_externa, estado) VALUES (%s, %s, %s, 'ATIVO')",
                 (pid, vid, f"P{pid}V1"))
    assert pipeline(conn, ana).total == 0
    assert estados_em_lote(conn, [pid])[pid] == estado_proposta(conn, pid)       # lote e individual coincidem
    assert estado_proposta(conn, pid).value == "registada"


def test_threshold_validation_rounds_caps_and_rejects_non_finite(conn: psycopg.Connection) -> None:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    definir_limiar(conn, autor=adm, estado="aguarda_cliente", atencao_h=1.04, critico_h=2.06)
    lim = limiares(conn)["aguarda_cliente"]
    assert (lim.atencao_h, lim.critico_h) == (1.0, 2.1)                         # a coluna tem 1 casa decimal
    for a, c in ((0.04, 2), (1, 10_001), (1, float("inf")), (float("nan"), 2), (1.01, 1.04)):
        with pytest.raises(ValueError):
            definir_limiar(conn, autor=adm, estado="aguarda_cliente", atencao_h=a, critico_h=c)
    with pytest.raises(psycopg.errors.CheckViolation):          # a base também recusa estados inventados
        conn.execute("INSERT INTO pipeline_limiar (estado, atencao_h, critico_h) VALUES ('inventado', 1, 2)")


class _Contador:
    """Conta os pedidos à base de dados (o número não pode crescer com as propostas: sem N+1)."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._c, self.n = conn, 0

    def execute(self, *a: object, **k: object) -> psycopg.Cursor:
        self.n += 1
        return self._c.execute(*a, **k)       # type: ignore[arg-type]

    def __getattr__(self, nome: str) -> object:
        return getattr(self._c, nome)


def _semear(conn: psycopg.Connection, n: int, prefixo: str) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    cli = novo_cliente(conn)
    conn.execute(
        "INSERT INTO proposta (numero, cliente_id, comercial_id) SELECT %s || lpad(g::text, 4, '0'), %s, %s"
        " FROM generate_series(1, %s) g", (prefixo, cli, ana.id, n))
    conn.execute("INSERT INTO proposta_versao (proposta_id, n, estado) SELECT id, 1, 'rascunho' FROM proposta"
                 " WHERE numero LIKE %s", (prefixo + "%",))


def test_query_count_does_not_grow_with_the_number_of_proposals(conn: psycopg.Connection) -> None:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    _semear(conn, 20, "LAC-P-2098-")
    pequeno = _Contador(conn)
    pipeline(pequeno, adm, tam=50)               # type: ignore[arg-type]
    _semear(conn, 1980, "LAC-P-2099-")
    grande = _Contador(conn)
    r = pipeline(grande, adm, tam=50)            # type: ignore[arg-type]
    assert r.total == 2000 and len(r.itens) == 50
    assert grande.n == pequeno.n <= 8, (pequeno.n, grande.n)
