"""PE-401 a PE-404: o comercial revê a sugestão do interpretador (falso), decide, responde e corrige.

O que se garante: nada vem pré-aceite, nada inválido se aplica, uma aprovação é sempre uma ação própria e
revalidada, e cada decisão tem um autor humano e fica gravada para medir o modelo."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import comunicacao as cm
from lacatoni_ops import interpretacao as inter
from lacatoni_ops.catalogo import adicionar_valor
from lacatoni_ops.comercial import (
    Decisao,
    adicionar_contacto,
    adicionar_linha,
    criar_proposta,
    criar_versao,
    decidir_versao,
    enviar_versao,
    revisao_da_versao,
)
from lacatoni_ops.ingestao import FonteFalsa, adicionar_caixa, email_falso, ingerir_caixa
from lacatoni_ops.interpretacao import InterpretadorFalso, apagar_interpretacoes_antigas, interpretar_ingerida
from lacatoni_ops.kpi import painel
from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.platform.flags import set_flag
from lacatoni_ops.platform.storage import ArmazemLocal, SemAntivirus
from lacatoni_ops.web import comum
from tests.helpers import novo_cliente, novo_pedido_artigo, novo_sku_da_variante, novo_utilizador
from tests.integration.test_web_api import api, h

pytestmark = pytest.mark.db
__all__ = ["api"]
MUDAR = {"tipo": "alterar_quantidade", "linha_key": "k1", "quantidade": 12}
ACEITAR, REJEITAR = {"acao": "aceitar"}, {"acao": "rejeitar"}


class Cenario:
    def __init__(self, conn: psycopg.Connection, api: TestClient, tmp: Path) -> None:
        self.conn, self.api = conn, api
        set_flag(conn, "llm.assistido", True, autor="teste")
        self.armazem = ArmazemLocal(tmp, antivirus=SemAntivirus(), segredo=b"s" * 32)
        self.ana, self.rui = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.COMERCIAL)
        for c, n in (("AZ", "Azul"), ("BR", "Branco"), ("VM", "Vermelho")):
            adicionar_valor(conn, "cor", c, n)
        for i, t in enumerate(("TS", "TM", "TL")):
            adicionar_valor(conn, "tamanho", t, t[1], ordem=i)
        self.skus = {t: novo_sku_da_variante(conn, "AZBR", t) for t in ("TM", "TL")}
        self.vermelho = novo_sku_da_variante(conn, "VMBR", "TL")
        self.cliente = novo_cliente(conn)
        adicionar_contacto(conn, cliente_id=self.cliente, nome="Carla", email="carla@clube.pt", pode_aprovar=True)
        ref = criar_proposta(conn, cliente_id=self.cliente, comercial=self.ana)
        self.pid, self.numero = ref.id, ref.numero
        self.vid = criar_versao(conn, proposta_id=self.pid, autor=self.ana)
        adicionar_linha(conn, versao_id=self.vid, linha_key="k1", cor="AZBR", tamanho="TM", qtd=10,
                        preco_unit=Decimal(9), sku_id=self.skus["TM"])
        self.caixa = adicionar_caixa(conn, endereco="comercial@lacatoni.pt", tipo="PARTILHADA")
        self.fonte, self.n = FonteFalsa(), 0

    def enviar(self) -> None:
        enviar_versao(self.conn, versao_id=self.vid, autor=self.ana, email_envio_id="<v1@lacatoni>")

    def sugerir(self, corpo: str = "Mudem o 10 para 12, por favor.", *, intent: str = "alteracao",
                operacoes: list[dict[str, Any]] | None = None, **extra: Any) -> int:
        self.n += 1
        self.mid = f"<in{self.n}@clube>"
        self.fonte.entregar("comercial@lacatoni.pt", "INBOX", email_falso(
            mid=self.mid, in_reply_to="<v1@lacatoni>", corpo=corpo, assunto=f"Re: [{self.numero}] Proposta"))
        ingerir_caixa(self.conn, self.caixa, fonte=self.fonte, armazem=self.armazem)
        self.modelo = InterpretadorFalso(json.dumps({
            "intent": intent, "confianca": 0.9, "operacoes": [MUDAR] if operacoes is None else operacoes, **extra}))
        r = self.interpretar()
        assert r and r.estado == "pendente", r
        return r.id

    def interpretar(self) -> inter.Interpretacao | None:
        row = self.conn.execute("SELECT id, proposta_id FROM mensagem WHERE internet_message_id = %s", (self.mid,)).fetchone()
        assert row
        if row[1] is None:                                              # a versão ainda não saiu: associa-se à mão
            from lacatoni_ops.ingestao import associar
            associar(self.conn, mensagem_id=row[0], proposta_id=self.pid, autor=self.ana)
        return interpretar_ingerida(self.conn, mensagem_id=row[0], interpretador=self.modelo, armazem=self.armazem)

    def get(self, caminho: str, quem: int | None = None) -> httpx.Response:
        return self.api.get("/api/sugestoes" + caminho, headers=h(quem or self.ana.id))

    def post(self, caminho: str, quem: int | None = None, **corpo: Any) -> httpx.Response:
        return self.api.post("/api/sugestoes" + caminho, headers=h(quem or self.ana.id), json=corpo)

    def aplicar(self, sid: int, *ops: dict[str, Any], pers: tuple[dict[str, Any], ...] = (), **extra: Any) -> httpx.Response:
        rev = extra.pop("revisao", None) or revisao_da_versao(self.conn, self.base(sid))
        return self.post(f"/{sid}/aplicar", operacoes=list(ops), personalizacoes=list(pers), revisao=rev, **extra)

    def base(self, sid: int) -> int:
        row = self.conn.execute("SELECT versao_base_id FROM interpretacao WHERE id = %s", (sid,)).fetchone()
        assert row
        return int(row[0])

    def um(self, sql: str, *args: Any) -> tuple[Any, ...]:
        row = self.conn.execute(sql, args).fetchone()
        assert row
        return tuple(row)

    def linhas(self, vid: int) -> list[tuple[Any, ...]]:
        return [tuple(r) for r in self.conn.execute(
            "SELECT cor, tamanho, qtd, sku_id FROM proposta_linha WHERE versao_id = %s ORDER BY ordem, id", (vid,))]


@pytest.fixture
def c(conn: psycopg.Connection, api: TestClient, tmp_path: Path) -> Cenario:
    return Cenario(conn, api, tmp_path)


# ---------------------------------------------------------------- PE-401: rever
def test_hidden_until_the_flag_is_on(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir()
    assert c.api.get("/api/me", headers=h(c.ana.id)).json()["sugestoes"] is True
    set_flag(c.conn, "llm.assistido", False, autor="teste")
    assert c.api.get("/api/me", headers=h(c.ana.id)).json()["sugestoes"] is False
    assert c.get("").status_code == 404 and c.get(f"/{sid}").status_code == 404
    assert c.aplicar(sid, ACEITAR).status_code == 404
    assert c.um("SELECT estado FROM interpretacao WHERE id = %s", sid) == ("pendente",)


def test_only_the_owner_of_the_proposal_sees_it(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir()
    assert [x["id"] for x in c.get("").json()] == [sid] and c.get("", c.rui.id).json() == []
    assert c.get(f"/{sid}", c.rui.id).status_code == 404 and c.aplicar(sid, ACEITAR, revisao="x", quem=c.rui.id).status_code in (404, 422)
    adm = novo_utilizador(c.conn, Papel.ADMINISTRACAO)
    assert c.get("", adm.id).status_code == 403


def test_an_email_in_someone_elses_personal_mailbox_is_not_shown(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir()
    c.conn.execute("UPDATE caixa_email SET tipo = 'PESSOAL', dono_id = %s", (c.rui.id,))
    assert c.get("").json() == [] and c.get(f"/{sid}").status_code == 404


def test_review_shows_email_lines_and_operations_side_by_side(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir("Mudem o 10 para 12, por favor.\n\n> Segue a proposta", operacoes=[
        MUDAR, {"tipo": "alterar_quantidade", "linha_key": "zz", "quantidade": 12}])
    d = c.get(f"/{sid}").json()
    assert d["mensagem"]["corpo"].startswith("Mudem o 10") and d["excerto"] == "Mudem o 10 para 12, por favor."
    assert d["linhas"][0] == {"linha_key": "k1", "artigo": "26LC012COAZBRTM", "cor": "AZBR", "tamanho": "TM", "qtd": 10,
                              "personalizacoes": []}
    boa, ma = d["operacoes"]
    assert (boa["antes"]["qtd"], boa["quantidade"], boa["valida"]) == (10, 12, True)
    assert not ma["valida"] and "não existe" in ma["motivo"]
    assert "aceite" not in json.dumps(d) and d["acoes"] == ["aplicar"]
    assert c.um("SELECT aberta_em IS NOT NULL FROM interpretacao WHERE id = %s", sid) == (True,)


def test_nothing_is_pre_accepted_and_invalid_operations_cannot_be_accepted(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir(operacoes=[MUDAR, {"tipo": "alterar_quantidade", "linha_key": "k1", "quantidade": 99}])
    r = c.aplicar(sid, ACEITAR)
    assert r.status_code == 422 and "cada operação" in r.json()["erro"]
    r = c.aplicar(sid, REJEITAR, ACEITAR)
    assert r.status_code == 422 and "operação 2" in r.json()["erro"]
    r = c.aplicar(sid, REJEITAR, REJEITAR)
    assert r.status_code == 422 and "rejeita a sugestão" in r.json()["erro"]
    assert c.um("SELECT estado FROM proposta_versao WHERE id = %s", c.vid) == ("pendente",)


def test_preview_shows_the_result_and_writes_nothing(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir()
    antes = c.um("SELECT (SELECT count(*) FROM proposta_versao), (SELECT count(*) FROM evento), (SELECT count(*) FROM auditoria)")
    r = c.post(f"/{sid}/pre-visualizar", operacoes=[ACEITAR], personalizacoes=[], revisao=revisao_da_versao(c.conn, c.vid))
    assert r.status_code == 200 and r.json()["diff"]["alteradas"][0]["campos"] == {"qtd": ["10", "12"]}
    assert "k" not in r.json()["diff"]["alteradas"][0]["linha"]                   # cor e tamanho, não a chave interna
    assert c.um("SELECT (SELECT count(*) FROM proposta_versao), (SELECT count(*) FROM evento), (SELECT count(*) FROM auditoria)") == antes


# ---------------------------------------------------------------- PE-402: aplicar
def test_a_change_closes_n_and_opens_n_plus_1_from_the_suggestion(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir()
    r = c.aplicar(sid, ACEITAR)
    assert r.status_code == 200, r.text
    nova = r.json()["versao_id"]
    assert c.um("SELECT estado, decidida_por FROM proposta_versao WHERE id = %s", c.vid) == ("nao_aprovada", c.ana.id)
    assert c.um("SELECT n, estado, origem, interpretacao_id FROM proposta_versao WHERE id = %s", nova) == (2, "rascunho", "LLM", sid)
    assert c.linhas(nova) == [("AZBR", "TM", 12, c.skus["TM"])]
    assert c.um("SELECT estado FROM interpretacao WHERE id = %s", sid) == ("aceite",)
    assert c.um("SELECT acao, sem_edicao, diff_humano, versao_id, decidida_por FROM sugestao_decisao") == (
        "alteracao", True, None, nova, c.ana.id)
    assert c.aplicar(sid, ACEITAR).status_code == 409                  # um duplo clique não cria outra versão
    assert c.um("SELECT count(*) FROM proposta_versao") == (2,) and c.get("").json() == []


def test_edited_operations_are_recorded_and_need_a_real_sku(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir("Mudem o 10 para 12 e passem para L", operacoes=[
        MUDAR, {"tipo": "alterar_tamanho", "linha_key": "k1", "tamanho": "TL"}])
    r = c.aplicar(sid, {"acao": "editar", "quantidade": 14}, {"acao": "editar", "tamanho": "TS"})
    assert r.status_code == 422 and "SKU" in r.json()["erro"]
    r = c.aplicar(sid, {"acao": "editar", "quantidade": 14}, ACEITAR)
    assert r.status_code == 200, r.text
    assert c.linhas(r.json()["versao_id"]) == [("AZBR", "TL", 14, c.skus["TL"])]
    sem_edicao, diff = c.um("SELECT sem_edicao, diff_humano FROM sugestao_decisao")
    assert sem_edicao is False and len(diff["operacoes"]) == 1
    assert (diff["operacoes"][0]["acao"], diff["operacoes"][0]["sugerido"]["quantidade"], diff["operacoes"][0]["final"]["quantidade"]) == (
        "editar", 12, 14)


def test_colour_and_size_of_the_same_line_change_together(c: Cenario) -> None:
    """VMBR TM e AZBR TL não chegam: só a variante final tem de existir."""
    c.enviar()
    sid = c.sugerir("Passem para vermelho e L", operacoes=[
        {"tipo": "alterar_cor", "linha_key": "k1", "cor": "VMBR"}, {"tipo": "alterar_tamanho", "linha_key": "k1", "tamanho": "TL"}])
    assert c.aplicar(sid, ACEITAR, REJEITAR).status_code == 422          # sozinha, a cor dava VMBR TM
    r = c.aplicar(sid, ACEITAR, ACEITAR)
    assert r.status_code == 200, r.text
    assert c.linhas(r.json()["versao_id"]) == [("VMBR", "TL", 10, c.vermelho)]


def test_new_line_gets_its_sku_and_the_table_price(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir("Juntem 5 L em azul e branco", operacoes=[{"tipo": "acrescentar", "cor": "AZBR", "tamanho": "TL", "quantidade": 5}])
    r = c.aplicar(sid, ACEITAR)
    assert r.status_code == 200, r.text
    assert c.linhas(r.json()["versao_id"])[1] == ("AZBR", "TL", 5, c.skus["TL"])
    assert any("preço" in a for a in r.json()["avisos"])               # sem preço de tabela: diz-se


def test_new_line_with_two_articles_needs_the_code_from_the_person(c: Cenario) -> None:
    outro = novo_sku_da_variante(c.conn, "AZBR", "TM", artigo="LC126EO")
    alvo = novo_sku_da_variante(c.conn, "AZBR", "TL", artigo="LC126EO")
    adicionar_linha(c.conn, versao_id=c.vid, linha_key="k2", cor="AZBR", tamanho="TM", qtd=1, preco_unit=Decimal(1), sku_id=outro)
    c.enviar()
    sid = c.sugerir("Juntem 5 L em azul e branco", operacoes=[{"tipo": "acrescentar", "cor": "AZBR", "tamanho": "TL", "quantidade": 5}])
    assert c.aplicar(sid, ACEITAR).status_code == 422
    r = c.aplicar(sid, {"acao": "editar", "sku_codigo": "26LC126EOAZBRTM"})
    assert r.status_code == 200, r.text
    assert c.linhas(r.json()["versao_id"])[2] == ("AZBR", "TL", 5, alvo)


def test_new_line_of_a_new_article_keeps_the_article_request(c: Cenario) -> None:
    pedido = novo_pedido_artigo(c.conn)
    c.conn.execute("UPDATE proposta_linha SET sku_id = NULL, pedido_artigo_id = %s WHERE versao_id = %s", (pedido, c.vid))
    c.enviar()
    sid = c.sugerir("Juntem 5 S em azul e branco", operacoes=[{"tipo": "acrescentar", "cor": "AZBR", "tamanho": "TS", "quantidade": 5}])
    r = c.aplicar(sid, ACEITAR)
    assert r.status_code == 200, r.text
    assert c.um("SELECT pedido_artigo_id, sku_id FROM proposta_linha WHERE versao_id = %s AND tamanho = 'TS'",
                r.json()["versao_id"]) == (pedido, None)


def test_personalisations_replace_only_the_same_code(c: Cenario) -> None:
    lid = c.um("SELECT id FROM proposta_linha")[0]
    c.conn.execute("UPDATE proposta_linha SET qtd = 1")
    c.conn.execute("INSERT INTO personalizacao (linha_id, ordem, codigo, valor) VALUES (%s, 1, 'NOME', 'Rui'), (%s, 2, 'NUMC', '7')", (lid, lid))
    c.enviar()
    sid = c.sugerir("O Rui passa a ter o 9 e o Zé o 5", operacoes=[], personalizacoes=[
        {"linha_key": "k1", "codigo": "NUMC", "valor": "9"}, {"linha_key": "zz", "codigo": "NOME", "valor": "Zé"}])
    assert [p["valida"] for p in c.get(f"/{sid}").json()["personalizacoes"]] == [True, False]
    assert c.aplicar(sid, pers=(ACEITAR, ACEITAR)).status_code == 422
    r = c.aplicar(sid, pers=(ACEITAR, REJEITAR))
    assert r.status_code == 200, r.text
    assert c.conn.execute("SELECT p.codigo, p.valor FROM personalizacao p JOIN proposta_linha l ON l.id = p.linha_id"
                          " WHERE l.versao_id = %s ORDER BY p.codigo", (r.json()["versao_id"],)).fetchall() == [("NOME", "Rui"), ("NUMC", "9")]


def test_a_total_that_does_not_match_has_to_be_acknowledged(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir("Mudem o 10 para 12. Total 15.")
    r = c.aplicar(sid, ACEITAR)
    assert r.status_code == 422 and "15" in r.json()["erro"]
    assert c.aplicar(sid, ACEITAR, problemas_vistos=True).status_code == 200


def test_a_draft_is_changed_in_place_and_a_stale_screen_is_refused(c: Cenario) -> None:
    sid = c.sugerir()                                                   # v1 ainda em rascunho
    velha = revisao_da_versao(c.conn, c.vid)
    c.conn.execute("UPDATE proposta_linha SET qtd = 11")
    r = c.aplicar(sid, ACEITAR, revisao=velha)
    assert r.status_code == 409 and "alterada entretanto" in r.json()["erro"]
    r = c.aplicar(sid, ACEITAR)
    assert r.status_code == 200 and r.json()["versao_id"] == c.vid and c.linhas(c.vid)[0][2] == 12
    assert c.um("SELECT count(*) FROM proposta_versao") == (1,)


def test_a_replaced_base_makes_the_suggestion_obsolete(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir()
    rev = revisao_da_versao(c.conn, c.vid)
    decidir_versao(c.conn, versao_id=c.vid, decisao=Decisao.NAO_APROVAR, autor=c.ana, evidencia="não")
    criar_versao(c.conn, proposta_id=c.pid, autor=c.ana)
    assert c.get("").json() == []
    assert c.aplicar(sid, ACEITAR, revisao=rev).status_code == 409
    assert c.um("SELECT estado FROM interpretacao WHERE id = %s", sid) == ("obsoleta",)


def test_a_change_to_an_approved_version_opens_a_new_one(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir()
    decidir_versao(c.conn, versao_id=c.vid, decisao=Decisao.APROVAR, autor=c.ana, evidencia="ok")
    r = c.aplicar(sid, ACEITAR)
    assert r.status_code == 200, r.text
    assert c.um("SELECT estado FROM proposta_versao WHERE id = %s", c.vid) == ("aprovada",)      # C04
    assert c.um("SELECT origem FROM proposta_versao WHERE id = %s", r.json()["versao_id"]) == ("LLM",)


# ---------------------------------------------------------------- aprovação
def test_approval_is_its_own_action_with_the_excerpt_as_evidence(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir("Aprovado, podem avançar.", intent="aprovacao", operacoes=[])
    d = c.get(f"/{sid}").json()
    assert d["acoes"] == ["aprovar"] and d["excerto"] == "Aprovado, podem avançar."
    assert c.aplicar(sid).status_code == 422                            # aceitar alterações nunca aprova
    r = c.post(f"/{sid}/aprovar")
    assert r.status_code == 200, r.text
    estado, por, evidencia = c.um("SELECT estado, decidida_por, evidencia FROM proposta_versao WHERE id = %s", c.vid)
    assert (estado, por) == ("aprovada", c.ana.id) and "Aprovado, podem avançar." in evidencia and c.mid in evidencia
    assert c.um("SELECT acao, sem_edicao FROM sugestao_decisao") == ("aprovacao", True)
    assert c.um("SELECT count(*) FROM ordem_producao") == (1,)          # na mesma transação (ADR-0006)
    assert c.post(f"/{sid}/aprovar").status_code == 409


def test_approval_with_changes_never_approves(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir("Aprovado, podem avançar.", intent="aprovacao")     # o modelo diz aprovação e traz uma operação
    assert c.get(f"/{sid}").json()["acoes"] == ["aplicar"]
    assert c.post(f"/{sid}/aprovar").status_code == 409
    vetada = c.sugerir("Aprovo, mas mudem o 10 para 12", intent="aprovacao", operacoes=[])
    d = c.get(f"/{vetada}").json()
    assert d["intent"] == "duvida" and d["vetos"] and "aprovar" not in d["acoes"]
    assert c.post(f"/{vetada}/aprovar").status_code == 409
    assert c.um("SELECT estado FROM proposta_versao WHERE id = %s", c.vid) == ("pendente",)


def test_the_veto_is_checked_again_when_approving(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir("Aprovado, podem avançar.", intent="aprovacao", operacoes=[])
    c.conn.execute("UPDATE contacto_cliente SET pode_aprovar = false")
    assert "aprovar" not in c.get(f"/{sid}").json()["acoes"]
    r = c.post(f"/{sid}/aprovar")
    assert r.status_code == 409 and "pode aprovar" in r.json()["erro"]


# ---------------------------------------------------------------- dúvida, sem ação, rejeição, erro
def test_question_and_no_action_close_the_suggestion_without_touching_the_version(c: Cenario) -> None:
    c.enviar()
    duvida = c.sugerir("Qual é o prazo?", intent="duvida", operacoes=[])
    assert c.get(f"/{duvida}").json()["acoes"] == ["duvida"]
    assert c.post(f"/{duvida}/duvida").status_code == 200
    assert c.um("SELECT count(*) FROM evento WHERE tipo = 'duvida_registada'") == (1,)
    outro = c.sugerir("Obrigado, bom Natal!", intent="outro", operacoes=[])
    assert c.post(f"/{outro}/duvida").status_code == 409 and c.post(f"/{outro}/sem-acao").status_code == 200
    assert c.um("SELECT estado FROM proposta_versao WHERE id = %s", c.vid) == ("pendente",)
    assert [r[0] for r in c.conn.execute("SELECT acao FROM sugestao_decisao ORDER BY interpretacao_id")] == ["duvida", "sem_acao"]


def test_rejection_says_what_was_wrong(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir()
    assert c.post(f"/{sid}/rejeitar", tipo_erro="inventado").status_code == 422
    assert c.post(f"/{sid}/rejeitar", tipo_erro="outro").status_code == 422       # "outro" explica-se
    assert c.post(f"/{sid}/rejeitar", tipo_erro="quantidades", motivo="eram 13").status_code == 200
    assert c.um("SELECT acao, sem_edicao, tipo_erro, motivo FROM sugestao_decisao") == ("rejeitada", False, "quantidades", "eram 13")
    assert c.post(f"/{sid}/erro", descricao="x").status_code == 409     # só o que foi aceite tem erro escapado


def test_a_decided_message_is_never_suggested_again(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir()
    nova = c.aplicar(sid, ACEITAR).json()["versao_id"]
    r = c.interpretar()                                                 # a versão vigente já é outra
    assert r and r.id == sid and r.estado == "aceite" and len(c.modelo.pedidos) == 1 and nova
    assert c.um("SELECT count(*) FROM interpretacao") == (1,)


def test_error_found_later_is_linked_to_the_suggestion(c: Cenario) -> None:
    c.enviar()
    sid = c.sugerir()
    c.aplicar(sid, ACEITAR)
    assert c.post(f"/{sid}/erro", descricao=" ").status_code == 422
    assert c.post(f"/{sid}/erro", c.rui.id, descricao="eram 13").status_code == 404
    assert c.post(f"/{sid}/erro", descricao="eram 13, não 12").status_code == 201
    da_proposta = c.api.get(f"/api/propostas/{c.pid}/sugestoes", headers=h(c.ana.id)).json()
    assert [(x["id"], x["estado"], x["erros"]) for x in da_proposta] == [(sid, "aceite", 1)]
    assert c.api.get(f"/api/propostas/{c.pid}/sugestoes", headers=h(c.rui.id)).status_code == 404


# ---------------------------------------------------------------- PE-403: resposta
@pytest.fixture
def canal(monkeypatch: pytest.MonkeyPatch) -> cm.CanalClienteFake:
    falso = cm.CanalClienteFake()
    monkeypatch.setattr(comum, "CANAL_DEV", falso)
    return falso


def test_reply_is_only_sent_by_a_person_and_in_the_thread(c: Cenario, canal: cm.CanalClienteFake) -> None:
    c.enviar()
    sid = c.sugerir(rascunho_resposta="Bom dia Carla, ficam 12 unidades.")
    corpo = c.get(f"/{sid}").json()["rascunho"]
    assert c.post(f"/{sid}/resposta", para="carla@clube.pt", corpo=corpo).status_code == 409      # ainda por decidir
    c.aplicar(sid, ACEITAR)
    assert canal.mensagens == {}                                        # aceitar não envia nada
    r = c.post(f"/{sid}/resposta", para="carla@clube.pt", corpo=corpo)
    assert r.status_code == 200, r.text
    (msg,) = canal.mensagens.values()
    assert (msg.para, msg.in_reply_to, msg.corpo) == ("carla@clube.pt", c.mid, corpo)
    assert msg.assunto == f"Re: [{c.numero}] Proposta"
    assert c.post(f"/{sid}/resposta", para="carla@clube.pt", corpo=corpo).status_code == 409 and len(canal.mensagens) == 1
    assert c.um("SELECT estado, editada FROM sugestao_resposta") == ("enviada", False)


def test_numbers_that_are_not_in_the_proposal_need_confirmation(c: Cenario, canal: cm.CanalClienteFake) -> None:
    c.enviar()
    sid = c.sugerir()
    c.aplicar(sid, ACEITAR)
    corpo = f"Proposta {c.numero}: 12 unidades a 9,00 €, total 108,00 €. Entregamos a 15/02/2027 e oferecemos 3."
    assert c.post(f"/{sid}/resposta/verificar", corpo=corpo).json() == {"por_confirmar": ["15/02/2027", "3"]}
    r = c.post(f"/{sid}/resposta", para="carla@clube.pt", corpo=corpo, confirmados=["3"])
    assert r.status_code == 422 and "15/02/2027" in r.json()["erro"] and canal.mensagens == {}
    assert c.post(f"/{sid}/resposta", para="carla@clube.pt", corpo=corpo, confirmados=["3", "15/02/2027"]).status_code == 200
    assert c.um("SELECT editada, por_confirmar FROM sugestao_resposta") == (True, ["15/02/2027", "3"])


def test_reply_only_goes_to_a_contact_and_a_failure_can_be_repeated(c: Cenario, canal: cm.CanalClienteFake) -> None:
    c.enviar()
    sid = c.sugerir()
    c.aplicar(sid, ACEITAR)
    assert c.post(f"/{sid}/resposta", para="outra@pessoa.pt", corpo="Obrigado").status_code == 422
    canal.disponivel = False
    assert c.post(f"/{sid}/resposta", para="carla@clube.pt", corpo="Obrigado").status_code == 502
    assert c.um("SELECT estado FROM sugestao_resposta") == ("falhada",)
    canal.disponivel = True
    assert c.post(f"/{sid}/resposta", para="carla@clube.pt", corpo="Obrigado, Carla").status_code == 200
    assert c.um("SELECT estado, corpo FROM sugestao_resposta") == ("enviada", "Obrigado, Carla")


# ---------------------------------------------------------------- retenção e indicadores
def test_retention_also_erases_corrections_and_replies(c: Cenario, canal: cm.CanalClienteFake) -> None:
    c.enviar()
    sid = c.sugerir()
    c.aplicar(sid, {"acao": "editar", "quantidade": 13})
    c.post(f"/{sid}/resposta", para="carla@clube.pt", corpo="Obrigado, Carla")
    c.post(f"/{sid}/erro", descricao="a Carla queria 14")
    c.conn.execute("UPDATE interpretacao SET criada_em = now() - interval '100 days'")
    assert apagar_interpretacoes_antigas(c.conn) == 1
    tudo = c.um("SELECT (SELECT json_agg(d)::text FROM sugestao_decisao d) || (SELECT json_agg(r)::text FROM sugestao_resposta r)"
                " || (SELECT json_agg(e)::text FROM sugestao_erro e)")[0]
    assert "Carla" not in tudo and "carla@" not in tudo and "quantidade" not in tudo
    assert c.um("SELECT sem_edicao, acao FROM sugestao_decisao") == (False, "alteracao")          # os indicadores ficam


def test_indicators_of_the_assisted_mode(c: Cenario, canal: cm.CanalClienteFake) -> None:
    c.enviar()
    a = c.sugerir()
    c.get(f"/{a}")
    c.conn.execute("UPDATE interpretacao SET aberta_em = now() - interval '3 minutes'")
    nova = c.aplicar(a, ACEITAR).json()["versao_id"]
    c.post(f"/{a}/resposta", para="carla@clube.pt", corpo="Obrigado")
    c.post(f"/{a}/erro", descricao="eram 13")
    enviar_versao(c.conn, versao_id=nova, autor=c.ana, email_envio_id="<v2@lacatoni>")
    b = c.sugerir("Mudem o 12 para 20", operacoes=[{**MUDAR, "quantidade": 20}])
    c.post(f"/{b}/rejeitar", tipo_erro="linhas")
    outro = c.sugerir("Obrigado", intent="outro", operacoes=[])
    c.post(f"/{outro}/sem-acao")
    p = {x.id: x for x in painel(c.conn, datetime.now(UTC) + timedelta(minutes=1))}
    assert p["KI4"].medida.n == 2 and p["KI4"].medida.extra and p["KI4"].medida.extra["taxa"] == 0.5       # "sem ação" não conta
    assert p["KI4"].amostra_suficiente is False and p["KI4"].medida.extra["ic_inferior"] < 0.5  # type: ignore[operator]
    assert p["KI4T"].medida.n == 1 and p["KI4T"].medida.p50 and 2.9 < p["KI4T"].medida.p50 < 3.2
    assert p["KI4R"].medida.extra == {"taxa": 0.0} and p["KI5"].medida.extra == {"valor": 1.0}
