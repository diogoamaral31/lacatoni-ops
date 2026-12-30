"""PE-615: o processo do agente escolhe o intérprete. Por omissão o simulado (sem quota); o Gemini só com a chave e
fora de produção; em produção não arranca (Q13: falta o fornecedor pago)."""
from __future__ import annotations

import pytest

from lacatoni_ops.agente.__main__ import interpretador_do_ambiente
from lacatoni_ops.agente.simulador import InterpretadorSimulado
from lacatoni_ops.interpretacao import InterpretadorGemini

URL = "postgresql://ninguem@127.0.0.1:1/nada"


def test_by_default_the_simulated_interpreter_is_used() -> None:
    assert isinstance(interpretador_do_ambiente({"LACATONI_ENV": "dev"}, url=URL), InterpretadorSimulado)


def test_gemini_needs_the_key() -> None:
    with pytest.raises(SystemExit, match="LACATONI_LLM_API_KEY"):
        interpretador_do_ambiente({"LACATONI_ENV": "dev", "LACATONI_AGENTE_LLM": "gemini"}, url=URL)


def test_gemini_with_the_key_shares_the_quota_in_the_database() -> None:
    i = interpretador_do_ambiente({"LACATONI_ENV": "dev", "LACATONI_AGENTE_LLM": "gemini",
                                   "LACATONI_LLM_API_KEY": "chave-de-teste"}, url=URL)
    assert isinstance(i, InterpretadorGemini)
    assert type(vars(i)["_quota"]).__name__ == "QuotaPartilhada"


@pytest.mark.parametrize("env", [{}, {"LACATONI_ENV": "prod"}, {"LACATONI_ENV": "prod", "LACATONI_AGENTE_LLM": "gemini",
                                                               "LACATONI_LLM_API_KEY": "chave-de-teste"}])
def test_in_production_the_agent_does_not_start(env: dict[str, str]) -> None:
    with pytest.raises(SystemExit, match="produção"):
        interpretador_do_ambiente(env, url=URL)


def test_an_unknown_interpreter_is_refused() -> None:
    with pytest.raises(SystemExit, match="LACATONI_AGENTE_LLM"):
        interpretador_do_ambiente({"LACATONI_ENV": "dev", "LACATONI_AGENTE_LLM": "outro"}, url=URL)
