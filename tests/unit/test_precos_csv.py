"""PE-106: leitura e pré-visualização do CSV de preços (sem base de dados)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from lacatoni_ops.comercial import pre_visualizar

CAB = "tipo;chave;escalao_qtd;valor;inicio;fim\n"


def test_valid_file_with_semicolon_and_comma_decimals() -> None:
    pv = pre_visualizar(CAB + "pai;26LC012;1;12,50;2026-01-01;2026-12-31\nfamilia;012;10;9.90;01/01/2026;\n")
    assert pv.ok and not pv.erros
    assert pv.linhas[0].valor == Decimal("12.50") and pv.linhas[0].fim == date(2026, 12, 31)
    assert pv.linhas[1].fim is None and pv.linhas[1].inicio == date(2026, 1, 1)


def test_comma_delimiter_and_bom() -> None:
    pv = pre_visualizar("﻿tipo,chave,escalao_qtd,valor,inicio\npai,26LC012,1,10,2026-01-01\n")
    assert pv.ok


def test_errors_are_reported_per_line_without_stopping() -> None:
    pv = pre_visualizar(CAB + "xx;A;1;1;2026-01-01;\npai;;1;1;2026-01-01;\npai;B;0;1;2026-01-01;\n"
                        "pai;C;1;abc;2026-01-01;\npai;D;1;-5;2026-01-01;\npai;E;1;1;ontem;\n"
                        "pai;F;1;1;2026-02-01;2026-01-01\npai;G;1;1;2026-01-01;\n")
    assert [n for n, _ in pv.erros] == [2, 3, 4, 5, 6, 7, 8]
    assert len(pv.linhas) == 1 and pv.linhas[0].chave == "G"
    assert not pv.ok


def test_overlap_inside_the_file_is_an_error_but_other_tiers_are_fine() -> None:
    pv = pre_visualizar(CAB + "pai;A;1;1;2026-01-01;2026-06-30\npai;A;1;2;2026-06-30;\n"
                        "pai;A;10;1;2026-01-01;\npai;A;1;3;2026-07-01;\n")
    assert [n for n, _ in pv.erros] == [3]
    assert "sobreposta com a linha 2" in pv.erros[0][1]
    assert len(pv.linhas) == 3


def test_missing_columns_and_empty_file() -> None:
    assert pre_visualizar("tipo;chave\npai;A\n").erros == [(1, "colunas em falta: escalao_qtd, valor, inicio")]
    assert pre_visualizar(CAB).erros == [(1, "ficheiro sem linhas")]
    assert pre_visualizar("").erros
