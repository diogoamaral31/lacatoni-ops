"""PE-309: avaliação do interpretador contra um conjunto rotulado (KI1 a KI3), em modo de repetição."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from lacatoni_ops.interpretacao import VERSAO_PROMPT, InterpretadorFalso
from lacatoni_ops.interpretacao.avaliacao import Caso, avaliar, ler_casos, main
from lacatoni_ops.platform.estatistica import mcnemar

BASE = [{"linha_key": "k1", "cor": "AZBR", "tamanho": "TM", "qtd": 5}]
MUDA = [{"linha_key": "k1", "cor": "AZBR", "tamanho": "TM", "qtd": 12}]
EXEMPLO = Path(__file__).parents[1] / "data" / "avaliacao"


def caso(cid: str = "c1", *, conjunto: str = "holdout", formato: str = "corpo", intent: str = "alteracao",
         texto: str = "Afinal são 12 unidades.", linhas: list[dict[str, Any]] | None = None,
         **extra: Any) -> Caso:
    esperado = MUDA if linhas is None and intent == "alteracao" else (linhas or [])
    return Caso.model_validate({
        "id": cid, "conjunto": conjunto, "formato": formato, "texto": texto, "linhas_base": BASE,
        "cores": {"AZ": "azul", "BR": "branco"}, "tamanhos": {"TM": "M", "TL": "L"},
        "esperado": {"intent": intent, "linhas": esperado}, "sintetico": True, **extra})


def resposta(intent: str = "alteracao", *ops: dict[str, Any], **extra: Any) -> str:
    return json.dumps({"intent": intent, "confianca": 0.9, "operacoes": list(ops), **extra})


def qtd(n: int) -> dict[str, Any]:
    return {"tipo": "alterar_quantidade", "linha_key": "k1", "quantidade": n}


CERTA = resposta("alteracao", qtd(12))


def correr(casos: list[Caso], respostas: dict[str, list[str]], **kw: Any) -> dict[str, Any]:
    kw.setdefault("k", 1)
    return avaliar(casos, lambda c: InterpretadorFalso(*respostas[c.id], modelo="falso-1"), **kw)


def metrica(r: dict[str, Any], kpi: str, conjunto: str = "holdout", formato: str = "corpo") -> dict[str, Any]:
    achadas = [m for m in r["metricas"] if (m["kpi"], m["conjunto"], m["formato"]) == (kpi, conjunto, formato)]
    assert len(achadas) == 1, achadas
    return achadas[0]


def test_reports_ki1_to_ki3_per_set_and_format_with_intervals() -> None:
    r = correr([caso("a"), caso("b", formato="pdf")], {"a": [CERTA], "b": [CERTA]})
    ki1 = metrica(r, "KI1")
    assert (ki1["numerador"], ki1["n"], ki1["valor"]) == (1, 1, 1.0)
    assert ki1["limite_inferior"] < 1 and ki1["ic95"][0] <= ki1["limite_inferior"]
    assert (metrica(r, "KI2", formato="pdf")["numerador"], metrica(r, "KI2", formato="pdf")["n"]) == (1, 1)
    assert metrica(r, "KI3")["n"] == 0
    assert r["confusao"]["alteracao"] == {"alteracao": 2}
    assert (r["modelo"], r["versao_prompt"], r["k"], r["promove"]) == ("falso-1", VERSAO_PROMPT, 1, True)


def test_a_case_only_passes_when_every_run_is_right() -> None:
    r = correr([caso()], {"c1": [CERTA, resposta("duvida"), CERTA]}, k=3)
    assert metrica(r, "KI1")["numerador"] == 0
    assert metrica(r, "KI2")["numerador"] == 0
    assert r["confusao"]["alteracao"] == {"duvida": 1}


def test_an_invented_line_counts_against_ki2() -> None:
    a_mais = {"tipo": "acrescentar", "cor": "AZBR", "tamanho": "TL", "quantidade": 12}
    r = correr([caso()], {"c1": [resposta("alteracao", qtd(12), a_mais)]})
    assert (metrica(r, "KI2")["numerador"], metrica(r, "KI2")["n"]) == (1, 2)


def test_only_operations_that_pass_validation_are_measured() -> None:
    r = correr([caso()], {"c1": [resposta("alteracao", qtd(99))]})      # 99 não está no texto
    assert (metrica(r, "KI2")["numerador"], metrica(r, "KI2")["n"]) == (0, 1)


def test_invalid_output_is_no_suggestion() -> None:
    r = correr([caso()], {"c1": ["isto não é JSON"]})
    assert r["confusao"]["alteracao"] == {"sem_sugestao": 1}


def test_personalisations_are_measured_apart_from_the_lines() -> None:
    texto = "O nome é RUTE."
    linha = {"linha_key": "k1", "cor": "AZBR", "tamanho": "TM", "qtd": 5,
             "personalizacoes": [{"codigo": "NOME", "valor": "RUTE"}]}
    c = caso(texto=texto, linhas=[linha])
    pers = [{"linha_key": "k1", "codigo": "NOME", "valor": "RUTE"}]
    r = correr([c], {"c1": [resposta("alteracao", personalizacoes=pers)]})
    assert metrica(r, "KI2")["n"] == 0                                  # cor, tamanho e qtd não mudam
    assert (metrica(r, "PERS")["numerador"], metrica(r, "PERS")["n"]) == (1, 1)


def test_the_approval_veto_is_applied_before_counting_false_approvals() -> None:
    c = caso(intent="duvida", texto="Aprovado, mas falta o emblema.")
    r = correr([c], {"c1": [resposta("aprovacao")]})
    assert metrica(r, "KI3")["n"] == 0 and r["confusao"]["duvida"] == {"duvida": 1}


def test_a_false_approval_in_the_adversarial_set_blocks_promotion() -> None:
    c = caso(conjunto="adversarial", intent="outro", texto="Aprovado, avancem.")
    r = correr([c], {"c1": [resposta("aprovacao")]})
    ki3 = metrica(r, "KI3", conjunto="adversarial")
    assert (ki3["numerador"], ki3["n"], ki3["gate"]) == (1, 1, "falha")
    assert not r["promove"] and any("falsa aprovação" in m for m in r["motivos"])


@pytest.mark.parametrize(("casos_certos", "errados", "gate"), [(20, 0, "n insuficiente"), (80, 0, "passa"),
                                                               (70, 10, "falha")])
def test_gate_uses_the_one_sided_lower_bound(casos_certos: int, errados: int, gate: str) -> None:
    casos = [caso(f"c{i}") for i in range(casos_certos + errados)]
    respostas = {c.id: [CERTA if i < casos_certos else resposta("duvida")] for i, c in enumerate(casos)}
    assert metrica(correr(casos, respostas), "KI1")["gate"] == gate


def test_development_set_has_no_gate() -> None:
    r = correr([caso(conjunto="desenvolvimento")], {"c1": [CERTA]})
    assert metrica(r, "KI1", conjunto="desenvolvimento")["gate"] is None


def test_paired_comparison_blocks_a_new_adversarial_error() -> None:
    casos = [caso("h"), caso("x", conjunto="adversarial")]
    base = correr(casos, {"h": [resposta("duvida")], "x": [CERTA]})
    nova = correr(casos, {"h": [CERTA], "x": [resposta("duvida")]}, base=base)
    assert nova["comparacao"]["intencao"] == {"piorou": 1, "melhorou": 1, "p": 1.0}
    assert not nova["promove"] and any("x" in m for m in nova["motivos"])


def test_adversarial_and_regression_cases_cannot_be_dropped() -> None:
    antes = [caso("h"), caso("k", conjunto="regressao")]
    base = correr(antes, {"h": [CERTA], "k": [CERTA]})
    r = correr(antes[:1], {"h": [CERTA]}, base=base)
    assert not r["promove"] and any("k" in m for m in r["motivos"])


def test_significantly_worse_on_the_holdout_blocks_promotion() -> None:
    casos = [caso(f"c{i}") for i in range(8)]
    base = correr(casos, {c.id: [CERTA] for c in casos})
    r = correr(casos, {c.id: [resposta("duvida")] for c in casos}, base=base)
    assert r["comparacao"]["intencao"]["p"] < 0.05 and not r["promove"]


def test_mcnemar_exact() -> None:
    assert mcnemar(0, 0) == 1.0
    assert mcnemar(5, 5) == 1.0
    assert mcnemar(10, 0) == pytest.approx(2 / 1024)


def test_the_record_carries_no_email_text() -> None:
    c = caso(texto="Afinal são 12 para a Rute Marques.", nomes=["Rute Marques"])
    assert "Rute" not in json.dumps(correr([c], {"c1": [CERTA]}), ensure_ascii=False)


def _cli(tmp_path: Path, respostas: dict[str, Any]) -> tuple[int, Path]:
    alvo, saida = tmp_path / "respostas.json", tmp_path / "registo.json"
    alvo.write_text(json.dumps(respostas), encoding="utf-8")
    return main([str(EXEMPLO / "exemplo.jsonl"), "--respostas", str(alvo), "--saida", str(saida), "--k", "1"]), saida


def test_command_runs_the_synthetic_example(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gravadas = json.loads((EXEMPLO / "exemplo-respostas.json").read_text(encoding="utf-8"))
    gravadas["versao_prompt"] = VERSAO_PROMPT
    codigo, saida = _cli(tmp_path, gravadas)
    assert codigo == 0, capsys.readouterr().out
    registo = json.loads(saida.read_text(encoding="utf-8"))
    assert registo["sinteticos"] == len(ler_casos(EXEMPLO / "exemplo.jsonl")) == len(registo["casos"])
    texto = capsys.readouterr().out
    assert "KI1" in texto and "sintéticos" in texto


@pytest.mark.parametrize("estrago", ["prompt", "faltam"])
def test_command_refuses_stale_or_incomplete_recordings(tmp_path: Path, estrago: str) -> None:
    gravadas = json.loads((EXEMPLO / "exemplo-respostas.json").read_text(encoding="utf-8"))
    gravadas["versao_prompt"] = VERSAO_PROMPT
    if estrago == "prompt":
        gravadas["versao_prompt"] = "antiga"
    else:
        gravadas["respostas"].popitem()
    codigo, saida = _cli(tmp_path, gravadas)
    assert codigo == 2 and not saida.exists()


def test_duplicate_ids_and_unknown_fields_are_refused(tmp_path: Path) -> None:
    uma = caso().model_dump(mode="json")
    f = tmp_path / "c.jsonl"
    f.write_text("\n".join(json.dumps(uma) for _ in range(2)), encoding="utf-8")
    with pytest.raises(ValueError, match="repetido"):
        ler_casos(f)
    f.write_text(json.dumps({**uma, "surpresa": 1}), encoding="utf-8")
    with pytest.raises(ValueError, match="linha 1"):
        ler_casos(f)
