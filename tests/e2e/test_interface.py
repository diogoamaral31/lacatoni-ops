"""PE-007: testes da interface num browser a sério, sobre os dados de demonstração.

Só correm com LACATONI_E2E=1 (precisam do Chromium): `docker compose --profile e2e run --rm e2e`.
Qualquer exceção de JavaScript, erro na consola ou resposta 5xx faz falhar o teste.
"""
from __future__ import annotations

import importlib.util
import os
import re
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import parse_qs, urlsplit

import psycopg
import pytest

from lacatoni_ops import comercial as com
from lacatoni_ops import design as des
from lacatoni_ops.platform.authz import Papel, Utilizador
from lacatoni_ops.web import criar_app
from tests.conftest import TEST_URL
from tests.helpers import novo_pedido_artigo

if os.environ.get("LACATONI_E2E") != "1":
    pytest.skip("testes da interface: definir LACATONI_E2E=1", allow_module_level=True)

import uvicorn  # noqa: E402
from playwright.sync_api import Browser, ConsoleMessage, Page, Route, expect, sync_playwright  # noqa: E402

from tests.integration.test_sso import ambiente, claims  # noqa: E402

pytestmark = pytest.mark.db
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
RAIZ = Path(__file__).parents[2]


def _seed() -> ModuleType:
    spec = importlib.util.spec_from_file_location("seed_demo", RAIZ / "scripts" / "seed_demo.py")
    assert spec and spec.loader
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture
def servidor(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[str]:
    """A app com os dados de demonstração, num porto livre."""
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_DEV_LOGIN", "1")
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    _seed().main()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porto = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(criar_app(), host="127.0.0.1", port=porto, log_level="warning"))
    fio = threading.Thread(target=server.run, daemon=True)
    fio.start()
    limite = time.monotonic() + 20
    while not server.started:
        assert fio.is_alive() and time.monotonic() < limite, "o servidor não arrancou"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{porto}"
    server.should_exit = True
    fio.join(timeout=10)


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def page(browser: Browser, servidor: str) -> Iterator[Page]:
    contexto = browser.new_context(base_url=servidor, locale="pt-PT")
    p = contexto.new_page()
    erros: list[str] = []

    def consola(m: ConsoleMessage) -> None:
        # "Failed to load resource" é o 401 esperado do ecrã de entrada; os 5xx apanham-se abaixo
        if m.type == "error" and "Failed to load resource" not in m.text:
            erros.append(m.text)

    p.on("console", consola)
    p.on("pageerror", lambda e: erros.append(str(e)))
    p.on("response", lambda r: erros.append(f"{r.status} {r.url}") if r.status >= 500 else None)
    yield p
    contexto.close()
    assert erros == []


def entrar(page: Page, nome: str) -> None:
    page.goto("/")
    page.locator("button.user", has_text=nome).click()
    expect(page.locator("#me b")).to_have_text(nome)


def sair(page: Page) -> None:
    page.locator("#sair").click()
    expect(page.locator("#login h1")).to_be_visible()


def aviso(page: Page, texto: str) -> None:
    expect(page.locator("#toast")).to_have_text(texto)


def _utilizador(conn: psycopg.Connection, nome: str, *papeis: Papel) -> Utilizador:
    row = conn.execute("SELECT id FROM utilizador WHERE nome = %s", (nome,)).fetchone()
    assert row
    return Utilizador(row[0], frozenset(papeis))


def _com_maquete_pedida(conn: psycopg.Connection) -> tuple[int, int, int]:
    """(proposta, versão, tarefa) da proposta de demonstração que espera pelo Design."""
    row = conn.execute("SELECT t.proposta_id, v.id, t.id FROM design_tarefa t JOIN proposta_versao v"
                       " ON v.proposta_id = t.proposta_id WHERE t.estado = 'pedida'").fetchone()
    assert row
    return int(row[0]), int(row[1]), int(row[2])


@pytest.mark.parametrize("nome", ["Ana Comercial", "Marta Design", "Paulo Validador", "Admin Lacatoni"])
def test_every_menu_page_opens_without_errors(page: Page, nome: str) -> None:
    entrar(page, nome)
    paginas = [a.get_attribute("href") for a in page.locator("#nav a").all()]
    assert len(paginas) >= 2
    for pagina in paginas:
        page.goto("about:blank")              # de raiz: o título da página anterior não conta
        page.goto(f"/{pagina}")
        expect(page.locator("#main h1"), pagina or "").to_be_visible()


def test_commercial_creates_a_proposal_and_adds_a_line(page: Page) -> None:
    entrar(page, "Ana Comercial")
    page.locator("#nova").click()
    page.locator("#dialog #ok").click()
    expect(page.locator(".tabs .tab")).to_have_text(re.compile("v1"))
    page.locator("#add").click()
    page.locator("#sku").fill("26LC012COAZBRXL")
    page.locator("#cor").fill("AZBR")
    page.locator("#tam").select_option("XL")
    page.locator("#qtd").fill("12")
    page.locator("#dialog #ok").click()
    linha = page.locator("#main tr", has_text="26LC012COAZBRXL")
    expect(linha).to_be_visible()
    expect(linha).to_contain_text("12")


def test_design_delivers_and_commercial_swaps_and_cancels(page: Page, conn: psycopg.Connection) -> None:
    pid, _, _ = _com_maquete_pedida(conn)
    entrar(page, "Marta Design")
    page.locator('#nav a[href="#/design"]').click()
    page.locator("[data-e]").click()
    page.locator("#fi").set_input_files({"name": "m1.png", "mimeType": "image/png", "buffer": PNG})
    page.locator("#dialog #ok").click()
    aviso(page, "Maquete entregue")
    sair(page)

    outro = novo_pedido_artigo(conn)
    entrar(page, "Ana Comercial")
    page.goto(f"/#/propostas/{pid}")
    expect(page.get_by_text("maquete 1: m1.png")).to_be_visible()
    page.locator("[data-troca]").click()
    page.locator("#pn").fill(str(outro))
    page.locator("#dialog #ok").click()
    aviso(page, "Artigo trocado")
    expect(page.locator("#main")).to_contain_text("À espera do Design")

    page.locator("[data-cancela]").click()
    page.locator("#mc").fill("o cliente desistiu desta peça")
    page.locator("#dialog #ok").click()
    aviso(page, "Pedido cancelado")
    expect(page.locator("[data-tarefa]")).to_have_text("Pedir maquete: Camisola nova")


def test_the_new_mockup_shows_in_the_comparison_between_versions(page: Page, conn: psycopg.Connection) -> None:
    pid, v1, tid = _com_maquete_pedida(conn)
    ana = _utilizador(conn, "Ana Comercial", Papel.COMERCIAL)
    marta = _utilizador(conn, "Marta Design", Papel.DESIGN)
    des.entregar_maquete(conn, tarefa_id=tid, ficheiro_hash="a" * 64, nome="m1.png", autor=marta)
    des.enviar_versao_com_maquetes(conn, versao_id=v1, autor=ana, email_envio_id="<e2e@lacatoni.local>")
    com.pedir_alteracao(conn, versao_id=v1, autor=ana, evidencia="outro emblema")
    des.pedir_alteracao_maquete(conn, tarefa_id=tid, motivo="emblema maior", autor=ana)
    des.entregar_maquete(conn, tarefa_id=tid, ficheiro_hash="b" * 64, nome="m2.png", autor=marta)

    entrar(page, "Ana Comercial")
    page.goto(f"/#/propostas/{pid}")
    expect(page.locator(".diffc")).to_contain_text("maquete: n.º 1 · m1.png → n.º 2 · m2.png")


def test_commercial_abandons_a_change_and_returns_to_the_approved_version(page: Page, conn: psycopg.Connection) -> None:
    pid, v1, tid = _com_maquete_pedida(conn)
    ana = _utilizador(conn, "Ana Comercial", Papel.COMERCIAL)
    des.entregar_maquete(conn, tarefa_id=tid, ficheiro_hash="a" * 64, nome="m1.png",
                         autor=_utilizador(conn, "Marta Design", Papel.DESIGN))
    des.enviar_versao_com_maquetes(conn, versao_id=v1, autor=ana, email_envio_id="<e2e@lacatoni.local>")
    com.decidir_versao(conn, versao_id=v1, decisao=com.Decisao.APROVAR, autor=ana, evidencia="ok por email")

    entrar(page, "Ana Comercial")
    page.goto(f"/#/propostas/{pid}")
    page.locator("#a-nv").click()
    aviso(page, "Nova versão criada")
    page.locator("#a-desist").click()
    page.locator("#md").fill("o cliente fica com o que aprovou")
    page.locator("#dialog #ok").click()
    aviso(page, "Alteração abandonada")
    expect(page.locator("#main h1 .pill")).to_have_text("A codificar")
    expect(page.locator(".tab.on")).to_contain_text("v1")
    expect(page.locator("#main")).to_contain_text("abandonada: o cliente fica com o que aprovou")
    expect(page.locator("#a-desist")).to_have_count(0)


def test_a_rejected_sku_is_corrected_and_generated_again(page: Page, conn: psycopg.Connection) -> None:
    row = conn.execute("SELECT p.id FROM proposta p JOIN proposta_versao v ON v.proposta_id = p.id"
                       " JOIN proposta_linha l ON l.versao_id = v.id JOIN linha_sku ls ON ls.linha_id = l.id").fetchone()
    assert row
    pid = int(row[0])
    entrar(page, "Paulo Validador")
    page.locator('#nav a[href="#/skus"]').click()
    page.locator("#main input[type=checkbox]").last.check()
    page.locator('[data-a="rejeitado"]').click()
    page.locator("#te").select_option("prefixo")
    page.locator("#mo").fill("o prefixo é o do clube")
    page.locator("#dialog #ok").click()
    aviso(page, "Validação registada")
    sair(page)

    entrar(page, "Rui Comercial")
    page.goto(f"/#/propostas/{pid}")
    expect(page.locator("#main")).to_contain_text("o prefixo é o do clube")
    page.locator("[data-corrigir]").click()
    page.locator("#cx").select_option("LC")
    page.locator("#dialog #ok").click()
    aviso(page, "Artigo corrigido: gera os SKUs")
    page.locator("#a-skus").click()
    aviso(page, "SKUs gerados")
    expect(page.locator("#main h1 .pill")).to_have_text("Aguarda validação SKU")
    expect(page.locator("#main table")).to_contain_text("LC")
    expect(page.locator("#main")).not_to_contain_text("o prefixo é o do clube")


def test_administrator_sets_the_prefix_of_a_client(page: Page) -> None:
    entrar(page, "Admin Lacatoni")
    page.locator('#nav a[href="#/clientes"]').click()
    linha = page.locator("#main tr", has_text="Cliente Novo, Lda.")
    expect(linha).to_contain_text("sem prefixo")
    linha.get_by_role("button", name="Editar").click()
    page.locator("#pxa").select_option("LC")
    page.locator("#pxa").select_option("MT")
    page.locator('[data-tira="LC"]').click()
    page.locator("#dialog #ok").click()
    aviso(page, "Prefixos gravados")
    expect(linha.locator(".pill")).to_have_text("MT")


def test_administrator_creates_and_deactivates_a_user(page: Page) -> None:
    entrar(page, "Admin Lacatoni")
    page.locator('#nav a[href="#/utilizadores"]').click()
    page.locator("#novo").click()
    page.locator("#un").fill("Teresa Nova")
    page.locator("#ue").fill("teresa@lacatoni.local")
    page.locator('.up[value="comercial"]').check()
    page.locator("#dialog #ok").click()
    linha = page.locator("#main tr", has_text="Teresa Nova")
    expect(linha).to_contain_text("Comercial")
    linha.get_by_role("button", name="Desativar").click()
    expect(linha.get_by_role("button", name="Reativar")).to_be_visible()


def test_sign_in_with_microsoft_against_a_fake_provider(page: Page, servidor: str, conn: psycopg.Connection,
                                                        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    falso = ambiente(monkeypatch, tmp_path, servidor)
    conn.execute("UPDATE utilizador SET email = 'ana@lacatoni.pt' WHERE nome = 'Ana Comercial'")
    quem: dict[str, Any] = {"preferred_username": "desconhecido@lacatoni.pt", "oid": "oid-outro"}

    def microsoft(rota: Route) -> None:
        """A app manda o browser para a Microsoft; o falso devolve-o logo ao callback."""
        resposta = rota.fetch(max_redirects=0)
        pedido = {k: v[0] for k, v in parse_qs(urlsplit(resposta.headers["location"]).query).items()}
        falso.claims = claims(pedido["nonce"], **quem)
        destino = f"/api/auth/callback?code=abc&state={pedido['state']}"
        rota.fulfill(status=200, content_type="text/html", headers={"set-cookie": resposta.headers["set-cookie"]},
                     body=f'<meta http-equiv="refresh" content="0;url={destino}">')

    page.route("**/api/auth/login", microsoft)
    page.goto("/")
    expect(page.locator("button.user")).to_have_count(0)          # sem login de desenvolvimento
    page.locator("#entrar-ms").click()
    expect(page.locator("#erro-login")).to_contain_text("não tem acesso")

    quem.update(preferred_username="Ana@Lacatoni.pt", oid="oid-ana")
    page.locator("#entrar-ms").click()
    expect(page.locator("#me b")).to_have_text("Ana Comercial")
    sair(page)
    page.reload()
    expect(page.locator("#entrar-ms")).to_be_visible()
