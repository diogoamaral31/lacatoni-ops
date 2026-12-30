"""PE-615: os emails simulados cumprem o contrato de extração e o intérprete simulado reconhece cada um."""
from __future__ import annotations

import json

import pytest

from lacatoni_ops.agente.simulador import InterpretadorSimulado, casos
from lacatoni_ops.interpretacao import ler_extracao, montar_pedido_novo

DECISOES = {"existente", "novo", "por_decidir"}


def test_there_are_cases_for_every_part_of_the_flow() -> None:
    ids = [c["id"] for c in casos()]
    assert len(ids) == len(set(ids)) >= 8
    classes = {c["esperado"]["classe"] for c in casos()}
    assert classes == {"pedido", "nao_pedido", "incerto"}
    decisoes = {d for c in casos() for d in c["decisoes"]}
    assert decisoes == DECISOES                         # existente, novo e por decidir


@pytest.mark.parametrize("caso", casos(), ids=lambda c: c["id"])
def test_each_expected_extraction_follows_the_contract(caso: dict) -> None:
    extracao, descartados = ler_extracao(caso["esperado"])
    assert descartados == []
    assert len(extracao.linhas) == len(caso["decisoes"])
    assert caso["assunto"] and caso["corpo"] and "@" in caso["de"]


@pytest.mark.parametrize("caso", casos(), ids=lambda c: c["id"])
def test_the_simulated_interpreter_recognises_each_email(caso: dict) -> None:
    pedido, _ = montar_pedido_novo(f"Assunto: {caso['assunto']}\n\n{caso['corpo']}", ["Rui Mendes", "Sónia Vale"])
    assert json.loads(InterpretadorSimulado().interpretar(pedido)) == caso["esperado"]


def test_an_unknown_email_is_uncertain() -> None:
    pedido, _ = montar_pedido_novo("Assunto: Outra coisa\n\nOlá", [])
    assert json.loads(InterpretadorSimulado().interpretar(pedido))["classe"] == "incerto"
