"""PE-007: testes da interface num browser a sério, sobre os dados de demonstração.

Só correm com LACATONI_E2E=1 (precisam do Chromium): `docker compose --profile e2e run --rm e2e`.
Qualquer exceção de JavaScript, erro na consola ou resposta 5xx faz falhar o teste.
"""
from __future__ import annotations

import importlib.util
import os
import re
import socket
import struct
import threading
import time
import zlib
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import psycopg
import pytest

from lacatoni_ops import agente, comunicacao, producao
from lacatoni_ops import comercial as com
from lacatoni_ops import design as des
from lacatoni_ops.agente.simulador import InterpretadorSimulado, injetar_simulados
from lacatoni_ops.comunicacao import CanalClienteFake
from lacatoni_ops.interpretacao import InterpretadorFalso, QuotaDiariaEsgotada
from lacatoni_ops.platform import totp
from lacatoni_ops.platform.authz import Papel, Utilizador
from lacatoni_ops.platform.consumidor import processar_um
from lacatoni_ops.platform.flags import set_flag
from lacatoni_ops.platform.storage import armazem_do_ambiente
from lacatoni_ops.web import criar_app, experiencia
from tests.conftest import TEST_URL
from tests.helpers import novo_pedido_artigo, produzir

if os.environ.get("LACATONI_E2E") != "1":
    pytest.skip("testes da interface: definir LACATONI_E2E=1", allow_module_level=True)

import uvicorn  # noqa: E402
from playwright.sync_api import (  # noqa: E402
    Browser,
    ConsoleMessage,
    Page,
    Route,
    expect,
    sync_playwright,
)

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


def _guardar_png() -> str:
    """O PDF leva a maquete lá dentro: tem de ser uma imagem a sério (um pixel)."""
    def bloco(tipo: bytes, dados: bytes) -> bytes:
        return struct.pack(">I", len(dados)) + tipo + dados + struct.pack(">I", zlib.crc32(tipo + dados))
    imagem = (PNG[:8] + bloco(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
              + bloco(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + bloco(b"IEND", b""))
    return armazem_do_ambiente().guardar(imagem, tipo="image/png", nome="m1.png").sha256


@pytest.mark.parametrize("nome", ["Ana Comercial", "Marta Design", "Paulo Validador", "Admin Lacatoni", "Nuno Produção"])
def test_every_menu_page_opens_without_errors(page: Page, nome: str) -> None:
    entrar(page, nome)
    paginas = [a.get_attribute("href") for a in page.locator("#nav a").all()]
    assert len(paginas) >= 2
    for pagina in paginas:
        page.goto("about:blank")              # de raiz: o título da página anterior não conta
        page.goto(f"/{pagina}")
        expect(page.locator("#main h1"), pagina or "").to_be_visible()


def test_the_commercial_menu_has_only_their_own_dashboards(page: Page) -> None:
    """Privilégio mínimo: o comercial vê o seu pipeline, não os KPIs da empresa nem a produção de todos."""
    entrar(page, "Ana Comercial")
    menu = [a.get_attribute("href") for a in page.locator("#nav a").all()]
    assert "#/pipeline" in menu
    assert "#/kpis" not in menu and "#/producao" not in menu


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


def test_commercial_sends_to_the_client_and_registers_the_approval(page: Page, conn: psycopg.Connection) -> None:
    pid, v1, tid = _com_maquete_pedida(conn)
    des.entregar_maquete(conn, tarefa_id=tid, ficheiro_hash=_guardar_png(), nome="m1.png",
                         autor=_utilizador(conn, "Marta Design", Papel.DESIGN))
    entrar(page, "Ana Comercial")
    page.goto(f"/#/propostas/{pid}")
    page.locator("#a-enviar").click()
    page.locator("#para").select_option("rui@leoes.pt")
    page.locator("#prep").click()
    expect(page.locator("#pv")).to_contain_text("1 maquete(s)")
    assert conn.execute("SELECT estado FROM proposta_versao WHERE id = %s", (v1,)).fetchone() == ("rascunho",)
    page.locator("#conf").click()                                  # só sai depois de confirmar
    aviso(page, "Email enviado (canal de desenvolvimento: não sai para fora)")

    page.locator("#a-resp").click()
    page.locator("#t").select_option("aprovacao")
    page.locator("#ev").fill("Aprovado, podem avançar.")
    page.locator("#em").fill("rui@leoes.pt")
    page.locator("#dialog #ok").click()
    aviso(page, "Resposta registada")
    expect(page.locator("#main h1 .pill")).to_have_text("A codificar")


def test_a_requested_change_opens_a_new_version(page: Page, conn: psycopg.Connection) -> None:
    row = conn.execute("SELECT v.proposta_id FROM proposta_versao v JOIN proposta p ON p.id = v.proposta_id"
                       " WHERE v.estado = 'pendente'").fetchone()
    assert row
    entrar(page, "Ana Comercial")
    page.goto(f"/#/propostas/{row[0]}")
    page.locator("#a-resp").click()
    page.locator("#t").select_option("alteracao")
    page.locator("#ev").fill("Aprovo, mas com mais 10 XL.")
    page.locator("#em").fill("rui@leoes.pt")
    page.locator("#dialog #ok").click()
    aviso(page, "Resposta registada")
    expect(page.locator(".tabs .tab", has_text="v2")).to_be_visible()
    expect(page.locator("#a-enviar")).to_be_visible()


def test_validator_approves_the_skus(page: Page) -> None:
    entrar(page, "Paulo Validador")
    page.locator('#nav a[href="#/skus"]').click()
    page.locator('[data-a="aprovado"]').click()
    aviso(page, "Seleciona pelo menos um SKU")
    for caixa in page.locator(".ck").all():
        caixa.check()
    page.locator('[data-a="aprovado"]').click()
    aviso(page, "Validação registada")
    expect(page.locator("#main")).to_contain_text("Nada por validar.")


def test_administrator_imports_a_price_table(page: Page) -> None:
    entrar(page, "Admin Lacatoni")
    page.locator('#nav a[href="#/precos"]').click()
    cabecalho = "tipo;chave;escalao_qtd;valor;inicio;fim\n"
    page.locator("#csv").fill(cabecalho + "pai;26MT126;1;abc;2030-01-01;2030-12-31")
    page.locator("#pv").click()
    expect(page.locator("#out")).to_contain_text("linha 2")
    expect(page.locator("#imp")).to_be_disabled()                  # com erros não se importa nada
    page.locator("#csv").fill(cabecalho + "pai;26MT126;1;9,50;2030-01-01;2030-12-31")
    page.locator("#pv").click()
    expect(page.locator("#out")).to_contain_text("1 linhas válidas")
    page.locator("#n").fill("Tabela 2030")
    page.locator("#imp").click()
    aviso(page, "Tabela importada")
    expect(page.locator(".card", has_text="Importações")).to_contain_text("Tabela 2030")


def test_commercial_imports_the_client_csv(page: Page) -> None:
    entrar(page, "Ana Comercial")
    page.locator("#nova").click()
    page.locator("#dialog #ok").click()
    page.locator("#csv").click()
    texto = "Talla;Colour;Quantos\nXL;AZBR;12\nM;AZBR;5\n"
    page.locator("#fi").set_input_files({"name": "equipa.csv", "mimeType": "text/csv", "buffer": texto.encode()})
    page.locator("#sk").fill("26LC012COAZBRXL")
    page.locator("#pv").click()
    for campo, coluna in (("cor", "Colour"), ("tamanho", "Talla"), ("quantidade", "Quantos")):
        page.locator(f'[data-campo="{campo}"]').select_option(coluna)
    page.locator("#gm").click()
    expect(page.locator("#res")).to_contain_text("2 linha(s), 17 unidade(s).")
    page.locator("#imp").click()
    aviso(page, "Linhas importadas")
    expect(page.locator("#main tr", has_text="26LC012COAZBRXL")).to_contain_text("12")
    expect(page.locator("#main tr", has_text="26LC012COAZBRMM")).to_contain_text("5")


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
    page.locator("#dialog .btn", has_text="Fechar").click()               # o link de acesso
    linha = page.locator("#main tr", has_text="Teresa Nova")
    expect(linha).to_contain_text("Comercial")
    expect(linha).to_contain_text("sem palavra-passe")
    linha.get_by_role("button", name="Desativar").click()
    expect(linha.get_by_role("button", name="Reativar")).to_be_visible()


def test_a_new_administrator_sets_a_password_and_the_authenticator(page: Page) -> None:
    entrar(page, "Admin Lacatoni")
    page.locator('#nav a[href="#/utilizadores"]').click()
    page.locator("#novo").click()
    page.locator("#un").fill("Teresa Nova")
    page.locator("#ue").fill("teresa@lacatoni.local")
    page.locator('.up[value="administracao"]').check()
    page.locator("#dialog #ok").click()
    link = page.locator("#link").input_value()
    assert "/#/definir/" in link
    page.locator("#dialog .btn", has_text="Fechar").click()
    sair(page)

    page.goto(link)
    page.locator("#ns").fill("cavalo correto bateria")
    page.locator("#ns2").fill("cavalo correto bateria")
    page.locator("#definir").click()
    expect(page.locator("#feito")).to_contain_text("Já podes entrar")
    page.locator("#ir").click()
    page.locator("#le").fill("teresa@lacatoni.local")
    page.locator("#ls").fill("outra frase qualquer")
    page.locator("#entrar").click()
    expect(page.locator("#erro-login")).to_contain_text("email ou palavra-passe errados")
    page.locator("#ls").fill("cavalo correto bateria")
    page.locator("#entrar").click()
    segredo = page.locator("#segredo").inner_text().replace(" ", "")
    page.locator("#codigo").fill(totp.codigo(segredo, time.time()))
    page.locator("#confirmar").click()
    expect(page.locator("#recuperacao li")).to_have_count(10)
    page.locator("#continuar").click()
    expect(page.locator("#me b")).to_have_text("Teresa Nova")


def test_administrator_imports_the_proposals_in_progress(page: Page) -> None:
    entrar(page, "Admin Lacatoni")
    page.locator('#nav a[href="#/arranque"]').click()
    texto = ("referencia;cliente;comercial;artigo;descricao;cor;tamanho;quantidade;preco;fora\n"
             'OUT-1;"Cliente Novo, Lda.";ana@lacatoni.local;26LC012COAZBRXL;;;;10;12,50;\n'
             "OUT-2;Clube Antigo;;;;;;;;já está em produção\n"
             "OUT-3;Ninguém;ana@lacatoni.local;26LC012COAZBRXL;;;;1;1;\n")
    page.locator("#fi").set_input_files({"name": "curso.csv", "mimeType": "text/csv", "buffer": texto.encode()})
    page.locator("#pv").click()
    expect(page.locator("#out")).to_contain_text("linha 4: cliente desconhecido")
    expect(page.locator("#out tr", has_text="OUT-1")).to_contain_text("125,00")
    page.locator("#imp").click()
    aviso(page, "1 proposta criada, 1 de fora, 1 por corrigir")
    expect(page.locator("#feitas tr", has_text="OUT-2")).to_contain_text("já está em produção")
    semana = page.locator("#uso tr", has=page.locator("input")).first
    semana.locator("input").fill("4")
    semana.get_by_role("button", name="Gravar").click()
    aviso(page, "Semana gravada")
    expect(semana.locator("input")).to_have_value("4")
    page.locator("#feitas tr", has_text="OUT-1").locator("a").click()
    expect(page.locator("#main")).to_contain_text("26LC012COAZBRXL")


def test_commercial_finds_the_guide_and_the_support_contact(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LACATONI_SUPORTE", "Grupo de WhatsApp do piloto")
    entrar(page, "Ana Comercial")
    expect(page.locator('#nav a[href="#/arranque"]')).to_have_count(0)
    page.locator('#nav a[href="#/ajuda"]').click()
    expect(page.locator("#suporte")).to_contain_text("Grupo de WhatsApp do piloto")


def _aprovada_sem_artigos_novos(conn: psycopg.Connection) -> int:
    row = conn.execute("SELECT proposta_id, id FROM proposta_versao WHERE email_envio_id = '<seed-p1@lacatoni.local>'"
                       ).fetchone()
    assert row
    com.decidir_versao(conn, versao_id=row[1], decisao=com.Decisao.APROVAR,
                       autor=_utilizador(conn, "Ana Comercial", Papel.COMERCIAL), evidencia="ok por email")
    return int(row[0])


def test_production_finishes_work_in_an_area_and_reverts_it(page: Page, conn: psycopg.Connection) -> None:
    pid = _aprovada_sem_artigos_novos(conn)
    oid = producao.lancar(conn, pid)
    entrar(page, "Nuno Produção")
    expect(page.locator("#main h1")).to_have_text("Produção")                   # quem não vê propostas começa aqui
    expect(page.locator(".tab.on")).to_contain_text("Design")
    expect(page.locator("#carteira tr")).to_have_count(4)                       # cabeçalho e 3 tamanhos
    page.locator("#carteira tr").nth(1).locator("input").fill("10")
    page.locator("#carteira [data-c]").first.click()
    aviso(page, "Registado")
    expect(page.locator(".tab", has_text="Corte estendimento")).to_contain_text("· 10")
    page.goto(f"/#/producao/{oid}")
    page.locator("[data-r]").first.click()
    page.locator("#dialog #m").fill("contado a mais")
    page.locator("#dialog #ok").click()
    aviso(page, "Revertido")
    expect(page.locator("[data-r]")).to_have_count(0)


def test_planning_registers_the_invoice_made_in_the_sage(page: Page, conn: psycopg.Connection) -> None:
    pid = _aprovada_sem_artigos_novos(conn)
    produzir(conn, pid)
    entrar(page, "Admin Lacatoni")
    page.goto(f"/#/propostas/{pid}")
    expect(page.locator("h1 .pill")).to_have_text("Pronta a faturar")
    expect(page.locator("#a-canc")).to_have_count(0)
    page.locator("#a-fat").click()
    page.locator("#dialog #rf").fill("FA 2026/123")
    page.locator("#dialog #ok").click()
    aviso(page, "Fatura registada")
    expect(page.locator("h1 .pill")).to_have_text("Registada")


def test_commercial_reviews_a_suggestion_applies_it_and_answers(page: Page, conn: psycopg.Connection) -> None:
    """PE-401 a PE-404: nada vem escolhido, vê-se o resultado antes, e a resposta só sai por ação da pessoa."""
    entrar(page, "Ana Comercial")
    page.locator('#nav a[href="#/sugestoes"]').click()
    expect(page.locator("#main h1")).to_have_text("Sugestões")
    page.locator("tr.link").click()
    expect(page.locator(".email")).to_contain_text("passam de 40 para 45")
    assert page.locator(".op input:checked").count() == 0
    page.locator("#ver").click()
    aviso(page, "Falta decidir: escolhe aceitar, editar ou rejeitar em cada uma")
    page.locator('.op input[value="editar"]').check()
    page.locator('.op [data-c="quantidade"]').fill("46")
    page.locator("#ver").click()
    expect(page.locator("#resultado")).to_contain_text("40 → 46")
    page.locator("#aplicar").click()
    expect(page.locator("#dialog h2")).to_have_text("Responder ao cliente?")
    page.locator("#re").click()                                         # o rascunho diz 45 e a proposta ficou com 46
    expect(page.locator("#rv")).to_contain_text("45")
    page.locator("#rc").fill("Boa tarde, ficam 46 polos XL.")
    page.locator("#re").click()
    aviso(page, "Resposta enviada")
    expect(page.locator(".tabs")).to_contain_text("v2 · Rascunho")
    expect(page.locator("#sugestoes-da-proposta")).to_contain_text("alteração aplicada")
    page.locator("[data-erro]").click()
    page.locator("#de").fill("eram 47")
    page.locator("#dialog #ok").click()
    expect(page.locator("#sugestoes-da-proposta .pill.bad")).to_have_text("erro detetado depois")
    assert conn.execute("SELECT sem_edicao, acao FROM sugestao_decisao").fetchone() == (False, "alteracao")


def test_commercial_registers_an_approval_only_after_reading_it(page: Page, conn: psycopg.Connection) -> None:
    conn.execute("UPDATE mensagem SET corpo = 'Aprovado, podem avançar.' WHERE internet_message_id = '<demo-sugestao@exemplo>'")
    conn.execute("UPDATE interpretacao SET intent = 'aprovacao', sugestao = '{\"intent\": \"aprovacao\", \"confianca\": 0.9}',"
                 " relatorio = '{}'")
    entrar(page, "Ana Comercial")
    page.goto("/#/sugestoes")
    expect(page.locator("#main h1")).to_have_text("Sugestões")
    page.locator("tr.link").click()
    expect(page.locator("blockquote")).to_have_text("Aprovado, podem avançar.")
    expect(page.locator("#aprovar")).to_be_disabled()
    page.locator("#li").check()
    page.locator("#aprovar").click()
    page.locator("#rn").click()
    expect(page.locator(".tabs")).to_contain_text("v1 · Aprovada")


def test_admin_sends_the_access_link_by_email(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    entrar(page, "Admin Lacatoni")
    page.goto("/#/utilizadores")
    expect(page.locator("[data-cv]").first).to_be_visible()
    assert page.locator("[data-ce]").count() == 0                       # sem servidor de email não se oferece
    canal = CanalClienteFake()
    monkeypatch.setattr(comunicacao, "canal_email_do_ambiente", lambda: canal)
    monkeypatch.setenv("LACATONI_SMTP_HOST", "smtp.exemplo.pt")
    monkeypatch.setenv("LACATONI_URL_PUBLICA", "https://app.exemplo.pt")
    page.reload()
    page.on("dialog", lambda d: d.accept())
    page.locator("tr", has_text="Nuno Produção").locator("[data-ce]").click()
    aviso(page, "Link enviado para nuno@lacatoni.local")
    (msg,) = canal.mensagens.values()
    assert "https://app.exemplo.pt/#/definir/" in msg.corpo


def test_a_slow_page_does_not_replace_the_one_opened_after_it(page: Page) -> None:
    """Quem muda de página depressa não pode ficar a ver a anterior quando a resposta dela chega tarde."""
    entrar(page, "Ana Comercial")
    page.goto("/#/ajuda")
    expect(page.locator("#main h1")).not_to_have_text("Propostas")
    ajuda = page.locator("#main h1").inner_text()

    def atrasar(rota: Route) -> None:
        time.sleep(1)
        rota.continue_()
    page.route("**/api/propostas?*", atrasar)
    page.evaluate("location.hash = '#/propostas'")
    page.evaluate("location.hash = '#/ajuda'")
    page.wait_for_timeout(2000)
    expect(page.locator("#main h1")).to_have_text(ajuda)


def test_developer_tries_the_llm_with_an_invented_email(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    falso = InterpretadorFalso(QuotaDiariaEsgotada("x"), '{"intent": "duvida", "confianca": 0.9, "rascunho_resposta": "Bom dia"}')
    monkeypatch.setenv("LACATONI_LLM_API_KEY", "chave-inventada")
    monkeypatch.setattr(experiencia, "interpretador", lambda: falso)
    entrar(page, "Ana Comercial")
    page.goto("/#/sugestoes")
    page.fill("#xt", "Qual é o prazo de entrega?")
    page.click("#xe")
    aviso(page, "Confirma que o email é inventado")
    page.check("#xi")
    page.click("#xe")
    expect(page.locator("#xr")).to_contain_text("quota gratuita de hoje acabou")
    page.click("#xe")
    expect(page.locator(".email")).to_contain_text("Qual é o prazo de entrega?")
    expect(page.locator("h1 .pill")).to_have_text("Dúvida")


def test_an_unexpected_error_shows_the_request_id_to_report(page: Page) -> None:
    """Quem relata um erro dá este id ao plantão, que o procura nos registos (PE-214)."""
    entrar(page, "Ana Comercial")
    mensagem = page.evaluate("""async () => {
      window.fetch = async () => new Response(JSON.stringify({erro: "erro interno", id_pedido: "abcdef"}), {status: 500});
      return api("/propostas").catch(e => e.message); }""")
    assert mensagem == "erro interno (pedido abcdef)"


def test_administrator_authorizes_the_writer_and_repeats_what_failed(page: Page, conn: psycopg.Connection) -> None:
    pid = _aprovada_sem_artigos_novos(conn)
    vid = conn.execute("SELECT versao_aprovada_id FROM proposta WHERE id = %s", (pid,)).fetchone()
    assert vid
    conn.execute("INSERT INTO sage_comando (tipo, proposta_id, versao_id, referencia, payload, payload_hash, nonce,"
                 " assinatura, idempotency_key, estado, erro) VALUES ('CRIAR_ARTIGO', %s, %s, '26LC012', '{}', 'h', 'n', 'a',"
                 " 'k', 'FALHADO', 'falta a categoria')", (pid, vid[0]))
    entrar(page, "Admin Lacatoni")
    page.goto("/#/sage")
    page.fill("#dn", "escritor")
    page.click("#autorizar")
    expect(page.locator("#tk")).to_have_value(re.compile(r"^\S{30,}$"))
    page.click("#modal [data-fechar]")
    expect(page.locator("#modal")).to_be_hidden()
    expect(page.locator("#main")).to_contain_text("falta a categoria")
    page.click("[data-rep]")
    aviso(page, "Volta à fila")
    expect(page.locator("#main")).to_contain_text("Nada falhou")
    page.on("dialog", lambda d: d.accept())
    page.click("#revogar")
    expect(page.locator("#autorizar")).to_be_visible()


def test_the_app_wears_the_lacatoni_identity(page: Page, servidor: str) -> None:
    """PE-613: o logótipo e as fontes da marca, servidos pela própria app. Nenhum pedido sai para fora (RGPD e CSP)."""
    fora: list[str] = []
    page.on("request", lambda r: fora.append(r.url) if not r.url.startswith((servidor, "data:")) else None)
    page.goto("/")
    expect(page.locator("#login [role=img][aria-label=Lacatoni]")).to_be_visible()
    entrar(page, "Ana Comercial")
    expect(page.locator("aside [role=img][aria-label=Lacatoni]")).to_be_visible()
    titulo = page.locator("main h1").first
    expect(titulo).to_be_visible()
    assert "Bebas Neue" in titulo.evaluate("e => getComputedStyle(e).fontFamily")
    assert "Inter" in page.evaluate("() => getComputedStyle(document.body).fontFamily")
    page.evaluate("() => document.fonts.ready")
    carregadas = page.evaluate("() => [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family)")
    assert {"Bebas Neue", "Inter"} <= {f.strip('"') for f in carregadas}
    assert page.locator("link[rel=icon]").get_attribute("href") == "marca/favicon.svg"
    assert fora == []


def _agente_com_os_simulados(conn: psycopg.Connection, ids: list[str] | None = None) -> None:
    set_flag(conn, "agente.pedidos", True, autor="teste")
    injetar_simulados(conn, armazem_do_ambiente(), ids=ids)
    agente.semear(conn, so_sinteticas=True)
    passo = agente.passo_extrair(InterpretadorSimulado())
    while processar_um(conn, agente.FILA_EXTRAIR, passo) or processar_um(conn, agente.FILA_RESOLVER,
                                                                          agente.passo_resolver):
        pass


def test_the_commercial_confirms_the_draft_and_design_gets_the_task(page: Page, conn: psycopg.Connection) -> None:
    """F6 (ADR-0007): o agente prepara o rascunho; o comercial escreve o preço que falta e confirma; a Design recebe
    o pedido de maquete com o briefing."""
    _agente_com_os_simulados(conn)
    dono = conn.execute("SELECT u.nome FROM pedido_agente p JOIN mensagem m ON m.id = p.mensagem_id"
                        " JOIN utilizador u ON u.id = p.comercial_id WHERE m.assunto = 'T-shirts de treino'").fetchone()
    assert dono
    entrar(page, dono[0])
    page.goto("/#/triagem")                                                         # PE-612: a triagem liga ao pedido
    email = page.locator("#main .card", has_text="T-shirts de treino")
    expect(email).to_contain_text("Agente: encomenda")
    email.get_by_role("link", name="Abrir o pedido do agente").click()
    expect(page.locator("#main h1")).to_have_text("T-shirts de treino")
    page.locator("#nav a", has_text="Pedidos").click()
    page.locator("#main tr", has_text="T-shirts de treino").click()
    expect(page.locator("#main .warnbox")).to_contain_text("escreve o preço")
    expect(page.locator("#main")).to_contain_text("a Design recebe esta data")        # PE-609: o prazo lido
    page.locator("#pr1").fill("9.90")
    page.locator("#confirmar").click()
    aviso(page, "Proposta criada. Os artigos novos já estão na Design.")
    expect(page.locator("#main h1")).to_contain_text("Aguarda Design")
    expect(page.locator("#main .banner", has_text="Próximo passo")).to_contain_text("a Design entregar")   # PE-612
    expect(page.locator("#main ol.steps li[aria-current=step]")).to_have_text("Aguarda Design")
    page.locator("#nav a", has_text="Pedidos").click()                                    # PE-609: a fase
    page.locator("[data-filtro=todos]").click()
    linha = page.locator("#main tr", has_text="T-shirts de treino")
    expect(linha).to_contain_text("À espera das maquetes")
    linha.click()
    expect(page.locator("#main")).to_contain_text("1 de 1 maquete por entregar")
    sair(page)
    conn.execute("UPDATE design_tarefa SET prazo = now() - interval '1 day' WHERE briefing LIKE %s",
                 ("%emblema do clube no peito%",))
    entrar(page, "Marta Design")
    page.goto("/#/design")
    tarefa = page.locator("#main tr", has_text="emblema do clube no peito")
    expect(tarefa).to_contain_text("À espera do Design")
    expect(tarefa).to_contain_text("Atrasado")                                      # PE-612: em texto, não só cor
    tarefa.locator("[data-e]").click()
    page.locator("#fi").set_input_files({"name": "tshirt.png", "mimeType": "image/png", "buffer": PNG})
    page.locator("#dialog #ok").click()
    aviso(page, "Maquete entregue")
    tarefa = page.locator("#main tr", has_text="emblema do clube no peito")
    expect(tarefa).not_to_contain_text("Atrasado")
    expect(tarefa.locator("img[alt^='Maquete 1']")).to_have_attribute("src", re.compile(r"^data:image/png;base64,"))


def test_the_next_draft_of_the_same_article_suggests_the_practised_price(page: Page, conn: psycopg.Connection) -> None:
    """PE-614: o preço escrito para um artigo sem preço na tabela volta, marcado como sugestão, no rascunho seguinte do
    mesmo artigo."""
    _agente_com_os_simulados(conn)
    row = conn.execute("SELECT p.id, p.comercial_id, p.revisao, u.nome FROM pedido_agente p JOIN mensagem m"
                       " ON m.id = p.mensagem_id JOIN utilizador u ON u.id = p.comercial_id"
                       " WHERE m.assunto = 'T-shirts de treino'").fetchone()
    assert row
    eu = Utilizador(int(row[1]), frozenset({Papel.COMERCIAL}))
    rev = agente.editar_rascunho(conn, pedido_id=row[0], autor=eu, revisao=row[2],
                                 linhas=[agente.AlteracaoLinhaPedido(1, preco_unit=Decimal("9.90"))])
    agente.confirmar_pedido(conn, pedido_id=row[0], autor=eu, revisao=rev)
    # o mesmo email volta a chegar; só o mesmo comercial está ativo para o receber
    outros = [r[0] for r in conn.execute(
        "UPDATE utilizador SET ativo = false WHERE id <> %s AND ativo AND id IN"
        " (SELECT utilizador_id FROM utilizador_papel WHERE papel = 'comercial') RETURNING id", (eu.id,))]
    try:
        _agente_com_os_simulados(conn, ids=["artigo-novo"])
    finally:
        conn.execute("UPDATE utilizador SET ativo = true WHERE id = ANY(%s)", (outros,))

    entrar(page, row[3])
    page.locator("#nav a", has_text="Pedidos").click()
    page.locator("#main tr", has_text="T-shirts de treino").click()
    expect(page.locator("#pr1")).to_have_value("9.90")
    expect(page.locator("#main .pill", has_text="Sugestão")).to_be_visible()
    expect(page.locator("#main .warnbox")).to_have_count(0)
    page.locator("#confirmar").click()
    aviso(page, "Proposta criada. Os artigos novos já estão na Design.")


def test_the_basics_of_accessibility(page: Page) -> None:
    """PE-610: o modal é um diálogo que prende o foco, fecha com Esc e devolve o foco; os separadores são uma tablist
    que se muda com as setas; o toast é anunciado; as linhas clicáveis são ligações."""
    entrar(page, "Ana Comercial")
    expect(page.locator("#toast")).to_have_attribute("role", "status")

    link = page.locator("#main tr.link a").first                 # a linha é uma ligação a sério
    expect(link).to_have_attribute("href", re.compile(r"^#/propostas/\d+$"))

    nova = page.locator("#nova")
    nova.focus()
    page.keyboard.press("Enter")
    dialogo = page.locator("#dialog")
    expect(dialogo).to_have_attribute("role", "dialog")
    expect(dialogo).to_have_attribute("aria-modal", "true")
    expect(dialogo).to_have_accessible_name("Nova proposta")
    expect(page.locator("#cli")).to_be_focused()
    dentro = "document.getElementById('dialog').contains(document.activeElement)"
    for tecla in ["Tab"] * 4 + ["Shift+Tab"] * 4:                # 3 elementos: dá a volta sem sair
        page.keyboard.press(tecla)
        assert page.evaluate(dentro), tecla
    page.keyboard.press("Escape")
    expect(page.locator("#modal")).to_be_hidden()
    expect(nova).to_be_focused()                                 # o foco volta a quem abriu

    page.goto("/#/triagem")
    lista = page.locator("#main [role=tablist]")
    escolhido = lista.locator("[role=tab][aria-selected=true]")
    expect(escolhido).to_have_count(1)
    primeiro = escolhido.inner_text()
    escolhido.focus()
    page.keyboard.press("ArrowRight")
    escolhido = page.locator("#main [role=tablist] [role=tab][aria-selected=true]")
    expect(escolhido).not_to_have_text(primeiro)
    expect(escolhido).to_be_focused()                            # o foco segue o separador, mesmo com a página nova
    page.keyboard.press("ArrowLeft")
    expect(page.locator("#main [role=tab][aria-selected=true]")).to_have_text(primeiro)
