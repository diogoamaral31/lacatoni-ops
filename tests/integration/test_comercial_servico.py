"""PE-104/PE-105: serviços do módulo comercial (transições, conflitos, eventos, diff)."""
from __future__ import annotations

import threading
from decimal import Decimal

import psycopg
import pytest

from lacatoni_ops.comercial import (
    Conflito,
    Decisao,
    EstadoProposta,
    EstadoVersao,
    ExcecaoAprovacao,
    FactosExternos,
    Personalizacao,
    TransicaoInvalida,
    adicionar_linha,
    cancelar_proposta,
    criar_proposta,
    criar_versao,
    decidir_versao,
    diff_versoes,
    enviar_versao,
    estado_proposta_db,
    pedir_alteracao,
)
from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from tests.conftest import TEST_URL
from tests.helpers import novo_cliente, novo_pedido_artigo, novo_sku, novo_utilizador

pytestmark = pytest.mark.db
EP = EstadoProposta


class Ctx:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn
        self.ana = novo_utilizador(conn, Papel.COMERCIAL)
        self.ref = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=self.ana)
        self.pid = self.ref.id

    def versao_com_linha(self, **kw: object) -> int:
        vid = criar_versao(self.conn, proposta_id=self.pid, autor=self.ana)
        adicionar_linha(self.conn, versao_id=vid, linha_key="k1", cor="AZ", tamanho="M", qtd=10,
                        preco_unit=Decimal("9.50"),
                        **({"sku_id": novo_sku(self.conn)} | kw))  # type: ignore[arg-type]
        return vid

    def enviar(self, vid: int) -> None:
        enviar_versao(self.conn, versao_id=vid, autor=self.ana, email_envio_id=f"<v{vid}@x>")

    def aprovar(self, vid: int) -> None:
        decidir_versao(self.conn, versao_id=vid, decisao=Decisao.APROVAR, autor=self.ana,
                       evidencia="email do cliente")

    def estado_versao(self, vid: int) -> str:
        row = self.conn.execute("SELECT estado FROM proposta_versao WHERE id=%s", (vid,)).fetchone()
        assert row
        return str(row[0])

    def eventos(self) -> list[tuple[str, str | None, str | None]]:
        return [(r[0], r[1], r[2]) for r in self.conn.execute(
            "SELECT tipo, de, para FROM evento WHERE proposta_id=%s ORDER BY id", (self.pid,))]


@pytest.fixture
def ctx(conn: psycopg.Connection) -> Ctx:
    return Ctx(conn)


def test_create_proposal(ctx: Ctx) -> None:
    assert ctx.ref.numero.startswith("LAC-P-") and len(ctx.ref.numero) == 15
    assert estado_proposta_db(ctx.conn, ctx.pid) == EP.EM_PREPARACAO
    assert ctx.eventos() == [("proposta_criada", None, "em_preparacao")]


def test_only_commercial_can_create_and_owner_can_edit(ctx: Ctx) -> None:
    desenhador = novo_utilizador(ctx.conn, Papel.DESIGN)
    with pytest.raises(Recusado):
        criar_proposta(ctx.conn, cliente_id=1, comercial=desenhador)
    rui = novo_utilizador(ctx.conn, Papel.COMERCIAL)
    with pytest.raises(Recusado):  # IDOR: outro comercial
        criar_versao(ctx.conn, proposta_id=ctx.pid, autor=rui)
    vid = ctx.versao_com_linha()
    with pytest.raises(Recusado):
        enviar_versao(ctx.conn, versao_id=vid, autor=rui, email_envio_id="<x>")
    ctx.enviar(vid)
    with pytest.raises(Recusado):
        decidir_versao(ctx.conn, versao_id=vid, decisao=Decisao.APROVAR, autor=desenhador,
                       evidencia="x")


def test_happy_path_without_new_articles(ctx: Ctx) -> None:
    vid = ctx.versao_com_linha()
    assert ctx.estado_versao(vid) == "rascunho"
    ctx.enviar(vid)
    assert ctx.estado_versao(vid) == "pendente"
    assert estado_proposta_db(ctx.conn, ctx.pid) == EP.AGUARDA_CLIENTE
    ctx.aprovar(vid)
    assert ctx.estado_versao(vid) == "aprovada"
    assert estado_proposta_db(ctx.conn, ctx.pid) == EP.A_REGISTAR_SAGE
    row = ctx.conn.execute("SELECT versao_vigente_id, versao_aprovada_id FROM proposta "
                           "WHERE id=%s", (ctx.pid,)).fetchone()
    assert row == (vid, vid)
    assert [e[0] for e in ctx.eventos()] == ["proposta_criada", "versao_criada", "versao_enviada",
                                              "versao_decidida"]
    row2 = ctx.conn.execute("SELECT email_envio_id, enviada_por, decidida_por, evidencia "
                            "FROM proposta_versao WHERE id=%s", (vid,)).fetchone()
    assert row2 == (f"<v{vid}@x>", ctx.ana.id, ctx.ana.id, "email do cliente")


def test_approved_with_new_article_goes_to_coding(ctx: Ctx) -> None:
    vid = ctx.versao_com_linha(sku_id=None, pedido_artigo_id=novo_pedido_artigo(ctx.conn))
    ctx.enviar(vid)
    ctx.aprovar(vid)
    assert estado_proposta_db(ctx.conn, ctx.pid) == EP.A_CODIFICAR
    # com SKUs gerados e guardrail: aguarda validação; depois, a registar
    lid = ctx.conn.execute("SELECT id FROM proposta_linha WHERE versao_id=%s", (vid,)).fetchone()
    assert lid
    ctx.conn.execute("INSERT INTO linha_sku (linha_id, sku_id) VALUES (%s, %s)",
                     (lid[0], novo_sku(ctx.conn)))
    assert estado_proposta_db(ctx.conn, ctx.pid) == EP.AGUARDA_VALIDACAO_SKU
    assert estado_proposta_db(ctx.conn, ctx.pid, FactosExternos(skus_validados=True)) \
        == EP.A_REGISTAR_SAGE


def test_c02_change_request_creates_next_version_with_diff_and_no_partial_approval(
        ctx: Ctx) -> None:
    v1 = ctx.versao_com_linha()
    adicionar_linha(ctx.conn, versao_id=v1, linha_key="k2", cor="VM", tamanho="L", qtd=1,
                    preco_unit=Decimal("8"), sku_id=novo_sku(ctx.conn),
                    personalizacoes=(Personalizacao("NOME", "Rui"), Personalizacao("NUMC", "7")))
    ctx.enviar(v1)
    v2 = pedir_alteracao(ctx.conn, versao_id=v1, autor=ctx.ana,
                         evidencia="'avancem mas mudem o 10 para 12'")
    assert ctx.estado_versao(v1) == "nao_aprovada" and ctx.estado_versao(v2) == "rascunho"
    ctx.conn.execute("UPDATE proposta_linha SET qtd=12 WHERE versao_id=%s AND linha_key='k1'",
                     (v2,))
    d = diff_versoes(ctx.conn, v1, v2)
    assert [a.linha_key for a in d.alteradas] == ["k1"] and d.alteradas[0].campos["qtd"] == (10, 12)
    assert not d.acrescentadas and not d.removidas  # k2 e a personalização foram copiadas
    assert estado_proposta_db(ctx.conn, ctx.pid) == EP.EM_PREPARACAO
    assert ctx.conn.execute("SELECT versao_vigente_id, versao_aprovada_id FROM proposta "
                            "WHERE id=%s", (ctx.pid,)).fetchone() == (v2, None)
    ctx.enviar(v2)
    ctx.aprovar(v2)
    assert ctx.estado_versao(v2) == "aprovada"


def test_c01_deciding_a_version_that_is_no_longer_pending_opens_an_exception(ctx: Ctx) -> None:
    v1 = ctx.versao_com_linha()
    ctx.enviar(v1)
    pedir_alteracao(ctx.conn, versao_id=v1, autor=ctx.ana, evidencia="mudar")
    with pytest.raises(ExcecaoAprovacao):  # o cliente responde a um email antigo
        ctx.aprovar(v1)
    with pytest.raises(Conflito):
        decidir_versao(ctx.conn, versao_id=v1, decisao=Decisao.NAO_APROVAR, autor=ctx.ana,
                       evidencia="x")
    assert ctx.estado_versao(v1) == "nao_aprovada"


def test_decision_requires_evidence(ctx: Ctx) -> None:
    vid = ctx.versao_com_linha()
    ctx.enviar(vid)
    for ev in ("", "   "):
        with pytest.raises(ValueError, match="evidência"):
            decidir_versao(ctx.conn, versao_id=vid, decisao=Decisao.APROVAR, autor=ctx.ana,
                           evidencia=ev)
    assert ctx.estado_versao(vid) == "pendente"


def test_c04_approved_version_is_replaced_only_when_next_is_approved(ctx: Ctx) -> None:
    v1 = ctx.versao_com_linha()
    ctx.enviar(v1)
    ctx.aprovar(v1)
    v2 = criar_versao(ctx.conn, proposta_id=ctx.pid, autor=ctx.ana)  # alteração pós-aprovação
    assert estado_proposta_db(ctx.conn, ctx.pid) == EP.EM_PREPARACAO
    assert ctx.estado_versao(v1) == "aprovada"  # continua a vigente
    ctx.enviar(v2)
    # o cliente desiste da alteração: N+1 não aprovada, N mantém-se aprovada
    decidir_versao(ctx.conn, versao_id=v2, decisao=Decisao.NAO_APROVAR, autor=ctx.ana,
                   evidencia="desistiu")
    assert ctx.estado_versao(v1) == "aprovada"
    assert ctx.conn.execute("SELECT versao_aprovada_id FROM proposta WHERE id=%s",
                            (ctx.pid,)).fetchone() == (v1,)
    v3 = criar_versao(ctx.conn, proposta_id=ctx.pid, autor=ctx.ana)
    ctx.enviar(v3)
    ctx.aprovar(v3)
    assert ctx.estado_versao(v1) == "substituida" and ctx.estado_versao(v3) == "aprovada"
    assert ctx.conn.execute("SELECT versao_aprovada_id, versao_vigente_id FROM proposta "
                            "WHERE id=%s", (ctx.pid,)).fetchone() == (v3, v3)


def test_cannot_open_a_version_while_another_is_open_nor_send_empty(ctx: Ctx) -> None:
    v1 = ctx.versao_com_linha()
    with pytest.raises(Conflito):  # já há um rascunho
        criar_versao(ctx.conn, proposta_id=ctx.pid, autor=ctx.ana)
    ctx.enviar(v1)
    with pytest.raises(Conflito):  # já há uma pendente
        criar_versao(ctx.conn, proposta_id=ctx.pid, autor=ctx.ana)
    with pytest.raises(Conflito):  # reenviar
        ctx.enviar(v1)
    pedir_alteracao(ctx.conn, versao_id=v1, autor=ctx.ana, evidencia="x")
    v2 = ctx.conn.execute("SELECT id FROM proposta_versao WHERE n=2").fetchone()
    assert v2
    ctx.conn.execute("DELETE FROM proposta_linha WHERE versao_id=%s", (v2[0],))
    with pytest.raises(Conflito, match="sem linhas"):
        ctx.enviar(int(v2[0]))


def test_concurrent_decisions_one_wins_and_the_other_gets_conflict(ctx: Ctx) -> None:
    vid = ctx.versao_com_linha()
    ctx.enviar(vid)
    resultados: list[str] = []
    lock = threading.Lock()

    def tenta(decisao: Decisao) -> None:
        assert TEST_URL
        with psycopg.connect(TEST_URL, autocommit=True) as c:
            try:
                decidir_versao(c, versao_id=vid, decisao=decisao, autor=ctx.ana, evidencia="e")
                r = "ok"
            except Conflito:
                r = "conflito"
        with lock:
            resultados.append(r)

    ts = [threading.Thread(target=tenta, args=(d,))
          for d in (Decisao.APROVAR, Decisao.NAO_APROVAR)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(resultados) == ["conflito", "ok"]


def test_cancel_requires_reason_and_blocks_production(ctx: Ctx) -> None:
    with pytest.raises(ValueError, match="motivo"):
        cancelar_proposta(ctx.conn, proposta_id=ctx.pid, motivo=" ", autor=ctx.ana)
    # o estado em_producao só se deriva com versão aprovada
    vid = ctx.versao_com_linha()
    ctx.enviar(vid)
    ctx.aprovar(vid)
    with pytest.raises(TransicaoInvalida):  # em produção: decisão da produção
        cancelar_proposta(ctx.conn, proposta_id=ctx.pid, motivo="x", autor=ctx.ana,
                          externos=FactosExternos(em_producao=True))
    assert estado_proposta_db(ctx.conn, ctx.pid) == EP.A_REGISTAR_SAGE
    cancelar_proposta(ctx.conn, proposta_id=ctx.pid, motivo="cliente desistiu", autor=ctx.ana)
    assert estado_proposta_db(ctx.conn, ctx.pid) == EP.CANCELADA
    assert ctx.eventos()[-1] == ("proposta_cancelada", "a_registar_sage", "cancelada")
    with pytest.raises(Conflito):
        cancelar_proposta(ctx.conn, proposta_id=ctx.pid, motivo="outra vez", autor=ctx.ana)
    with pytest.raises(Conflito):
        criar_versao(ctx.conn, proposta_id=ctx.pid, autor=ctx.ana)


def test_state_change_and_event_are_in_the_same_transaction(ctx: Ctx) -> None:
    vid = ctx.versao_com_linha()
    ctx.enviar(vid)
    antes = ctx.eventos()
    with pytest.raises(RuntimeError):
        with ctx.conn.transaction():
            ctx.aprovar(vid)
            raise RuntimeError("falha depois da decisão")
    assert ctx.estado_versao(vid) == "pendente"
    assert ctx.eventos() == antes


def test_event_has_distinct_occurred_and_registered_times_and_author(ctx: Ctx) -> None:
    vid = ctx.versao_com_linha()
    row = ctx.conn.execute("SELECT autor, ocorrido_em IS NOT NULL, registado_em IS NOT NULL, "
                           "versao_id FROM evento WHERE tipo='versao_criada'").fetchone()
    assert row == (ctx.ana.id, True, True, vid)


def test_diff_ignores_line_order(ctx: Ctx) -> None:
    v1 = ctx.versao_com_linha()
    adicionar_linha(ctx.conn, versao_id=v1, linha_key="k2", cor="VM", tamanho="L", qtd=5,
                    preco_unit=Decimal("8"), sku_id=novo_sku(ctx.conn))
    ctx.enviar(v1)
    v2 = pedir_alteracao(ctx.conn, versao_id=v1, autor=ctx.ana, evidencia="x")
    ctx.conn.execute("UPDATE proposta_linha SET ordem = 3 - ordem WHERE versao_id=%s", (v2,))
    assert diff_versoes(ctx.conn, v1, v2).vazio


def test_utilizador_type_is_the_platform_one() -> None:
    assert Utilizador(1, frozenset()).id == 1
    assert EstadoVersao.PENDENTE.value == "pendente"
