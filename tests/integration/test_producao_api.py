"""ADR-0006 / PE-210 pela API: a carteira de cada área, concluir e reverter, a fila e o registo da fatura. A
encomenda nasce na mesma transação que põe a proposta em produção (`com_sage`)."""
from __future__ import annotations

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.web.bridge import com_sage
from tests.helpers import novo_utilizador
from tests.integration.test_producao import aprovada
from tests.integration.test_web_api import api, h
from tests.sage_falso import ligar_escrita

pytestmark = pytest.mark.db
__all__ = ["api"]


def test_the_order_is_born_with_the_change_that_puts_the_proposal_in_production(conn: psycopg.Connection) -> None:
    f = aprovada(conn)
    with com_sage(conn, f.pid):
        pass
    assert conn.execute("SELECT count(*) FROM ordem_producao WHERE proposta_id = %s", (f.pid,)).fetchone() == (1,)


def test_the_shop_floor_over_http(api: TestClient, conn: psycopg.Connection) -> None:
    f = aprovada(conn)
    with com_sage(conn, f.pid):
        pass
    rui, carina = novo_utilizador(conn, Papel.PRODUCAO), novo_utilizador(conn, Papel.PLANEAMENTO)
    val = novo_utilizador(conn, Papel.VALIDADOR_SKU)
    [o] = api.get("/api/producao/ordens", headers=h(carina.id)).json()
    assert (o["proposta_id"], o["estado"], o["pecas"], o["embaladas"], o["prioridade"]) == (f.pid, "em_curso", 10, 0, 1)
    assert api.get("/api/producao/ordens", headers=h(val.id)).status_code == 403
    areas = {a["area"]: a for a in api.get("/api/producao/areas", headers=h(rui.id)).json()}
    assert areas["design"] == {"area": "design", "nome": "Design", "pendentes": 10}
    assert areas["impressao"]["pendentes"] == 0
    assert api.get("/api/producao/areas/nada", headers=h(rui.id)).status_code == 404
    cart = api.get("/api/producao/areas/design", headers=h(rui.id)).json()
    assert sorted((c["tamanho"], c["disponivel"]) for c in cart) == [("TL", 5), ("TM", 5)]
    op = next(c["id"] for c in cart if c["tamanho"] == "TM")
    assert api.post(f"/api/producao/operacoes/{op}/concluir", json={"qtd": 6}, headers=h(rui.id)).status_code == 422
    assert api.post(f"/api/producao/operacoes/{op}/concluir", json={"qtd": 3}, headers=h(f.ana.id)).status_code == 403
    r = api.post(f"/api/producao/operacoes/{op}/concluir", json={"qtd": 3}, headers=h(rui.id))
    assert r.status_code == 201 and r.json()["estado"] == "em_producao"
    mid = r.json()["movimento"]
    d = api.get(f"/api/producao/ordens/{o['id']}", headers=h(rui.id)).json()
    assert d["ordem"]["id"] == o["id"] and len(d["operacoes"]) == 14
    assert [(m["id"], m["qtd"], m["area"]) for m in d["movimentos"]] == [(mid, 3, "design")]
    assert api.get("/api/producao/ordens/999999", headers=h(rui.id)).status_code == 404
    assert api.post(f"/api/producao/movimentos/{mid}/reverter", json={"motivo": " "}, headers=h(rui.id)).status_code == 422
    rv = api.post(f"/api/producao/movimentos/{mid}/reverter", json={"motivo": "contado a mais"}, headers=h(rui.id))
    assert rv.status_code == 201
    assert api.get("/api/producao/areas/design", headers=h(rui.id)).json()[0]["disponivel"] == 5
    g = aprovada(conn)
    with com_sage(conn, g.pid):
        pass
    outra = api.get("/api/producao/ordens", headers=h(rui.id)).json()[1]["id"]
    assert api.post(f"/api/producao/ordens/{outra}/prioridade", json={"posicao": 1}, headers=h(rui.id)).status_code == 403
    assert api.post(f"/api/producao/ordens/{outra}/prioridade", json={"posicao": 1},
                    headers=h(carina.id)).status_code == 204
    assert [x["id"] for x in api.get("/api/producao/ordens", headers=h(rui.id)).json()] == [outra, o["id"]]


def test_finishing_over_http_queues_the_articles_and_then_the_invoice_is_registered(
        api: TestClient, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    f = aprovada(conn, processo="merchandise")
    conn.execute("UPDATE cliente SET codigo_sage = 'C9' WHERE id = (SELECT cliente_id FROM proposta WHERE id = %s)",
                 (f.pid,))
    with com_sage(conn, f.pid):
        pass
    rui = novo_utilizador(conn, Papel.PRODUCAO)
    oid = api.get("/api/producao/ordens", headers=h(rui.id)).json()[0]["id"]
    estados = [api.post(f"/api/producao/operacoes/{op}/concluir", json={"qtd": n}, headers=h(rui.id)).json()["estado"]
               for op, n in conn.execute("SELECT id, necessaria FROM operacao WHERE ordem_id = %s"
                                         " ORDER BY item_id NULLS FIRST, passo", (oid,)).fetchall()]
    assert estados == ["em_producao"] * 5 + ["a_registar_sage"]
    ultimo = api.get(f"/api/producao/ordens/{oid}", headers=h(rui.id)).json()["movimentos"][0]["id"]
    rv = api.post(f"/api/producao/movimentos/{ultimo}/reverter", json={"motivo": "faltou uma"}, headers=h(rui.id))
    assert rv.status_code == 422 and "concluida" in rv.json()["erro"]          # concluída: já só se fatura
    assert conn.execute("SELECT count(*) FROM sage_comando WHERE proposta_id = %s", (f.pid,)).fetchone() == (5,)
    carina = novo_utilizador(conn, Papel.PLANEAMENTO)
    assert api.post(f"/api/propostas/{f.pid}/fatura", json={"ref_sage": "FA 1"}, headers=h(rui.id)).status_code == 403
    r = api.post(f"/api/propostas/{f.pid}/fatura", json={"ref_sage": "FA 2026/12"}, headers=h(carina.id))
    assert r.status_code == 200 and r.json() == {"estado": "registada"}
    assert api.post(f"/api/propostas/{f.pid}/fatura", json={"ref_sage": "FA 2"}, headers=h(carina.id)).status_code == 422
