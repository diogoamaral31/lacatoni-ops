"""Experimentar o LLM no ecrã: só em desenvolvimento, só com emails inventados e só na própria proposta."""
from __future__ import annotations

import json
from collections.abc import Callable

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import interpretacao as inter
from lacatoni_ops.interpretacao import InterpretadorFalso, RespostaFornecedor
from lacatoni_ops.platform.flags import set_flag
from lacatoni_ops.web import experiencia
from tests.integration.test_sugestoes import MUDAR, Cenario
from tests.integration.test_web_api import api, h

pytestmark = pytest.mark.db
__all__ = ["api"]
CERTA = RespostaFornecedor(json.dumps({"intent": "alteracao", "confianca": 0.9, "operacoes": [MUDAR]}), 500, 60)
Usar = Callable[..., InterpretadorFalso]


@pytest.fixture
def usar(monkeypatch: pytest.MonkeyPatch) -> Usar:
    monkeypatch.setenv("LACATONI_ENV", "test")
    monkeypatch.setenv("LACATONI_LLM_API_KEY", "chave-inventada")

    def _usar(*respostas: RespostaFornecedor | Exception) -> InterpretadorFalso:
        falso = InterpretadorFalso(*respostas)
        monkeypatch.setattr(experiencia, "interpretador", lambda: falso)
        return falso
    return _usar


@pytest.fixture
def c(conn: psycopg.Connection, api: TestClient, tmp_path: object) -> Cenario:
    cenario = Cenario(conn, api, tmp_path)  # type: ignore[arg-type]
    cenario.enviar()
    return cenario


def pedir(c: Cenario, quem: int | None = None, **muda: object) -> object:
    corpo = {"proposta_id": c.pid, "texto": "Mudem o 10 para 12, por favor.", "inventado": True, **muda}
    return c.api.post("/api/experiencia", json=corpo, headers=h(quem or c.ana.id))


def test_an_invented_email_becomes_a_suggestion_to_review(c: Cenario, usar: Usar) -> None:
    falso = usar(CERTA)
    assert c.api.get("/api/me", headers=h(c.ana.id)).json()["experimentar_llm"] is True
    for _ in range(2):                                   # o mesmo texto duas vezes são dois emails
        r = pedir(c).json()  # type: ignore[attr-defined]
        aberta = c.api.get(f"/api/sugestoes/{r['sugestao_id']}", headers=h(c.ana.id)).json()
        assert aberta["intent"] == "alteracao" and aberta["operacoes"][0]["valida"] and r["motivo"] == ""
    assert len(falso.pedidos) == 2 and "carla@clube.pt" not in falso.pedidos[0].dados
    assert c.conn.execute("SELECT sum(custo_eur), count(*) FROM llm_uso").fetchone() == (0, 2)


@pytest.mark.parametrize(("falha", "texto"), [
    (inter.QuotaDiariaEsgotada("x"), "quota gratuita de hoje acabou"), (inter.ErroDoFornecedor("401"), "confirmar a chave")])
def test_says_in_plain_words_why_there_is_no_suggestion(c: Cenario, usar: Usar, falha: Exception, texto: str) -> None:
    usar(falha)
    r = pedir(c).json()  # type: ignore[attr-defined]
    assert r["sugestao_id"] is None and texto in r["motivo"]


def test_only_invented_emails_and_only_the_owner(c: Cenario, usar: Usar) -> None:
    falso = usar(CERTA)
    assert pedir(c, inventado=False).status_code == 422  # type: ignore[attr-defined]
    assert pedir(c, c.rui.id).status_code == 404  # type: ignore[attr-defined]
    assert not falso.pedidos


@pytest.mark.parametrize("caso", ["producao", "sem_chave", "desligada"])
def test_does_not_exist_in_production_without_a_key_or_with_the_flag_off(
        c: Cenario, usar: Usar, monkeypatch: pytest.MonkeyPatch, caso: str) -> None:
    falso = usar(CERTA)
    if caso == "producao":
        monkeypatch.setenv("LACATONI_ENV", "prod")
    elif caso == "sem_chave":
        monkeypatch.delenv("LACATONI_LLM_API_KEY")
    else:
        set_flag(c.conn, "llm.assistido", False, autor="teste")
    assert pedir(c).status_code == 404  # type: ignore[attr-defined]
    assert c.api.get("/api/me", headers=h(c.ana.id)).json()["experimentar_llm"] is False
    assert not falso.pedidos
