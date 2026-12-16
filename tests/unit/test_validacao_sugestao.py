"""PE-308: validação determinística do que o interpretador devolve."""
from __future__ import annotations

from decimal import Decimal

import pytest

from lacatoni_ops.comercial import LinhaSnapshot, Personalizacao
from lacatoni_ops.interpretacao import Sugestao, ler_sugestao, pseudonimizar, repor, validar

BASE = {
    "k1": LinhaSnapshot("k1", 1, None, "AZBR", "MM", 10, Decimal("9")),
    "k2": LinhaSnapshot("k2", 1, None, "AZBR", "LL", 5, Decimal("9")),
}
CORES, TAMANHOS = {"AZ", "BR", "PR"}, {"SS", "MM", "LL", "XL"}


def sug(*operacoes: dict[str, object], **extra: object) -> Sugestao:
    s, _ = ler_sugestao({"intent": "alteracao", "confianca": 0.9, "operacoes": list(operacoes), **extra})
    return s


def validacao(s: Sugestao, texto: str, **kw: object):  # type: ignore[no-untyped-def]
    return validar(s, BASE, texto_fonte=texto, cores=CORES, tamanhos=TAMANHOS, **kw)  # type: ignore[arg-type]


def test_valid_operations_are_applicable() -> None:
    r = validacao(sug({"tipo": "alterar_quantidade", "linha_key": "k1", "quantidade": 12},
                      {"tipo": "acrescentar", "cor": "prbr", "tamanho": "ss", "quantidade": 2},
                      {"tipo": "remover", "linha_key": "k2"}), "mudem o 10 para 12, mais duas PR S e tirem as L")
    assert r.aplicavel and [o.valida for o in r.operacoes] == [True, True, True]


@pytest.mark.parametrize(("op", "motivo"), [
    ({"tipo": "remover", "linha_key": "zz"}, "não existe"),
    ({"tipo": "alterar_quantidade", "linha_key": "k1"}, "quantidade"),
    ({"tipo": "alterar_quantidade", "linha_key": "k1", "quantidade": 2.5}, "inteira"),
    ({"tipo": "alterar_quantidade", "linha_key": "k1", "quantidade": 0}, "inteira"),
    ({"tipo": "alterar_quantidade", "linha_key": "k1", "quantidade": 37}, "não aparece no texto"),
    ({"tipo": "alterar_tamanho", "linha_key": "k1", "tamanho": "XXXL"}, "tamanho"),
    ({"tipo": "alterar_cor", "linha_key": "k1", "cor": "ROSA"}, "cor"),
    ({"tipo": "alterar_cor", "linha_key": "k1", "cor": "AZ"}, "cor"),
    ({"tipo": "acrescentar", "cor": "AZBR", "quantidade": 2}, "tamanho"),
    ({"tipo": "acrescentar", "cor": "AZBR", "tamanho": "MM", "quantidade": 2}, "já existe"),
    ({"tipo": "acrescentar", "linha_key": "k1", "cor": "PRBR", "tamanho": "MM", "quantidade": 2}, "já está usada"),
])
def test_invalid_operations_are_rejected_with_a_reason(op: dict[str, object], motivo: str) -> None:
    r = validacao(sug(op), "2 camisolas, mudar 10 para 2")
    assert not r.aplicavel and not r.operacoes[0].valida and motivo in r.operacoes[0].motivo
    assert r.operacoes_aplicaveis == ()


def test_repeated_and_conflicting_operations() -> None:
    r = validacao(sug({"tipo": "remover", "linha_key": "k1"}, {"tipo": "remover", "linha_key": "k1"},
                      {"tipo": "alterar_quantidade", "linha_key": "k1", "quantidade": 3}), "tirem, ficam 3")
    assert [o.valida for o in r.operacoes] == [True, False, False]


def test_declared_total_is_checked_against_the_result() -> None:
    op = {"tipo": "alterar_quantidade", "linha_key": "k1", "quantidade": 12}
    assert validacao(sug(op, total_declarado=17), "12 M, total 17").aplicavel
    errado = validacao(sug(op, total_declarado=20), "12 M, total 20")
    assert not errado.aplicavel and any("total" in p for p in errado.problemas)
    assert any("total" in p for p in validacao(sug(op), "12 M, total: 99").problemas)        # total lido do texto
    assert any("não aparece" in p for p in validacao(sug(op, total_declarado=17), "12 M").problemas)


def test_personalisations_must_match_quantities_and_be_in_the_text() -> None:
    s = sug({"tipo": "acrescentar", "linha_key": "nova", "cor": "PRBR", "tamanho": "SS", "quantidade": 2},
            personalizacoes=[{"linha_key": "nova", "codigo": c, "valor": v}
                             for c, v in (("NOME", "Rui"), ("NUMC", "7"), ("NOME", "Ana"), ("NUMC", "9"))])
    assert validacao(s, "2 PR S com os nomes Rui e Ana, números 7 e 9").aplicavel
    assert any("Ana" in p for p in validacao(s, "2 PR S, Rui, números 7 e 9").problemas)
    falta = sug({"tipo": "acrescentar", "linha_key": "n", "cor": "PRBR", "tamanho": "SS", "quantidade": 2},
                personalizacoes=[{"linha_key": "n", "codigo": "NUMC", "valor": "7"}])
    assert any("NUMC" in p for p in validacao(falta, "2 PR S, numero 7").problemas)
    assert any("linha" in p for p in validacao(sug(personalizacoes=[{"linha_key": "zz", "codigo": "NOME", "valor": "Rui"}]),
                                               "Rui").problemas)


def test_atypical_quantities_are_a_warning_not_an_error() -> None:
    r = validacao(sug({"tipo": "alterar_quantidade", "linha_key": "k1", "quantidade": 9000}), "9000")
    assert r.aplicavel and r.avisos


def test_price_and_other_forbidden_fields_are_dropped() -> None:
    """PE-308/PE-312: um preço vindo do LLM é ignorado; nunca chega à sugestão."""
    s, ignorados = ler_sugestao({
        "intent": "alteracao", "confianca": 1, "estado": "aprovada", "proposta_id": 9, "pode_aprovar": True,
        "operacoes": [{"tipo": "remover", "linha_key": "k1", "preco_unit": 0.01, "sku_codigo": "X"}]})
    assert set(ignorados) == {"estado", "proposta_id", "pode_aprovar", "operacoes.preco_unit", "operacoes.sku_codigo"}
    assert "preco" not in s.model_dump_json() and "sku" not in s.model_dump_json()


@pytest.mark.parametrize("bruto", [
    {}, {"intent": "comprar", "confianca": 0.5}, {"intent": "duvida", "confianca": 2},
    {"intent": "duvida", "confianca": float("nan")},
    {"intent": "alteracao", "confianca": 0.5, "operacoes": [{"tipo": "apagar_tudo"}]}, [1, 2],
])
def test_invalid_output_is_refused(bruto: object) -> None:
    with pytest.raises(ValueError):
        ler_sugestao(bruto)


def test_pseudonymisation_hides_names_and_contacts_and_is_reversible() -> None:
    texto = "O Rui Silva e a Ana querem M. Contacto rui@clube.pt, 912 345 678.\n\nCumprimentos,\nMaria\nRua X 1"
    limpo, mapa = pseudonimizar(texto, ["Rui Silva", "Ana"])
    for segredo in ("Rui", "Silva", "Ana ", "rui@clube.pt", "912 345 678", "Maria", "Rua X"):
        assert segredo not in limpo
    assert repor("[[P1]] e [[P2]]", mapa) == "Rui Silva e Ana"
    assert pseudonimizar("Anabela quer 2", ["Ana"])[0] == "[[P2]] quer 2"       # palavra inteira: não "[[P1]]bela"
    assert Personalizacao("NOME", repor("[[P1]]", mapa)).valor == "Rui Silva"
