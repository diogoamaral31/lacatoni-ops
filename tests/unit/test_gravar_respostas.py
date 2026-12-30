"""PE-309: gravar as respostas de um modelo real, para as avaliar e comparar depois sem voltar a gastar quota."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from lacatoni_ops.interpretacao import (
    VERSAO_PROMPT,
    ErroDoFornecedor,
    FornecedorIndisponivel,
    InterpretadorFalso,
    QuotaDiariaEsgotada,
    RespostaFornecedor,
)
from lacatoni_ops.interpretacao.avaliacao import Caso, ler_casos
from lacatoni_ops.interpretacao.avaliacao import main as avaliar_main
from lacatoni_ops.interpretacao.gravar import gravar

INVENTADOS = Path(__file__).parents[1] / "data" / "avaliacao" / "inventados.jsonl"
R = RespostaFornecedor(json.dumps({"intent": "aprovacao", "confianca": 1}), 100, 10)


def casos(n: int = 2, **extra: Any) -> list[Caso]:
    return [Caso.model_validate({"id": f"c{i}", "conjunto": "holdout", "formato": "corpo", "texto": "Aprovado.",
                                 "cores": {}, "tamanhos": {}, "esperado": {"intent": "aprovacao"}, "sintetico": True, **extra})
            for i in range(n)]


def sem_esperar(_: float) -> None:
    pass


def test_records_k_answers_per_case_and_continues_where_it_stopped(tmp_path: Path) -> None:
    saida = tmp_path / "r.json"
    with pytest.raises(QuotaDiariaEsgotada):
        gravar(casos(), InterpretadorFalso(R, R, R, QuotaDiariaEsgotada("fim")), saida, k=2, dormir=sem_esperar)
    gravadas = json.loads(saida.read_text(encoding="utf-8"))
    assert {c: len(r) for c, r in gravadas["respostas"].items()} == {"c0": 2, "c1": 1}     # nada se perde
    seguinte = InterpretadorFalso(R)
    gravar(casos(), seguinte, saida, k=2, dormir=sem_esperar)
    gravadas = json.loads(saida.read_text(encoding="utf-8"))
    assert len(seguinte.pedidos) == 1 and len(gravadas["respostas"]["c1"]) == 2
    assert (gravadas["modelo"], gravadas["versao_prompt"]) == ("falso-1", VERSAO_PROMPT)
    assert gravadas["tokens"] == {"entrada": 400, "saida": 40}


def test_only_invented_emails_leave_this_computer(tmp_path: Path) -> None:
    falso = InterpretadorFalso(R)
    with pytest.raises(ValueError, match="inventad"):
        gravar([*casos(), *casos(1, id="real", sintetico=False)], falso, tmp_path / "r.json", k=1, dormir=sem_esperar)
    assert not falso.pedidos


def test_waits_what_the_provider_asks_and_repeats(tmp_path: Path) -> None:
    esperas: list[float] = []
    falso = InterpretadorFalso(FornecedorIndisponivel("429", esperar_s=34), R)
    gravar(casos(1), falso, tmp_path / "r.json", k=1, dormir=esperas.append)
    assert len(falso.pedidos) == 2 and 34 <= esperas[0] < 40


def test_never_mixes_models_or_prompts_in_one_file(tmp_path: Path) -> None:
    saida = tmp_path / "r.json"
    gravar(casos(1), InterpretadorFalso(R), saida, k=1, dormir=sem_esperar)
    with pytest.raises(ValueError, match="outro modelo"):
        gravar(casos(1), InterpretadorFalso(R, modelo="falso-2"), saida, k=1, dormir=sem_esperar)


def test_a_definitive_error_stops_at_once(tmp_path: Path) -> None:
    falso = InterpretadorFalso(ErroDoFornecedor("401"))
    with pytest.raises(ErroDoFornecedor):
        gravar(casos(5), falso, tmp_path / "r.json", k=3, dormir=sem_esperar)
    assert len(falso.pedidos) == 1


def test_a_small_sample_is_evaluated_alone_when_asked(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    saida, conjunto = tmp_path / "r.json", tmp_path / "c.jsonl"
    conjunto.write_text("\n".join(c.model_dump_json() for c in casos(3)), encoding="utf-8")
    gravar(casos(1), InterpretadorFalso(R), saida, k=1, dormir=sem_esperar)
    args = [str(conjunto), "--respostas", str(saida), "--saida", str(tmp_path / "a.json"), "--k", "1"]
    assert avaliar_main(args) == 2
    assert avaliar_main([*args, "--so-respondidos"]) == 0
    assert "1 casos" in capsys.readouterr().out


def test_the_invented_set_is_valid_and_all_synthetic() -> None:
    lidos = ler_casos(INVENTADOS)
    assert len(lidos) >= 20 and all(c.sintetico for c in lidos)
    assert {c.esperado.intent.value for c in lidos[:6]} >= {"aprovacao", "alteracao", "duvida"}   # a amostra pequena
