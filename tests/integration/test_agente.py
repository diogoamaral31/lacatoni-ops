"""PE-606, PE-607 e PE-615: o agente de pedidos. Semeia um pedido por email, distribui-o pelo comercial com menos trabalho
pendente e extrai as linhas pelo LLM, sem decidir nada (ADR-0007)."""
from __future__ import annotations

import importlib.util
import json
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import psycopg
import pytest

from lacatoni_ops import agente
from lacatoni_ops.agente.simulador import InterpretadorSimulado, casos, injetar_simulados
from lacatoni_ops.catalogo import Nomes, adicionar_valor
from lacatoni_ops.comercial import (
    adicionar_contacto,
    adicionar_dominio,
    adicionar_linha,
    criar_proposta,
    criar_versao,
)
from lacatoni_ops.ingestao import FonteFalsa, adicionar_caixa, email_falso, ingerir_todas
from lacatoni_ops.interpretacao import InterpretadorFalso, QuotaDiariaEsgotada
from lacatoni_ops.platform.authz import Papel, Utilizador
from lacatoni_ops.platform.consumidor import processar_um
from lacatoni_ops.platform.flags import set_flag
from lacatoni_ops.platform.storage import ArmazemLocal, SemAntivirus, armazem_do_ambiente
from tests.conftest import TEST_URL
from tests.helpers import novo_cliente, novo_sku, novo_sku_da_variante, novo_utilizador

pytestmark = pytest.mark.db

SIMULADOS = "simulados@lacatoni.local"
REAL = "comercial@lacatoni.pt"
PEDIDO = json.dumps({"classe": "pedido", "confianca": 0.9, "prazo_texto": "até ao fim de fevereiro",
                     "notas_design": "emblema do clube no peito", "linhas": [{
                         "descricao": "camisolas de jogo", "molde": "gola em V", "malha": "dry-fit",
                         "cores": ["verde", "branco"],
                         "tamanhos": [{"tamanho": "M", "quantidade": 10}, {"tamanho": "L", "quantidade": 5}]}]})
NAO_PEDIDO = json.dumps({"classe": "nao_pedido", "confianca": 0.95})


class Cenario:
    def __init__(self, conn: psycopg.Connection, tmp: Path) -> None:
        self.conn = conn
        self.armazem = ArmazemLocal(tmp, antivirus=SemAntivirus(), segredo=b"s" * 32)
        self.ana = novo_utilizador(conn, Papel.COMERCIAL)
        self.rui = novo_utilizador(conn, Papel.COMERCIAL)
        self.cliente = novo_cliente(conn)
        adicionar_contacto(conn, cliente_id=self.cliente, nome="Carla", email="carla@clube.pt", pode_aprovar=True)
        self.simulados = adicionar_caixa(conn, endereco=SIMULADOS, tipo="PARTILHADA", sintetica=True)
        self.real = adicionar_caixa(conn, endereco=REAL, tipo="PARTILHADA")
        self.fonte = FonteFalsa()
        for f in ("llm.assistido", "agente.pedidos"):
            set_flag(conn, f, True, autor="teste")

    def chega(self, caixa: str = SIMULADOS, **kw: object) -> None:
        self.fonte.entregar(caixa, "INBOX", email_falso(**kw))  # type: ignore[arg-type]

    def ingerir(self) -> None:
        ingerir_todas(self.conn, fonte=self.fonte, armazem=self.armazem)

    def pedidos(self) -> list[tuple[object, ...]]:
        return self.conn.execute(
            "SELECT m.internet_message_id, p.estado, p.comercial_id FROM pedido_agente p"
            " JOIN mensagem m ON m.id = p.mensagem_id ORDER BY p.id").fetchall()

    def proposta_por_enviar(self, dono: Utilizador) -> None:
        ref = criar_proposta(self.conn, cliente_id=self.cliente, comercial=dono)
        vid = criar_versao(self.conn, proposta_id=ref.id, autor=dono)
        adicionar_linha(self.conn, versao_id=vid, linha_key="k1", cor="AZBR", tamanho="MM", qtd=1,
                        preco_unit=Decimal(1), sku_id=novo_sku(self.conn))

    def extrair(self, *respostas: str | Exception) -> bool:
        return processar_um(self.conn, agente.FILA_EXTRAIR, agente.passo_extrair(InterpretadorFalso(*respostas)))


@pytest.fixture
def c(conn: psycopg.Connection, tmp_path: Path) -> Cenario:
    return Cenario(conn, tmp_path)


# ---------------------------------------------------------------- semear (PE-606)
def test_each_message_gets_one_request_and_one_job(c: Cenario) -> None:
    c.chega(mid="<1@clube>")
    c.chega(mid="<2@clube>")
    c.ingerir()
    assert agente.semear(c.conn, so_sinteticas=True) == 2
    assert agente.semear(c.conn, so_sinteticas=True) == 0                   # duas vezes não duplica
    assert [p[:2] for p in c.pedidos()] == [("<1@clube>", "por_classificar"), ("<2@clube>", "por_classificar")]
    assert c.conn.execute("SELECT count(*), count(DISTINCT chave) FROM job WHERE fila = %s",
                          (agente.FILA_EXTRAIR,)).fetchone() == (2, 2)


def test_unauthenticated_messages_do_not_enter(c: Cenario) -> None:
    c.chega(mid="<sem-auth@clube>", auth=None)
    c.ingerir()
    assert agente.semear(c.conn, so_sinteticas=True) == 0


def test_real_mailboxes_do_not_enter_with_a_free_provider(c: Cenario) -> None:
    c.chega(REAL, mid="<real@clube>")
    c.ingerir()
    assert agente.semear(c.conn, so_sinteticas=True) == 0
    assert agente.semear(c.conn, so_sinteticas=False) == 1


def test_with_the_flag_off_nothing_is_seeded(c: Cenario) -> None:
    set_flag(c.conn, "agente.pedidos", False, autor="teste")
    c.chega(mid="<1@clube>")
    c.ingerir()
    assert agente.semear(c.conn, so_sinteticas=True) == 0


def test_messages_received_before_the_agent_was_turned_on_do_not_enter(c: Cenario) -> None:
    c.chega(mid="<antigo@clube>")
    c.ingerir()
    c.conn.execute("UPDATE feature_flag SET atualizado_em = now() + interval '1 minute' WHERE nome = 'agente.pedidos'")
    assert agente.semear(c.conn, so_sinteticas=True) == 0


# ---------------------------------------------------------------- distribuição (PE-615)
def test_a_shared_mailbox_request_goes_to_the_commercial_with_less_pending_work(c: Cenario) -> None:
    c.proposta_por_enviar(c.ana)
    c.proposta_por_enviar(c.ana)
    for n in range(3):
        c.chega(mid=f"<{n}@clube>")
    c.ingerir()
    agente.semear(c.conn, so_sinteticas=True)
    # Rui tinha 0 e a Ana 2: Rui, Rui (1 < 2) e, empatados a 2, a Ana (nunca tinha recebido nenhum)
    assert [p[2] for p in c.pedidos()] == [c.rui.id, c.rui.id, c.ana.id]


def test_a_personal_mailbox_request_stays_with_its_owner(c: Cenario) -> None:
    adicionar_caixa(c.conn, endereco="ana@lacatoni.local", tipo="PESSOAL", dono_id=c.ana.id, sintetica=True)
    c.proposta_por_enviar(c.ana)
    c.chega("ana@lacatoni.local", mid="<pessoal@clube>")
    c.ingerir()
    agente.semear(c.conn, so_sinteticas=True)
    assert c.pedidos()[0][2] == c.ana.id


# ---------------------------------------------------------------- extrair (PE-606)
def _semeado(c: Cenario, mid: str = "<1@clube>") -> None:
    c.chega(mid=mid, assunto="Equipamentos", corpo="Queremos 15 camisolas verdes com gola em V.")
    c.ingerir()
    agente.semear(c.conn, so_sinteticas=True)


def test_extracting_saves_the_lines_and_queues_the_resolution(c: Cenario) -> None:
    _semeado(c)
    assert c.extrair(PEDIDO) is True
    assert c.conn.execute("SELECT estado, classe, prazo_texto, notas_design FROM pedido_agente").fetchone() == (
        "por_resolver", "pedido", "até ao fim de fevereiro", "emblema do clube no peito")
    assert c.conn.execute("SELECT ordem, descricao, molde_texto, malha_texto, cores_texto, quantidades"
                          " FROM pedido_agente_linha").fetchall() == [
        (1, "camisolas de jogo", "gola em V", "dry-fit", ["verde", "branco"],
         [{"tamanho": "M", "quantidade": 10}, {"tamanho": "L", "quantidade": 5}])]
    assert c.conn.execute("SELECT count(*) FROM job WHERE fila = %s AND estado = 'pendente'",
                          (agente.FILA_RESOLVER,)).fetchone() == (1,)


def test_not_an_order_is_marked_and_stays_in_triage(c: Cenario) -> None:
    _semeado(c)
    c.extrair(NAO_PEDIDO)
    assert c.conn.execute("SELECT p.estado, m.estado FROM pedido_agente p JOIN mensagem m ON m.id = p.mensagem_id"
                          ).fetchone() == ("nao_pedido", "por_triar")


def test_an_exhausted_quota_keeps_it_waiting_without_spending_attempts(c: Cenario) -> None:
    _semeado(c)
    c.extrair(QuotaDiariaEsgotada("acabou"))
    assert c.conn.execute("SELECT estado FROM pedido_agente").fetchone() == ("por_classificar",)
    assert c.conn.execute("SELECT estado, tentativas FROM job WHERE fila = %s",
                          (agente.FILA_EXTRAIR,)).fetchone() == ("pendente", 0)


def test_an_unreadable_answer_becomes_a_draft_for_the_commercial(c: Cenario) -> None:
    _semeado(c)
    c.extrair("isto não é JSON")
    assert c.conn.execute("SELECT estado, classe, motivo FROM pedido_agente").fetchone() == (
        "rascunho_pronto", "incerto", "saída inválida do interpretador")


def test_running_the_same_step_twice_does_not_duplicate_lines(c: Cenario) -> None:
    _semeado(c)
    job = c.conn.execute("SELECT id, payload FROM job WHERE fila = %s", (agente.FILA_EXTRAIR,)).fetchone()
    assert job is not None
    passo = agente.passo_extrair(InterpretadorFalso(PEDIDO))
    from lacatoni_ops.platform.queue import claim
    reservado = claim(c.conn, agente.FILA_EXTRAIR)
    assert reservado is not None
    primeiro, segundo = passo(c.conn, reservado), passo(c.conn, reservado)   # dois workers com o mesmo job
    assert primeiro is not None and segundo is not None
    with c.conn.transaction():
        primeiro(c.conn)
    with c.conn.transaction():
        segundo(c.conn)
    assert c.conn.execute("SELECT count(*) FROM pedido_agente_linha").fetchone() == (1,)
    assert c.conn.execute("SELECT count(*) FROM job WHERE fila = %s", (agente.FILA_RESOLVER,)).fetchone() == (1,)


def test_retention_clears_the_draft_text_of_deleted_messages(c: Cenario) -> None:
    _semeado(c)
    c.extrair(PEDIDO)
    c.conn.execute("UPDATE mensagem SET apagada_em = now(), corpo = ''")
    assert agente.apagar_rascunhos_antigos(c.conn) == 1
    assert c.conn.execute("SELECT descricao, molde_texto, cores_texto, notas_design FROM pedido_agente_linha"
                          " JOIN pedido_agente p ON p.id = pedido_id").fetchone() == ("", "", [], "")


# ---------------------------------------------------------------- resolver (PE-607): determinístico, nunca o LLM
def _catalogo(c: Cenario) -> None:
    for cat, cod, nome, ordem in (("molde", "012", "Gola em V", None), ("malha", "CO", "Dry-fit", None),
                                  ("cor", "VD", "Verde", None), ("cor", "BR", "Branco", None),
                                  ("cor", "PR", "Preto", None), ("tamanho", "MM", "M", 1), ("tamanho", "LL", "L", 2)):
        adicionar_valor(c.conn, cat, cod, nome, ordem=ordem)


def _resolver(c: Cenario, resposta: str = PEDIDO, corpo: str = "Queremos camisolas.") -> tuple[object, ...]:
    _catalogo(c)
    c.chega(mid="<r@clube>", assunto="Equipamentos", corpo=corpo)
    c.ingerir()
    agente.semear(c.conn, so_sinteticas=True)
    c.extrair(resposta)
    assert processar_um(c.conn, agente.FILA_RESOLVER, agente.passo_resolver) is True
    row = c.conn.execute("SELECT estado, cliente_id, cliente_via FROM pedido_agente").fetchone()
    assert row is not None
    return row


def _linha(c: Cenario, *colunas: str) -> tuple[object, ...]:
    row = c.conn.execute(f"SELECT {', '.join(colunas)} FROM pedido_agente_linha ORDER BY ordem LIMIT 1").fetchone()  # noqa: S608
    assert row is not None
    return row


def test_names_match_ignoring_accents_case_hyphens_gender_and_simple_plural(c: Cenario) -> None:
    _catalogo(c)
    nomes = Nomes(c.conn)
    assert [nomes.codigo("cor", t) for t in ("VERDES", "brancos", "pretas", "Pr")] == ["VD", "BR", "PR", "PR"]
    assert nomes.codigo("molde", "gola em v") == "012" and nomes.codigo("malha", "dry fit") == "CO"
    assert nomes.codigo("tamanho", "m") == "MM"


def test_an_unknown_or_ambiguous_name_is_never_guessed(c: Cenario) -> None:
    _catalogo(c)
    adicionar_valor(c.conn, "cor", "VE", "Verdes")         # "verde" passa a querer dizer duas cores
    nomes = Nomes(c.conn)
    assert nomes.codigo("cor", "verde") is None and nomes.codigo("cor", "verde-alface") is None
    assert nomes.codigo("molde", "") is None


def test_the_client_comes_from_an_exact_contact(c: Cenario) -> None:
    assert _resolver(c) == ("rascunho_pronto", c.cliente, "contacto")


def test_an_inactive_contact_or_client_does_not_choose_the_client(c: Cenario) -> None:
    c.conn.execute("UPDATE contacto_cliente SET ativo = false WHERE email = 'carla@clube.pt'")   # a Carla saiu do clube
    assert _resolver(c) == ("rascunho_pronto", None, None)


def test_a_domain_of_a_single_client_is_only_a_suggestion(c: Cenario) -> None:
    c.conn.execute("UPDATE contacto_cliente SET ativo = false WHERE email = 'carla@clube.pt'")
    adicionar_dominio(c.conn, cliente_id=c.cliente, dominio="clube.pt")
    assert _resolver(c) == ("rascunho_pronto", c.cliente, "dominio")      # o comercial vê de onde veio e confirma


def test_an_article_with_no_candidates_is_new_with_a_briefing(c: Cenario) -> None:
    _resolver(c)
    decisao, molde, malha, cor, briefing, quantidades = _linha(c, "decisao", "molde", "malha", "cor", "briefing",
                                                                "quantidades")
    assert (decisao, molde, malha, cor) == ("novo", "012", "CO", "VDBR")
    for parte in ("camisolas de jogo", "Gola em V", "M 10", "L 5", "emblema do clube no peito", "até ao fim de fevereiro"):
        assert parte in str(briefing)
    assert quantidades == [{"tamanho": "M", "quantidade": 10, "codigo": "MM"},
                           {"tamanho": "L", "quantidade": 5, "codigo": "LL"}]


def test_an_existing_variant_is_marked_existing(c: Cenario) -> None:
    novo_sku_da_variante(c.conn, "VDBR", "MM")
    _resolver(c)
    assert _linha(c, "decisao", "sku_codigo") == ("existente", "26LC012COVDBR")


def test_candidates_that_are_not_the_same_variant_are_left_to_decide(c: Cenario) -> None:
    novo_sku_da_variante(c.conn, "VDPR", "MM")                 # o mesmo molde e malha, outra segunda cor
    _resolver(c)
    decisao, candidatos = _linha(c, "decisao", "candidatos")
    assert decisao == "por_decidir" and candidatos == ["26LC012COVDPR"]


def test_a_cited_sku_is_recognised(c: Cenario) -> None:
    novo_sku_da_variante(c.conn, "PRBR", "LL")
    _resolver(c, corpo="Repetir o 26LC012COPRBRLL, 15 unidades.")
    assert _linha(c, "decisao", "sku_codigo", "cor") == ("existente", "26LC012COPRBR", "PRBR")


def test_unresolved_names_stay_to_decide(c: Cenario) -> None:
    resposta = json.loads(PEDIDO)
    resposta["linhas"][0]["molde"] = "gola redonda"
    _resolver(c, json.dumps(resposta))
    assert _linha(c, "decisao", "molde") == ("por_decidir", None)


def test_a_single_colour_repeats_in_the_code(c: Cenario) -> None:
    resposta = json.loads(PEDIDO)
    resposta["linhas"][0]["cores"] = ["verde"]
    _resolver(c, json.dumps(resposta))
    assert _linha(c, "cor") == ("VDVD",)


def test_the_table_price_is_filled_and_the_llm_is_not_called(c: Cenario) -> None:
    admin = novo_utilizador(c.conn, Papel.ADMINISTRACAO)
    tid = c.conn.execute("INSERT INTO tabela_preco (nome, hash_ficheiro, importada_por) VALUES ('t', 'h', %s)"
                         " RETURNING id", (admin.id,)).fetchone()[0]  # type: ignore[index]
    c.conn.execute("INSERT INTO preco (tabela_id, familia, escalao_qtd, valor, vigencia)"
                   " VALUES (%s, '012', 1, 18.5, daterange('2020-01-01', NULL))", (tid,))
    _resolver(c)
    assert _linha(c, "preco_unit", "preco_origem") == (Decimal("18.50"), "tabela")
    assert c.conn.execute("SELECT count(*) FROM llm_uso").fetchone() == (1,)      # só a extração


# ---------------------------------------------------------------- emails simulados (PE-615)
def _seed() -> ModuleType:
    spec = importlib.util.spec_from_file_location("seed_demo", Path(__file__).parents[2] / "scripts" / "seed_demo.py")
    assert spec and spec.loader
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _simulados_na_caixa(conn: psycopg.Connection) -> list[tuple[object, ...]]:
    return conn.execute(
        "SELECT m.assunto, ce.sintetica FROM mensagem m JOIN mensagem_caixa mc ON mc.mensagem_id = m.id"
        " JOIN caixa_pasta cp ON cp.id = mc.pasta_id JOIN caixa_email ce ON ce.id = cp.caixa_id"
        " WHERE ce.endereco = %s ORDER BY m.id", (SIMULADOS,)).fetchall()


def test_simulated_emails_enter_a_synthetic_mailbox_through_the_real_ingestion(c: Cenario) -> None:
    assert injetar_simulados(c.conn, c.armazem, ids=["artigo-novo"]) == 1
    assert injetar_simulados(c.conn, c.armazem, ids=["artigo-novo"]) == 1     # outra vez: chegam de novo
    assert _simulados_na_caixa(c.conn) == [("T-shirts de treino", True)] * 2
    assert agente.semear(c.conn, so_sinteticas=True) == 2


def test_the_simulated_mailbox_is_created_synthetic_when_missing(conn: psycopg.Connection, tmp_path: Path) -> None:
    armazem = ArmazemLocal(tmp_path, antivirus=SemAntivirus(), segredo=b"s" * 32)
    assert injetar_simulados(conn, armazem) == len(casos())
    assert {r[1] for r in _simulados_na_caixa(conn)} == {True}


def test_simulated_emails_never_go_to_a_real_mailbox(c: Cenario) -> None:
    with pytest.raises(ValueError, match="caixa real"):
        injetar_simulados(c.conn, c.armazem, caixa=REAL)


def test_simulated_emails_are_refused_in_production(c: Cenario, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LACATONI_ENV")                 # sem valor conta como produção
    with pytest.raises(PermissionError):
        injetar_simulados(c.conn, c.armazem)
    assert _simulados_na_caixa(c.conn) == []


def test_simulated_emails_run_the_whole_flow_to_the_expected_drafts(conn: psycopg.Connection, tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """Os dados de demonstração e os 8 emails: cada rascunho chega ao estado e às decisões previstas, sem LLM."""
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    _seed().main()
    set_flag(conn, "agente.pedidos", True, autor="teste")       # antes de injetar: só entra o que chega depois
    assert injetar_simulados(conn, armazem_do_ambiente()) == len(casos())
    assert agente.semear(conn, so_sinteticas=True) == len(casos())
    passo = agente.passo_extrair(InterpretadorSimulado())
    while processar_um(conn, agente.FILA_EXTRAIR, passo) or processar_um(conn, agente.FILA_RESOLVER,
                                                                          agente.passo_resolver):
        pass
    obtido = {r[0]: (r[1], list(r[2])) for r in conn.execute(
        "SELECT m.assunto, p.estado, coalesce(array_agg(l.decisao ORDER BY l.ordem) FILTER (WHERE l.ordem IS NOT NULL),"
        " '{}') FROM pedido_agente p JOIN mensagem m ON m.id = p.mensagem_id"
        " LEFT JOIN pedido_agente_linha l ON l.pedido_id = p.id GROUP BY m.assunto, p.estado")}
    assert obtido == {c["assunto"]: ("nao_pedido" if c["esperado"]["classe"] == "nao_pedido" else "rascunho_pronto",
                                     c["decisoes"]) for c in casos()}
    assert conn.execute(
        "SELECT cl.nome, p.cliente_via, l.sku_codigo, l.preco_unit, l.preco_origem FROM pedido_agente p"
        " JOIN mensagem m ON m.id = p.mensagem_id JOIN cliente cl ON cl.id = p.cliente_id"
        " JOIN pedido_agente_linha l ON l.pedido_id = p.id WHERE m.assunto = 'Repetição dos polos'").fetchone() == (
        "Leões do Clube, S.A.", "contacto", "26LC012COAZBR", Decimal("12.50"), "tabela")
    assert conn.execute("SELECT p.cliente_id FROM pedido_agente p JOIN mensagem m ON m.id = p.mensagem_id"
                        " WHERE m.assunto = 'Pedido de orçamento'").fetchone() == (None,)


def test_the_injection_command_asks_to_turn_the_agent_on_first(conn: psycopg.Connection, tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch,
                                                               capsys: pytest.CaptureFixture[str]) -> None:
    from lacatoni_ops.agente.simular import main
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    with pytest.raises(SystemExit, match="--ligar agente.pedidos"):
        main([])
    for f in ("llm.assistido", "agente.pedidos"):
        set_flag(conn, f, True, autor="teste")
    main(["--ids", "artigo-novo", "mistura"])
    assert "2 emails simulados" in capsys.readouterr().out
    assert len(_simulados_na_caixa(conn)) == 2
