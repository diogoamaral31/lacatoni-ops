"""PE-116: validação de personalizações (C09)."""
from __future__ import annotations

from decimal import Decimal

from lacatoni_ops.comercial import LinhaSnapshot, Personalizacao, validar_personalizacoes


def linha(key: str, qtd: int, *pers: tuple[str, str]) -> LinhaSnapshot:
    return LinhaSnapshot(key, 1, None, "AZ", "M", qtd, Decimal("1"),
                         tuple(Personalizacao(c, v) for c, v in pers))


def test_consistent_lists_pass() -> None:
    r = validar_personalizacoes([linha("a", 2, ("NOME", "Rui"), ("NUMC", "7"), ("NOME", "Ana"), ("NUMC", "9"))])
    assert not r.divergencias and not r.avisos and not r.bloqueia_envio


def test_lines_without_name_or_number_are_ignored() -> None:
    assert not validar_personalizacoes([linha("a", 15), linha("b", 3, ("PUBC", "Patrocinador"))]).divergencias


def test_divergence_is_per_line_and_per_code_and_blocks_sending() -> None:
    r = validar_personalizacoes([linha("a", 3, ("NOME", "A"), ("NOME", "B"), ("NUMC", "1"), ("NUMC", "2"), ("NUMC", "3")),
                                 linha("b", 1, ("NOME", "X"), ("NUMC", "5"))])
    assert [(d.linha_key, d.codigo, d.esperado, d.encontrado) for d in r.divergencias] == [("a", "NOME", 3, 2)]
    assert r.bloqueia_envio
    assert "a: NOME 2 != quantidade 3" in str(r.divergencias[0])


def test_names_without_numbers_diverge_on_the_missing_code() -> None:
    r = validar_personalizacoes([linha("a", 2, ("NOME", "A"), ("NOME", "B"))])
    assert [(d.codigo, d.encontrado) for d in r.divergencias] == [("NUMC", 0)]


def test_duplicate_numbers_are_a_warning_not_a_block() -> None:
    r = validar_personalizacoes([linha("a", 1, ("NOME", "A"), ("NUMC", "10")),
                                 linha("b", 1, ("NOME", "B"), ("NUMC", "10")),
                                 linha("c", 1, ("NOME", "C"), ("NUMC", "11"))])
    assert not r.bloqueia_envio
    assert [(a.codigo, a.valor, a.linhas) for a in r.avisos] == [("NUMC", "10", ("a", "b"))]
