"""PE-305: extrator CSV determinístico (C06): separadores, codificações, decimais PT, nada ignorado."""
from __future__ import annotations

import csv
import io

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from lacatoni_ops.ingestao import CsvRecusado, Mapeamento, extrair_csv


def test_recognised_header_extracts_every_line_without_help() -> None:
    r = extrair_csv(b"Artigo;Cor;Tamanho;Quantidade\n26LC012COAZ0001;AZBR;M;5\nCamisola;PR;L;10\n")
    assert r.reconhecido and not r.erros
    assert [(x.linha, x.artigo, x.cor, x.tamanho, x.quantidade) for x in r.linhas] == [
        (2, "26LC012COAZ0001", "AZBR", "M", 5), (3, "Camisola", "PR", "L", 10)]


@pytest.mark.parametrize("sep", [";", ",", "\t", "|"])
def test_separators_are_detected(sep: str) -> None:
    r = extrair_csv(sep.join(["Tam", "Qtd", "Cor"]).encode() + b"\n" + sep.join(["XL", "3", "AZ"]).encode())
    assert [(x.tamanho, x.quantidade, x.cor) for x in r.linhas] == [("XL", 3, "AZ")]


@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "cp1252", "utf-16"])
def test_encodings_from_excel(enc: str) -> None:
    r = extrair_csv("Tamanho;Quantidade;Nome;Número\nM;1;João Gonçalves;7\n".encode(enc))
    assert [(x.nome, x.numero, x.quantidade) for x in r.linhas] == [("João Gonçalves", "7", 1)]


@pytest.mark.parametrize(("texto", "esperado"), [("5", 5), ("5,00", 5), ("1.000", 1000), ("1 000", 1000), ("12.0", 12)])
def test_portuguese_numbers(texto: str, esperado: int) -> None:
    r = extrair_csv(f"Tamanho;Quantidade\nM;{texto}\n".encode())
    assert [x.quantidade for x in r.linhas] == [esperado], r.erros


@pytest.mark.parametrize("texto", ["2,5", "abc", "-3", "0", "", "1e9", "99999999"])
def test_invalid_quantity_is_shown_never_ignored(texto: str) -> None:
    r = extrair_csv(f"Tamanho;Quantidade\nM;{texto}\nL;2\n".encode())
    assert [x.quantidade for x in r.linhas] == [2]
    assert [(e.linha, "quantidade" in e.motivo) for e in r.erros] == [(2, True)]


def test_one_row_per_shirt_counts_as_one_piece() -> None:
    r = extrair_csv(b"Tamanho;Nome;Numero\nM;Rui;7\nS;Ana;9\n")
    assert [(x.tamanho, x.quantidade, x.nome, x.numero) for x in r.linhas] == [("M", 1, "Rui", "7"), ("S", 1, "Ana", "9")]


def test_row_without_size_is_an_error_and_blank_rows_are_skipped() -> None:
    r = extrair_csv(b"Tamanho;Quantidade\n;3\n\n;;\nM;1\n")
    assert [(e.linha, "tamanho" in e.motivo) for e in r.erros] == [(2, True)]
    assert [x.linha for x in r.linhas] == [5]


def test_unknown_header_asks_for_a_mapping_instead_of_guessing() -> None:
    dados = b"Talla;Cuantos;Color\nM;3;AZ\n"
    r = extrair_csv(dados)
    assert not r.reconhecido and not r.linhas and r.cabecalho == ("Talla", "Cuantos", "Color")
    assert r.amostra == (("M", "3", "AZ"),)
    r2 = extrair_csv(dados, mapeamento=Mapeamento({"tamanho": "Talla", "quantidade": "Cuantos", "cor": "Color"}))
    assert r2.reconhecido and [(x.tamanho, x.quantidade, x.cor) for x in r2.linhas] == [("M", 3, "AZ")]


@pytest.mark.parametrize("colunas", [{}, {"tamanho": "Talla"}, {"quantidade": "Cuantos"},
                                     {"tamanho": "Talla", "quantidade": "Nao existe"}, {"inventado": "Talla", "tamanho": "Talla"}])
def test_incomplete_or_wrong_mapping_is_refused(colunas: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        extrair_csv(b"Talla;Cuantos\nM;3\n", mapeamento=Mapeamento(colunas))


@pytest.mark.parametrize("dados", [b"", b"\x00\x01\x02binario", b"x" * (2 * 1024 * 1024 + 1),
                                   b"Tamanho;Quantidade\n" + b"M;1\n" * 5001])
def test_disproportionate_or_binary_files_are_refused(dados: bytes) -> None:
    with pytest.raises(CsvRecusado):
        extrair_csv(dados)


def test_formula_cells_are_kept_as_text_and_neutralised() -> None:
    r = extrair_csv(b'Tamanho;Quantidade;Nome\nM;1;=HYPERLINK("http://x")\n')
    assert r.linhas[0].nome == '\'=HYPERLINK("http://x")'


_PALAVRA = st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", min_size=1, max_size=6)


@settings(max_examples=200, deadline=None)
@given(st.lists(st.tuples(_PALAVRA, st.integers(1, 100_000), _PALAVRA), min_size=1, max_size=20),
       st.sampled_from([";", ",", "\t", "|"]), st.sampled_from(["utf-8", "utf-8-sig", "cp1252", "utf-16"]))
def test_round_trip_is_exact(linhas: list[tuple[str, int, str]], sep: str, enc: str) -> None:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=sep)
    w.writerow(["Tamanho", "Quantidade", "Cor"])
    w.writerows(linhas)
    r = extrair_csv(buf.getvalue().encode(enc))
    assert not r.erros and [(x.tamanho, x.quantidade, x.cor) for x in r.linhas] == linhas
