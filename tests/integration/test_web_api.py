"""API HTTP: sessão, autorização, fluxo proposta → maquete → envio → aprovação → SKUs → validação."""
from __future__ import annotations

import base64
from collections.abc import Iterator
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
    assert api.get(f"/api/propostas/{pid}", headers=h(ana.id)).json()["estado"] == "em_producao"
    assert api.get("/api/kpis", headers=h(ana.id)).status_code == 403   # privilégio mínimo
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
    from tests.helpers import novo_sku_da_variante
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    cli = novo_cliente(conn)
    pid = api.post("/api/propostas", json={"cliente_id": cli}, headers=h(ana.id)).json()["id"]
    vid = api.get(f"/api/propostas/{pid}", headers=h(ana.id)).json()["versao"]
    skus = [novo_sku_da_variante(conn, "AZBR", t) for t in ("TS", "TL")]
    return ana.id, pid, vid, skus[0]


def test_pe107_edit_remove_and_grid_with_revision(api: TestClient, conn: psycopg.Connection) -> None:
    uid, pid, vid, sku = _rascunho(api, conn)
    codigo = conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone()[0]  # type: ignore[index]
    rev = api.get(f"/api/propostas/{pid}", headers=h(uid)).json()["revisao"]
    # grelha: uma cor, várias quantidades
    g = api.post(f"/api/versoes/{vid}/grelha", headers=h(uid), json={
        "sku_codigo": codigo, "cor": "azbr", "preco_unit": "10", "quantidades": {"TS": 5, "TM": 0, "TL": 7}, "revisao": rev})
    assert g.status_code == 201 and len(g.json()["ids"]) == 2
    d = api.get(f"/api/propostas/{pid}", headers=h(uid)).json()
    assert d["revisao"] == g.json()["revisao"] and [(x["tamanho"], x["qtd"]) for x in d["linhas"]] == [("TS", 5), ("TL", 7)]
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
    assert [x["tamanho"] for x in api.get(f"/api/propostas/{pid}", headers=h(uid)).json()["linhas"]] == ["TL"]


def test_a_line_gets_the_sku_of_its_colour_and_size(api: TestClient, conn: psycopg.Connection) -> None:
    uid, pid, vid, sku = _rascunho(api, conn)
    codigo = conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone()[0]  # type: ignore[index]
    corpo = {"sku_codigo": codigo, "cor": "azbr", "qtd": 1, "preco_unit": "1"}
    assert api.post(f"/api/versoes/{vid}/linhas", headers=h(uid), json={**corpo, "tamanho": "TL"}).status_code == 201
    r = api.post(f"/api/versoes/{vid}/linhas", headers=h(uid), json={**corpo, "tamanho": "3X"})
    assert r.status_code == 422 and "não há SKU" in r.json()["erro"]
    assert [x["sku"] for x in api.get(f"/api/propostas/{pid}", headers=h(uid)).json()["linhas"]] == ["26LC012COAZBRTL"]


def test_pe107_other_commercial_cannot_edit(api: TestClient, conn: psycopg.Connection) -> None:
    uid, pid, vid, sku = _rascunho(api, conn)
    codigo = conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone()[0]  # type: ignore[index]
    rui = novo_utilizador(conn, Papel.COMERCIAL)
    rev = api.get(f"/api/propostas/{pid}", headers=h(uid)).json()["revisao"]
    r = api.post(f"/api/versoes/{vid}/grelha", headers=h(rui.id), json={
        "sku_codigo": codigo, "cor": "AZBR", "preco_unit": "1", "quantidades": {"S": 1}, "revisao": rev})
    assert r.status_code == 404                      # sem IDOR: a proposta nem existe para o Rui


# ---------------------------------------------------------------- PE-108 / PE-123 / PE-125 / PE-126
def test_pipeline_endpoint_and_thresholds(api: TestClient, conn: psycopg.Connection) -> None:
    ana, adm = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.ADMINISTRACAO)
    pid = api.post("/api/propostas", json={"cliente_id": novo_cliente(conn)}, headers=h(ana.id)).json()["id"]
    r = api.get("/api/pipeline", headers=h(ana.id)).json()
    assert r["total"] == 1 and r["itens"][0]["id"] == pid and r["itens"][0]["espera_de"]
    assert api.get("/api/pipeline", params={"estado": "cancelada"}, headers=h(ana.id)).status_code == 422
    assert any(x["estado"] == "aguarda_cliente" for x in api.get("/api/pipeline/limiares", headers=h(ana.id)).json())
    corpo = {"atencao_h": 1, "critico_h": 3}
    assert api.put("/api/pipeline/limiares/aguarda_cliente", json=corpo, headers=h(ana.id)).status_code == 403
    assert api.put("/api/pipeline/limiares/aguarda_cliente", json=corpo, headers=h(adm.id)).status_code == 200
    assert api.put("/api/pipeline/limiares/aguarda_cliente", json={"atencao_h": 5, "critico_h": 2},
                   headers=h(adm.id)).status_code == 422


def test_catalog_maintenance_endpoints(api: TestClient, conn: psycopg.Connection) -> None:
    ana, adm = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.ADMINISTRACAO)
    assert api.get("/api/manutencao/catalogos/cor", headers=h(ana.id)).status_code == 403
    assert api.post("/api/manutencao/catalogos/cor", json={"codigo": "q4", "nome": "Quatro"}, headers=h(ana.id)).status_code == 403
    assert api.post("/api/manutencao/catalogos/cor", json={"codigo": "q4", "nome": "Quatro"}, headers=h(adm.id)).status_code == 201
    assert api.post("/api/manutencao/catalogos/cor", json={"codigo": "Q4", "nome": "Outra"}, headers=h(adm.id)).status_code == 409
    assert api.patch("/api/manutencao/catalogos/cor/Q4", json={"nome": "Quatro B"}, headers=h(adm.id)).status_code == 200
    assert api.post("/api/manutencao/catalogos/cor/Q4/ativo", json={"ativo": False}, headers=h(adm.id)).status_code == 200
    v = next(x for x in api.get("/api/manutencao/catalogos/cor", headers=h(adm.id)).json() if x["codigo"] == "Q4")
    assert v["nome"] == "Quatro B" and v["ativo"] is False
    assert api.get("/api/manutencao/catalogos/inventado", headers=h(adm.id)).status_code == 422


def test_health_ready_metrics_and_alerts(api: TestClient, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    assert api.get("/healthz").json() == {"estado": "ok"}
    assert api.get("/readyz").json() == {"estado": "pronto"}
    r = api.get("/healthz")
    assert r.headers["X-Request-ID"]
    assert api.get("/metrics").status_code == 404                       # sem token configurado, não existe
    monkeypatch.setenv("LACATONI_METRICS_TOKEN", "t" * 20)
    assert api.get("/metrics", headers={"Authorization": "Bearer errado"}).status_code == 401
    txt = api.get("/metrics", headers={"Authorization": "Bearer " + "t" * 20}).text
    assert "http_pedidos_total" in txt and "lacatoni_jobs_pendentes" in txt
    ana, adm = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.ADMINISTRACAO)
    assert api.get("/api/alertas", headers=h(ana.id)).status_code == 403
    monkeypatch.setenv("LACATONI_CREDENCIAIS_EXPIRAM", "graph=2020-01-01")
    assert [a["codigo"] for a in api.get("/api/alertas", headers=h(adm.id)).json()] == ["credencial_expirada"]


def test_metrics_and_logs_never_carry_the_url_with_personal_data(api: TestClient, conn: psycopg.Connection,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LACATONI_METRICS_TOKEN", "t" * 20)
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    api.get("/api/propostas", params={"q": "rui@clube.pt"}, headers=h(ana.id))
    assert "rui@clube.pt" not in api.get("/metrics", headers={"Authorization": "Bearer " + "t" * 20}).text


def test_production_refuses_to_start_with_dev_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LACATONI_ENV", "prod")
    monkeypatch.setenv("LACATONI_DEV_LOGIN", "1")
    with pytest.raises(RuntimeError, match="DEV_LOGIN"):
        criar_app()


# ---------------------------------------------------------------- correções da revisão
def test_metrics_token_non_ascii_is_401_not_500(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LACATONI_METRICS_TOKEN", "t" * 20)
    r = api.get("/metrics", headers={"Authorization": "Bearer é".encode("latin-1")})
    assert r.status_code == 401


def test_metrics_token_can_come_from_a_file(api: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    f = tmp_path / "tok"
    f.write_text("k" * 24 + "\n")
    monkeypatch.setenv("LACATONI_METRICS_TOKEN_FILE", str(f))
    assert api.get("/metrics", headers={"Authorization": "Bearer " + "k" * 24}).status_code == 200


def test_readyz_does_not_leak_migration_names_or_error_class(api: TestClient, conn: psycopg.Connection) -> None:
    r = api.get("/readyz")
    assert r.status_code == 200 and "em_falta" not in r.text


def test_unhandled_error_is_json_500_with_request_id_and_counts_as_5xx(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from lacatoni_ops.platform.observabilidade import METRICAS
    comum = sys.modules["lacatoni_ops.web.comum"]
    cliente = TestClient(criar_app(), raise_server_exceptions=False)
    antes = METRICAS.eventos_na_janela("http_erros_5xx", 60)
    monkeypatch.setattr(comum, "database_url", lambda: (_ for _ in ()).throw(RuntimeError("sem db segredo")))
    r = cliente.get("/api/dev/utilizadores")
    assert r.status_code == 500 and r.headers["X-Request-ID"] and "segredo" not in r.text
    assert METRICAS.eventos_na_janela("http_erros_5xx", 60) == antes + 1


def test_unknown_http_methods_do_not_create_metric_labels(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LACATONI_METRICS_TOKEN", "t" * 20)
    api.request("FOOBAR", "/api/me")
    txt = api.get("/metrics", headers={"Authorization": "Bearer " + "t" * 20}).text
    assert "FOOBAR" not in txt and 'metodo="OUTRO"' in txt


def test_openapi_docs_only_outside_production(api: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert api.get("/api/docs").status_code == 200
    monkeypatch.setenv("LACATONI_ENV", "prod")
    monkeypatch.delenv("LACATONI_DEV_LOGIN")
    monkeypatch.setenv("LACATONI_STORAGE_SECRET", "s" * 40)
    monkeypatch.setenv("LACATONI_2FA_SECRET", "t" * 40)
    monkeypatch.setenv("LACATONI_DATABASE_URL", "postgresql://u:forte@h/" + "x")
    prod = TestClient(criar_app())
    assert prod.get("/api/docs").status_code == 404 and prod.get("/api/openapi.json").status_code == 404


@pytest.mark.parametrize("corpo", [
    {"cor": "AZBR", "tamanho": "S", "qtd": 0}, {"cor": "AZBR", "tamanho": "S", "qtd": 10**12},
    {"cor": "AZBR", "tamanho": "S", "qtd": 1, "preco_unit": "-1"}, {"cor": "AZBR", "tamanho": "S", "qtd": 1, "preco_unit": "1e30"},
    {"cor": "AZBR", "tamanho": "S", "qtd": 1, "preco_unit": "NaN"},
    {"cor": "x" * 50, "tamanho": "S", "qtd": 1},
    {"cor": "AZBR", "tamanho": "S", "qtd": 1, "personalizacoes": [{"valor": "só valor"}]},
    {"cor": "AZBR", "tamanho": "S", "qtd": 1, "personalizacoes": [{"codigo": "A", "valor": "v"}] * 21},
])
def test_line_payload_limits(api: TestClient, conn: psycopg.Connection, corpo: dict[str, object]) -> None:
    uid, pid, vid, sku = _rascunho(api, conn)
    codigo = conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone()[0]  # type: ignore[index]
    r = api.post(f"/api/versoes/{vid}/linhas", headers=h(uid), json={"sku_codigo": codigo, **corpo})
    assert r.status_code == 422, r.text


def test_grid_limits_and_duplicate_sizes(api: TestClient, conn: psycopg.Connection) -> None:
    uid, pid, vid, sku = _rascunho(api, conn)
    codigo = conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone()[0]  # type: ignore[index]
    rev = api.get(f"/api/propostas/{pid}", headers=h(uid)).json()["revisao"]

    def post(qs: dict[str, int]) -> int:
        return api.post(f"/api/versoes/{vid}/grelha", headers=h(uid), json={
            "sku_codigo": codigo, "cor": "AZBR", "preco_unit": "1", "quantidades": qs, "revisao": rev}).status_code
    assert post({"TS": 1, "ts": 2}) == 422                                  # o mesmo tamanho em duas grafias
    assert post({f"T{i}": 1 for i in range(31)}) == 422                   # demasiadas entradas
    assert post({"S": 10**12}) == 422
    assert post({"S": -1}) == 422


def test_database_errors_are_4xx_not_500(api: TestClient, conn: psycopg.Connection) -> None:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    # código com formato inválido para o catálogo: 422 (validado no domínio)
    assert api.post("/api/manutencao/catalogos/molde", json={"codigo": "AB", "nome": "x"}, headers=h(adm.id)).status_code == 422
    assert api.post("/api/manutencao/catalogos/cor", json={"codigo": "ABC", "nome": "x"}, headers=h(adm.id)).status_code == 422
    # limiares fora de limites / não finitos
    for corpo in ({"atencao_h": 1, "critico_h": 10**9}, {"atencao_h": 0, "critico_h": 2}, {"atencao_h": "NaN", "critico_h": 2}):
        assert api.put("/api/pipeline/limiares/aguarda_cliente", json=corpo, headers=h(adm.id)).status_code == 422
    assert api.put("/api/pipeline/limiares/inventado", json={"atencao_h": 1, "critico_h": 2}, headers=h(adm.id)).status_code == 422


def test_catalog_codes_are_case_insensitive_on_every_route(api: TestClient, conn: psycopg.Connection) -> None:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    assert api.post("/api/manutencao/catalogos/cor", json={"codigo": "q9", "nome": "Nove"}, headers=h(adm.id)).status_code == 201
    assert api.patch("/api/manutencao/catalogos/cor/q9", json={"nome": "Nove B"}, headers=h(adm.id)).status_code == 200
    assert api.post("/api/manutencao/catalogos/cor/q9/ativo", json={"ativo": False}, headers=h(adm.id)).status_code == 200
    antes = conn.execute("SELECT dados FROM auditoria WHERE objeto_id = 'Q9' AND acao = 'atualizar'").fetchone()
    assert antes is not None and antes[0]["antes"]["nome"] == "Nove"      # a auditoria guarda o valor anterior


def test_edit_of_a_sent_version_is_a_clean_conflict(api: TestClient, conn: psycopg.Connection) -> None:
    uid, pid, vid, sku = _rascunho(api, conn)
    codigo = conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone()[0]  # type: ignore[index]
    rev = api.get(f"/api/propostas/{pid}", headers=h(uid)).json()["revisao"]
    conn.execute("UPDATE proposta_versao SET estado = 'pendente', enviada_por = %s, enviada_em = now() WHERE id = %s",
                 (uid, vid))
    r = api.post(f"/api/versoes/{vid}/grelha", headers=h(uid), json={
        "sku_codigo": codigo, "cor": "AZBR", "preco_unit": "1", "quantidades": {"S": 1}, "revisao": rev})
    assert r.status_code == 409 and "rascunho" in r.json()["erro"]


def test_the_list_never_hides_a_commercials_older_proposals(api: TestClient, conn: psycopg.Connection) -> None:
    """O limite da lista aplica-se ao que a pessoa vê e procura, não às propostas da empresa toda."""
    ana, rui, admin = (novo_utilizador(conn, p) for p in (Papel.COMERCIAL, Papel.COMERCIAL, Papel.ADMINISTRACAO))
    cli = novo_cliente(conn)
    velha = api.post("/api/propostas", json={"cliente_id": cli}, headers=h(ana.id)).json()
    outro = conn.execute("INSERT INTO cliente (nome) VALUES ('Muitas 100% Lda') RETURNING id").fetchone()
    assert outro
    conn.execute("INSERT INTO proposta (numero, cliente_id, comercial_id)"
                 " SELECT 'LAC-P-2020-' || lpad(g::text, 4, '0'), %s, %s FROM generate_series(1, 305) g", (outro[0], rui.id))
    assert [p["id"] for p in api.get("/api/propostas", headers=h(ana.id)).json()] == [velha["id"]]
    assert [p["id"] for p in api.get("/api/propostas", params={"q": velha["numero"].lower()},
                                     headers=h(admin.id)).json()] == [velha["id"]]
    estado = api.get("/api/propostas", headers=h(ana.id)).json()[0]["estado"]
    assert velha["id"] in [p["id"] for p in api.get("/api/propostas", params={"estado": estado, "q": "clube"},
                                                    headers=h(admin.id)).json()]
    assert len(api.get("/api/propostas", headers=h(admin.id)).json()) == 300
    assert len(api.get("/api/propostas", params={"q": "100%"}, headers=h(admin.id)).json()) == 300
    assert api.get("/api/propostas", params={"q": "1_0% "}, headers=h(admin.id)).json() == []       # % e _ são texto


def test_every_answer_has_the_security_headers(api: TestClient) -> None:
    for caminho in ("/", "/app.js", "/api/me", "/healthz"):
        r = api.get(caminho)
        politica = r.headers["content-security-policy"]
        assert "default-src 'self'" in politica and "frame-ancestors 'none'" in politica
        assert "script-src" not in politica                                       # nada de 'unsafe-inline' em scripts
        assert r.headers["x-content-type-options"] == "nosniff" and r.headers["referrer-policy"] == "no-referrer"
    assert api.get("/api/me").headers["cache-control"] == "no-store"              # dados de clientes fora da cache


def test_oversized_bodies_are_refused_before_being_read(api: TestClient, conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    grande = b'{"email": "' + b"a" * 1_100_000 + b'"}'
    tipo = {"Content-Type": "application/json", "X-Requested-With": "lacatoni"}
    r = api.post("/api/auth/entrar", content=grande, headers=tipo)
    assert r.status_code == 413 and r.headers["x-request-id"]

    def aos_bocados() -> Iterator[bytes]:                                         # sem Content-Length
        for _ in range(12):
            yield b" " * 100_000
    assert api.post("/api/propostas", content=aos_bocados(), headers={**tipo, **h(ana.id)}).status_code == 413


def test_a_stuck_query_does_not_hold_the_app(api: TestClient, conn: psycopg.Connection) -> None:
    from lacatoni_ops.web.comum import get_conn
    pedido = get_conn()
    ligacao = next(pedido)
    for chave in ("statement_timeout", "idle_in_transaction_session_timeout"):
        valor = ligacao.execute("SELECT setting::int FROM pg_settings WHERE name = %s", (chave,)).fetchone()
        assert valor and 0 < valor[0] <= 60_000
    pedido.close()


def test_a_mockup_of_several_megabytes_is_accepted(api: TestClient, conn: psycopg.Connection) -> None:
    """A entrega de maquetes aceita até 25 MB de ficheiro; o limite de 1 MB das outras rotas não se aplica aqui."""
    from lacatoni_ops.web.protecao import limite_do_corpo

    assert limite_do_corpo("/api/design/tarefas/7/maquete") >= 34 * 1024 * 1024
    assert limite_do_corpo("/api/design/tarefas/7/alteracao") == 1024 * 1024
    for rota in ("/api/versoes/3/csv/importar", "/api/precos/importar", "/api/adocao/importar"):
        assert limite_do_corpo(rota) >= 8 * 1024 * 1024, rota


def test_skus_are_never_generated_on_an_unconfirmed_sage_check_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    """Falha fechado: sem LACATONI_SAGE_VERIFICADO, só desenvolvimento e testes assumem o Sage verificado (PE-203)."""
    from lacatoni_ops.web.app import sage_verificado

    monkeypatch.delenv("LACATONI_SAGE_VERIFICADO", raising=False)
    monkeypatch.setenv("LACATONI_ENV", "prod")
    assert sage_verificado() is False
    monkeypatch.setenv("LACATONI_ENV", "dev")
    assert sage_verificado() is True
    monkeypatch.setenv("LACATONI_SAGE_VERIFICADO", "0")
    assert sage_verificado() is False


def test_sizes_come_in_their_own_order_not_by_code(api: TestClient, conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    for i, (codigo, nome) in enumerate((("XS", "XS"), ("MM", "M"), ("LL", "L"), ("XL", "XL"))):
        adicionar_valor(conn, "tamanho", codigo, nome, ordem=i)
    tamanhos = api.get("/api/catalogos", headers=h(ana.id)).json()["tamanho"]
    assert [t["codigo"] for t in tamanhos] == ["XS", "MM", "LL", "XL"]
