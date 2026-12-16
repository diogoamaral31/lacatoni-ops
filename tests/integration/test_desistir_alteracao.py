"""PE-104 / C04: o cliente abandona uma alteração e a proposta volta à última versão aprovada."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import design as des
from lacatoni_ops.comercial import (
    Conflito,
    Decisao,
    EstadoProposta,
    ExcecaoAprovacao,
    adicionar_linha,
    criar_proposta,
    criar_versao,
    decidir_versao,
    desistir_alteracao,
    enviar_versao,
    estado_proposta_db,
    pedir_alteracao,
    versao_anterior,
)
from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from tests.helpers import novo_cliente, novo_pedido_artigo, novo_sku, novo_utilizador
from tests.integration.test_design import H1, H2, D
from tests.integration.test_web_api import api, h

pytestmark = pytest.mark.db
EP = EstadoProposta
__all__ = ["api"]


class Aprovada:
    """Proposta com a v1 aprovada (uma linha de artigo que já existe)."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn
        self.ana: Utilizador = novo_utilizador(conn, Papel.COMERCIAL)
        self.pid = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=self.ana).id
        self.v1 = criar_versao(conn, proposta_id=self.pid, autor=self.ana)
        adicionar_linha(conn, versao_id=self.v1, linha_key="k1", cor="AZBR", tamanho="TM", qtd=5,
                        preco_unit=Decimal("9"), sku_id=novo_sku(conn))
        enviar_versao(conn, versao_id=self.v1, autor=self.ana, email_envio_id="<v1>")
        decidir_versao(conn, versao_id=self.v1, decisao=Decisao.APROVAR, autor=self.ana, evidencia="ok")

    def nova(self) -> int:
        return criar_versao(self.conn, proposta_id=self.pid, autor=self.ana)

    def desistir(self, autor: Utilizador | None = None, motivo: str = "o cliente desistiu") -> list[int]:
        return desistir_alteracao(self.conn, proposta_id=self.pid, motivo=motivo, autor=autor or self.ana)

    def estado(self) -> EstadoProposta:
        return estado_proposta_db(self.conn, self.pid)

    def versoes(self) -> list[tuple[int, str, bool]]:
        return [(r[0], r[1], r[2]) for r in self.conn.execute(
            "SELECT n, estado, desistida_em IS NOT NULL FROM proposta_versao WHERE proposta_id = %s ORDER BY n",
            (self.pid,))]


def test_abandoning_a_draft_goes_back_to_the_approved_version(conn: psycopg.Connection) -> None:
    a = Aprovada(conn)
    v2 = a.nova()
    assert a.estado() == EP.EM_PREPARACAO
    assert a.desistir() == [v2]
    assert a.estado() == EP.A_REGISTAR_SAGE
    assert a.versoes() == [(1, "aprovada", False), (2, "desistida", True)]
    assert conn.execute("SELECT versao_vigente_id, versao_aprovada_id FROM proposta WHERE id = %s",
                        (a.pid,)).fetchone() == (a.v1, a.v1)
    assert conn.execute("SELECT autor, dados->>'motivo' FROM evento WHERE tipo = 'alteracao_desistida'"
                        ).fetchone() == (a.ana.id, "o cliente desistiu")


def test_refused_versions_of_the_alteration_are_set_aside_too(conn: psycopg.Connection) -> None:
    a = Aprovada(conn)
    v2 = a.nova()
    enviar_versao(conn, versao_id=v2, autor=a.ana, email_envio_id="<v2>")
    v3 = pedir_alteracao(conn, versao_id=v2, autor=a.ana, evidencia="outra vez")
    assert a.desistir() == [v2, v3]
    assert a.versoes() == [(1, "aprovada", False), (2, "nao_aprovada", True), (3, "desistida", True)]
    assert a.estado() == EP.A_REGISTAR_SAGE


def test_a_late_approval_of_an_abandoned_version_is_an_exception(conn: psycopg.Connection) -> None:
    a = Aprovada(conn)
    v2 = a.nova()
    enviar_versao(conn, versao_id=v2, autor=a.ana, email_envio_id="<v2>")
    a.desistir()
    with pytest.raises(ExcecaoAprovacao):
        decidir_versao(conn, versao_id=v2, decisao=Decisao.APROVAR, autor=a.ana, evidencia="chegou tarde")


def test_the_next_change_starts_from_the_approved_version(conn: psycopg.Connection) -> None:
    a = Aprovada(conn)
    v2 = a.nova()
    conn.execute("UPDATE proposta_linha SET qtd = 99 WHERE versao_id = %s", (v2,))
    a.desistir()
    v3 = a.nova()
    assert conn.execute("SELECT n FROM proposta_versao WHERE id = %s", (v3,)).fetchone() == (3,)
    assert conn.execute("SELECT qtd FROM proposta_linha WHERE versao_id = %s", (v3,)).fetchall() == [(5,)]
    assert versao_anterior(conn, v3) == a.v1
    assert versao_anterior(conn, v2) == a.v1


def test_there_must_be_an_alteration_to_abandon(conn: psycopg.Connection) -> None:
    a = Aprovada(conn)
    with pytest.raises(Conflito, match="não há alteração"):
        a.desistir()
    nova = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=a.ana).id
    criar_versao(conn, proposta_id=nova, autor=a.ana)
    with pytest.raises(Conflito, match="aprovada"):
        desistir_alteracao(conn, proposta_id=nova, motivo="x", autor=a.ana)


def test_only_the_owner_abandons_and_a_reason_is_required(conn: psycopg.Connection) -> None:
    a = Aprovada(conn)
    a.nova()
    with pytest.raises(ValueError):
        a.desistir(motivo=" ")
    with pytest.raises(Recusado):
        a.desistir(autor=novo_utilizador(conn, Papel.COMERCIAL))


def test_the_database_keeps_an_abandoned_version_abandoned(conn: psycopg.Connection) -> None:
    a = Aprovada(conn)
    v2 = a.nova()
    a.desistir()
    for sql in ("UPDATE proposta_versao SET desistida_em = NULL, estado = 'rascunho' WHERE id = %s",
                "UPDATE proposta_versao SET motivo_desistencia = 'outro' WHERE id = %s",
                "UPDATE proposta_linha SET qtd = 1 WHERE versao_id = %s",
                "DELETE FROM proposta_versao WHERE id = %s"):
        with pytest.raises(psycopg.errors.RaiseException):
            conn.execute(sql, (v2,))


# ------------------------------------------------------------------ Design
def _aprovada_com_maquete(d: D) -> tuple[int, int]:
    """v1 aprovada com a maquete m1; devolve (tarefa, m1)."""
    tid = d.tarefa()
    m1 = des.entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H1, nome="m1.pdf", autor=d.des)
    des.enviar_versao_com_maquetes(d.conn, versao_id=d.v1, autor=d.ana, email_envio_id="<a>")
    decidir_versao(d.conn, versao_id=d.v1, decisao=Decisao.APROVAR, autor=d.ana, evidencia="ok")
    return tid, m1


def _tarefas_vivas(d: D) -> list[tuple[int, str, str]]:
    return [(r[0], r[1], r[2]) for r in d.conn.execute(
        "SELECT t.pedido_artigo_id, t.estado, coalesce((SELECT hash FROM maquete m WHERE m.tarefa_id = t.id"
        " ORDER BY n DESC LIMIT 1), '') FROM design_tarefa t WHERE t.proposta_id = %s"
        " AND t.estado <> 'cancelada' ORDER BY t.id", (d.pid,))]


def test_abandoning_cancels_the_requests_for_articles_of_the_alteration(conn: psycopg.Connection) -> None:
    d = D(conn)
    tid, _ = _aprovada_com_maquete(d)
    v2 = criar_versao(conn, proposta_id=d.pid, autor=d.ana)
    extra = novo_pedido_artigo(conn)
    adicionar_linha(conn, versao_id=v2, linha_key="k2", cor="AZBR", tamanho="TL", qtd=1,
                    preco_unit=Decimal("9"), pedido_artigo_id=extra)
    des.criar_tarefa(conn, proposta_id=d.pid, pedido_artigo_id=extra, briefing="calções", autor=d.ana)
    des.desistir_alteracao(conn, proposta_id=d.pid, motivo="sem orçamento", autor=d.ana)
    assert _tarefas_vivas(d) == [(d.pedido, "entregue", H1)]
    assert des.estado_proposta(conn, d.pid) == EP.A_CODIFICAR
    assert conn.execute("SELECT count(*) FROM evento WHERE tipo = 'maquete_cancelada'").fetchone() == (1,)
    assert conn.execute("SELECT id FROM design_tarefa WHERE estado = 'entregue'").fetchall() == [(tid,)]


@pytest.mark.parametrize("entregou", [False, True])
def test_abandoning_brings_back_the_mockup_the_customer_approved(conn: psycopg.Connection, entregou: bool) -> None:
    d = D(conn)
    tid, m1 = _aprovada_com_maquete(d)
    v2 = criar_versao(conn, proposta_id=d.pid, autor=d.ana)
    des.pedir_alteracao_maquete(conn, tarefa_id=tid, motivo="logo maior", autor=d.ana)
    if entregou:
        des.entregar_maquete(conn, tarefa_id=tid, ficheiro_hash=H2, nome="m2.pdf", autor=d.des)
    des.desistir_alteracao(conn, proposta_id=d.pid, motivo="fica como estava", autor=d.ana)
    assert _tarefas_vivas(d) == [(d.pedido, "entregue", H1)]
    assert des.maquetes_da_versao(conn, d.v1) == {d.pedido: m1}          # o que o cliente viu não muda
    v3 = criar_versao(conn, proposta_id=d.pid, autor=d.ana)
    assert v3 != v2 and des.maquetes_vigentes(conn, v3)[0].hash == H1
    nova = conn.execute("SELECT id, briefing FROM design_tarefa WHERE estado = 'entregue'").fetchone()
    assert nova and nova[0] != tid and nova[1] == "polo azul, emblema ao peito"
    assert conn.execute("SELECT count(*) FROM design_anexo WHERE tarefa_id = %s", (nova[0],)).fetchone() == (1,)
    assert des.tempo_em_design(conn, nova[0]) == 0


def test_a_change_can_be_asked_while_the_skus_are_still_missing(conn: psycopg.Connection) -> None:
    d = D(conn)
    _aprovada_com_maquete(d)
    assert des.estado_proposta(conn, d.pid) == EP.A_CODIFICAR
    criar_versao(conn, proposta_id=d.pid, autor=d.ana)
    assert des.estado_proposta(conn, d.pid) == EP.EM_PREPARACAO
    des.desistir_alteracao(conn, proposta_id=d.pid, motivo="nada", autor=d.ana)
    assert des.estado_proposta(conn, d.pid) == EP.A_CODIFICAR


def test_abandoning_leaves_untouched_mockups_alone(conn: psycopg.Connection) -> None:
    d = D(conn)
    tid, _ = _aprovada_com_maquete(d)
    criar_versao(conn, proposta_id=d.pid, autor=d.ana)
    des.desistir_alteracao(conn, proposta_id=d.pid, motivo="nada", autor=d.ana)
    assert conn.execute("SELECT id, estado FROM design_tarefa").fetchall() == [(tid, "entregue")]


# ------------------------------------------------------------------ API
def test_abandoning_over_http(api: TestClient, conn: psycopg.Connection, tmp_path: Path) -> None:
    a = Aprovada(conn)
    assert api.get(f"/api/propostas/{a.pid}", headers=h(a.ana.id)).json()["pode_desistir"] is False
    v2 = a.nova()
    antes = api.get(f"/api/propostas/{a.pid}", headers=h(a.ana.id)).json()
    assert antes["pode_desistir"] is True and antes["versao"] == v2
    r = api.post(f"/api/propostas/{a.pid}/desistir-alteracao", headers=h(a.ana.id), json={"motivo": "desistiu"})
    assert r.status_code == 200 and r.json()["estado"] == "a_registar_sage"
    depois = api.get(f"/api/propostas/{a.pid}", headers=h(a.ana.id)).json()
    assert depois["pode_desistir"] is False and depois["versao"] == a.v1
    assert [(v["estado"], v["desistida"]) for v in depois["versoes"]] == [("aprovada", False), ("desistida", True)]
    assert api.post(f"/api/propostas/{a.pid}/desistir-alteracao", headers=h(a.ana.id),
                    json={"motivo": "outra vez"}).status_code == 409
