"""Privilégio mínimo nos painéis: cada pessoa vê só o painel de que precisa para o seu trabalho.

O comercial vê o seu pipeline (as suas propostas) e as suas notificações. Os KPIs da empresa e a produção
de todas as encomendas (com clientes de outros comerciais) ficam para quem os gere.
"""
from __future__ import annotations

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.web.bridge import com_sage
from tests.helpers import novo_utilizador
from tests.integration.test_pipeline import proposta
from tests.integration.test_producao import aprovada
from tests.integration.test_web_api import api, h

pytestmark = pytest.mark.db
__all__ = ["api"]

PAINEIS_DA_EMPRESA = ["/api/kpis", "/api/kpis/por-medir", "/api/producao/ordens", "/api/producao/areas"]


@pytest.mark.parametrize("papel", [Papel.COMERCIAL, Papel.DESIGN, Papel.VALIDADOR_SKU])
def test_company_dashboards_are_refused_to_who_does_not_manage_them(
        api: TestClient, conn: psycopg.Connection, papel: Papel) -> None:
    u = novo_utilizador(conn, papel)
    assert {url: api.get(url, headers=h(u.id)).status_code for url in PAINEIS_DA_EMPRESA} == dict.fromkeys(
        PAINEIS_DA_EMPRESA, 403)


def test_kpis_are_for_planning_and_administration(api: TestClient, conn: psycopg.Connection) -> None:
    for papel in (Papel.PLANEAMENTO, Papel.ADMINISTRACAO):
        u = novo_utilizador(conn, papel)
        assert api.get("/api/kpis", headers=h(u.id)).status_code == 200
        assert api.get("/api/kpis/por-medir", headers=h(u.id)).status_code == 200
    prod = novo_utilizador(conn, Papel.PRODUCAO)
    assert api.get("/api/kpis", headers=h(prod.id)).status_code == 403


def test_a_production_order_detail_is_refused_to_the_commercial(api: TestClient, conn: psycopg.Connection) -> None:
    f = aprovada(conn)
    with com_sage(conn, f.pid):
        pass
    oid = conn.execute("SELECT id FROM ordem_producao WHERE proposta_id = %s", (f.pid,)).fetchone()
    assert oid
    assert api.get(f"/api/producao/ordens/{oid[0]}", headers=h(f.ana.id)).status_code == 403


def test_the_commercial_pipeline_ignores_a_filter_for_another_commercial(
        api: TestClient, conn: psycopg.Connection) -> None:
    ana, rui = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.COMERCIAL)
    p_ana, _ = proposta(conn, ana)
    proposta(conn, rui)
    assert [i["id"] for i in api.get("/api/pipeline", headers=h(ana.id)).json()["itens"]] == [p_ana]
    assert api.get(f"/api/pipeline?comercial_id={rui.id}", headers=h(ana.id)).json()["itens"] == []
