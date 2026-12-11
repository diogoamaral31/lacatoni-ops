"""API HTTP: sessão, autorização, fluxo proposta → maquete → envio → aprovação → SKUs → validação."""
from __future__ import annotations

import base64
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.catalogo import adicionar_valor
from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.web import criar_app
from tests.conftest import TEST_URL
from tests.helpers import novo_cliente, novo_utilizador

pytestmark = pytest.mark.db
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


@pytest.fixture
def api(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_DEV_LOGIN", "1")
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    return TestClient(criar_app())


def h(u: int) -> dict[str, str]:
    return {"X-Utilizador": str(u)}


def test_requires_session_and_dev_login_flag(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert api.get("/api/propostas").status_code == 401
    assert api.get("/api/propostas", headers=h(999)).status_code == 401
    monkeypatch.setenv("LACATONI_DEV_LOGIN", "0")
    assert api.get("/api/dev/utilizadores").status_code == 404
    assert api.get("/api/me", headers=h(1)).status_code == 401


def test_me_lists_roles_and_permissions(api: TestClient, conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    r = api.get("/api/me", headers=h(ana.id)).json()
    assert r["papeis"] == ["comercial"] and "criar_proposta" in r["pode"] and r["guardrail"] is True
    assert api.get("/api/dev/utilizadores").json()[0]["id"] == ana.id


def test_comercial_isolation_and_roles(api: TestClient, conn: psycopg.Connection) -> None:
    ana, rui = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.COMERCIAL)
    des = novo_utilizador(conn, Papel.DESIGN)
    cli = novo_cliente(conn)
    pid = api.post("/api/propostas", json={"cliente_id": cli}, headers=h(ana.id)).json()["id"]
    assert api.get(f"/api/propostas/{pid}", headers=h(ana.id)).status_code == 200
    assert api.get(f"/api/propostas/{pid}", headers=h(rui.id)).status_code == 404     # sem IDOR
    assert api.get(f"/api/propostas/{pid}", headers=h(des.id)).status_code == 200     # design vê todas
    assert [p["id"] for p in api.get("/api/propostas", headers=h(rui.id)).json()] == []
    assert api.post("/api/propostas", json={"cliente_id": cli}, headers=h(des.id)).status_code == 403
    assert api.get("/api/skus/pendentes", headers=h(ana.id)).status_code == 403


def test_full_flow_over_http(api: TestClient, conn: psycopg.Connection) -> None:
    for c, n in (("prefixo", "AB"), ("malha", "MA"), ("cor", "AZ"), ("cor", "BR")):
        adicionar_valor(conn, c, n, n)
    adicionar_valor(conn, "tamanho", "TM", "M", ordem=1)
    ana, des = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.DESIGN)
    rui = novo_utilizador(conn, Papel.COMERCIAL)
    val = novo_utilizador(conn, Papel.VALIDADOR_SKU)
    cli = novo_cliente(conn)
    conn.execute("INSERT INTO contacto_cliente (cliente_id, nome, email, pode_aprovar) VALUES (%s, 'Rui', 'rui@clube.pt', true)", (cli,))
    conn.execute("INSERT INTO cliente_prefixo SELECT %s, id FROM prefixo WHERE codigo='AB'", (cli,))
    pid = api.post("/api/propostas", json={"cliente_id": cli}, headers=h(ana.id)).json()["id"]
    d = api.get(f"/api/propostas/{pid}", headers=h(ana.id)).json()
    vid = d["versao"]
    # pesquisa registada -> pedido de artigo novo -> linha
    ps = api.get("/api/artigos/pesquisa", params={"texto": "zzz", "cliente_id": cli}, headers=h(ana.id)).json()
    assert ps["total"] == 0
    pa = api.post("/api/pedidos-artigo", headers=h(ana.id), json={
        "pesquisa_id": ps["pesquisa_id"], "descricao": "Polo novo", "malha": "MA"}).json()["id"]
    r = api.post(f"/api/versoes/{vid}/linhas", headers=h(ana.id), json={
        "pedido_artigo_id": pa, "cor": "AZBR", "tamanho": "TM", "qtd": 5, "preco_unit": "9.5"})
    assert r.status_code == 201
    assert api.post(f"/api/versoes/{vid}/linhas", headers=h(ana.id), json={"cor": "A", "tamanho": "M", "qtd": 1}).status_code == 422
    assert api.get(f"/api/propostas/{pid}", headers=h(ana.id)).json()["estado"] == "aguarda_design"
    # sem maquete não envia
    assert api.post(f"/api/versoes/{vid}/envio", json={"para": "rui@clube.pt"}, headers=h(ana.id)).status_code == 409
    tid = api.post(f"/api/propostas/{pid}/design", headers=h(ana.id),
                   json={"pedido_artigo_id": pa, "briefing": "polo azul"}).json()["id"]
    assert api.get("/api/design/tarefas", headers=h(des.id)).json()[0]["id"] == tid
    mq = {"nome": "m1.png", "tipo": "image/png", "conteudo_base64": base64.b64encode(PNG).decode()}
    assert api.post(f"/api/design/tarefas/{tid}/maquete", json=mq, headers=h(ana.id)).status_code == 403
    bad = api.post(f"/api/design/tarefas/{tid}/maquete", json={**mq, "tipo": "application/zip"}, headers=h(des.id))
    assert bad.status_code == 422
    sha = api.post(f"/api/design/tarefas/{tid}/maquete", json=mq, headers=h(des.id)).json()["hash"]
    dl = api.get(f"/api/ficheiros/{sha}", headers=h(ana.id))
    assert dl.status_code == 200 and "attachment" in dl.headers["content-disposition"]
    # envio, aprovação, SKUs, validação
    assert api.get(f"/api/propostas/{pid}/contactos", headers=h(ana.id)).json()[0]["email"] == "rui@clube.pt"
    assert api.post(f"/api/versoes/{vid}/envio", json={"para": "estranho@x.pt"}, headers=h(ana.id)).status_code == 422
    pv = api.post(f"/api/versoes/{vid}/envio", json={"para": "rui@clube.pt"}, headers=h(ana.id))
    assert pv.status_code == 201 and pv.json()["maquetes"] == 1 and "LAC-P-" in pv.json()["assunto"]
    eid = pv.json()["envio_id"]
    pdf = api.get(f"/api/envios/{eid}/pdf", headers=h(ana.id))
    assert pdf.content.startswith(b"%PDF") and "attachment" in pdf.headers["content-disposition"]
    assert api.get(f"/api/envios/{eid}/pdf", headers=h(rui.id)).status_code == 404
    c = api.post(f"/api/envios/{eid}/confirmar", headers=h(ana.id)).json()
    assert c["estado"] == "aguarda_cliente" and not c["ja_enviado"]
    assert api.post(f"/api/envios/{eid}/confirmar", headers=h(ana.id)).json()["ja_enviado"] is True
    assert len(api.get("/api/dev/emails", headers=h(ana.id)).json()) == 1
    assert api.post(f"/api/propostas/{pid}/resposta", headers=h(ana.id), json={
        "tipo": "aprovacao", "evidencia": "email do Rui", "versao_id": vid}).status_code == 200
    g = api.post(f"/api/versoes/{vid}/gerar-skus", headers=h(ana.id)).json()
    assert g == {"skus": 1, "estado": "aguarda_validacao_sku"}
    pend = api.get("/api/skus/pendentes", headers=h(val.id)).json()
    assert len(pend) == 1 and pend[0]["codigo"].endswith("MAAZBRTM")
    assert api.post("/api/skus/validar", json={"ids": [pend[0]["id"]], "acao": "rejeitado"}, headers=h(val.id)).status_code == 422
    ok = api.post("/api/skus/validar", json={"ids": [pend[0]["id"]], "acao": "aprovado"}, headers=h(val.id))
    assert ok.json() == {"validados": 1}
    assert api.get(f"/api/propostas/{pid}", headers=h(ana.id)).json()["estado"] == "a_registar_sage"
    assert api.get("/api/kpis", headers=h(ana.id)).status_code == 200
    assert api.get("/api/guardrail", headers=h(val.id)).json()["ativa"] is True
    assert api.get("/api/notificacoes", headers=h(val.id)).status_code == 200


def test_prices_preview_and_import_need_permission(api: TestClient, conn: psycopg.Connection) -> None:
    adm, ana = novo_utilizador(conn, Papel.ADMINISTRACAO), novo_utilizador(conn, Papel.COMERCIAL)
    csv = "tipo;chave;escalao_qtd;valor;inicio;fim\npai;26AB012;1;9,5;2026-01-01;2026-12-31\n"
    assert api.post("/api/precos/pre-visualizar", json={"texto": csv}, headers=h(ana.id)).status_code == 403
    pv = api.post("/api/precos/pre-visualizar", json={"texto": csv}, headers=h(adm.id)).json()
    assert "ok" in pv and "erros" in pv
    bad = api.post("/api/precos/pre-visualizar", json={"texto": "x;y\n1;2"}, headers=h(adm.id)).json()
    assert bad["ok"] is False and bad["erros"]
    assert api.get("/api/precos", headers=h(ana.id)).status_code == 200
    assert api.get("/api/clientes", headers=h(ana.id)).status_code == 200
    assert "cor" in api.get("/api/catalogos", headers=h(ana.id)).json()


def _rascunho(api: TestClient, conn: psycopg.Connection) -> tuple[int, int, int, int]:
    from tests.helpers import novo_sku
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    cli = novo_cliente(conn)
    pid = api.post("/api/propostas", json={"cliente_id": cli}, headers=h(ana.id)).json()["id"]
    vid = api.get(f"/api/propostas/{pid}", headers=h(ana.id)).json()["versao"]
    return ana.id, pid, vid, novo_sku(conn)


def test_pe107_edit_remove_and_grid_with_revision(api: TestClient, conn: psycopg.Connection) -> None:
    uid, pid, vid, sku = _rascunho(api, conn)
    codigo = conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone()[0]  # type: ignore[index]
    rev = api.get(f"/api/propostas/{pid}", headers=h(uid)).json()["revisao"]
    # grelha: uma cor, várias quantidades
    g = api.post(f"/api/versoes/{vid}/grelha", headers=h(uid), json={
        "sku_codigo": codigo, "cor": "azbr", "preco_unit": "10", "quantidades": {"S": 5, "M": 0, "L": 7}, "revisao": rev})
    assert g.status_code == 201 and len(g.json()["ids"]) == 2
    d = api.get(f"/api/propostas/{pid}", headers=h(uid)).json()
    assert d["revisao"] == g.json()["revisao"] and [(x["tamanho"], x["qtd"]) for x in d["linhas"]] == [("S", 5), ("L", 7)]
    lid = d["linhas"][0]["id"]
    # editar
    p = api.patch(f"/api/linhas/{lid}", headers=h(uid), json={"qtd": 9, "revisao": d["revisao"]})
    assert p.status_code == 200 and p.json()["revisao"] != d["revisao"]
    # revisão antiga -> 409 e nada muda
    assert api.patch(f"/api/linhas/{lid}", headers=h(uid), json={"qtd": 1, "revisao": d["revisao"]}).status_code == 409
    assert api.delete(f"/api/linhas/{lid}", params={"revisao": d["revisao"]}, headers=h(uid)).status_code == 409
    atual = api.get(f"/api/propostas/{pid}/revisao", headers=h(uid)).json()["revisao"]
    assert atual == p.json()["revisao"]
    # remover
    assert api.delete(f"/api/linhas/{lid}", params={"revisao": atual}, headers=h(uid)).status_code == 200
    assert [x["tamanho"] for x in api.get(f"/api/propostas/{pid}", headers=h(uid)).json()["linhas"]] == ["L"]


def test_pe107_other_commercial_cannot_edit(api: TestClient, conn: psycopg.Connection) -> None:
    uid, pid, vid, sku = _rascunho(api, conn)
    codigo = conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone()[0]  # type: ignore[index]
    rui = novo_utilizador(conn, Papel.COMERCIAL)
    rev = api.get(f"/api/propostas/{pid}", headers=h(uid)).json()["revisao"]
    r = api.post(f"/api/versoes/{vid}/grelha", headers=h(rui.id), json={
        "sku_codigo": codigo, "cor": "AZBR", "preco_unit": "1", "quantidades": {"S": 1}, "revisao": rev})
    assert r.status_code == 404                      # sem IDOR: a proposta nem existe para o Rui
