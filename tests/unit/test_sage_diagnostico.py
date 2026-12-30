"""PE-012 / ADR-0006: o diagnóstico da escrita só lê, e responde às perguntas concretas (colunas obrigatórias,
assinatura dos documentos, triggers) antes de se escrever no Sage."""
from __future__ import annotations

from typing import Any

import pytest

from lacatoni_ops.sage import SageError, assert_read_only
from lacatoni_ops.sage.diagnostico import (
    COLUNAS_SQL,
    DOCUMENTOS_SQL,
    TRIGGERS_SQL,
    UNICIDADE_SQL,
    diagnosticar,
    relatorio,
)


class SageFalso:
    def __init__(self, respostas: dict[str, list[tuple[Any, ...]]]) -> None:
        self.respostas = respostas
        self.pedidas: list[str] = []

    def consultar(self, sql: str) -> list[tuple[Any, ...]]:
        assert_read_only(sql)
        self.pedidas.append(sql)
        for chave, linhas in self.respostas.items():
            if chave in sql:
                return linhas
        return []


def sage_com_assinatura() -> SageFalso:
    return SageFalso({
        "IS_NULLABLE": [("ARTIGOS", "CODIGO", "nvarchar", 30, "NO", None),
                        ("ARTIGOS", "NOME", "nvarchar", 100, "NO", None),
                        ("ARTIGOS", "UNIDADE", "nvarchar", 5, "NO", "('UN')"),
                        ("DOCGCCAB", "HASH", "nvarchar", 200, "YES", None),
                        ("DOCGCCAB", "ATCUD", "nvarchar", 70, "YES", None),
                        ("DOCGCCAB", "TPDOC", "nvarchar", 5, "NO", None)],
        "GROUP BY": [("ENC", 120, 120, 118), ("FAC", 300, 300, 300), ("ORC", 10, 0, 0)],
        "sys.triggers": [("ARTIGOS", "TR_ARTIGOS_LOG")],
    })


def test_every_query_is_a_single_select() -> None:
    for sql in (COLUNAS_SQL, TRIGGERS_SQL, UNICIDADE_SQL):
        assert_read_only(sql)
    assert_read_only(DOCUMENTOS_SQL.format(colunas="COUNT(HASH) AS c0, COUNT(ATCUD) AS c1"))


def test_it_finds_the_required_columns_and_which_documents_are_signed() -> None:
    sage = sage_com_assinatura()
    d = diagnosticar(sage.consultar)
    assert d.obrigatorias["ARTIGOS"] == ["CODIGO", "NOME"]          # UNIDADE tem valor por omissão
    assert d.colunas_assinatura == ["HASH", "ATCUD"]
    assert d.documentos["ENC"] == (120, {"HASH": 120, "ATCUD": 118})
    assert d.assinados() == ["ENC", "FAC"]
    assert d.triggers == [("ARTIGOS", "TR_ARTIGOS_LOG")]
    texto = relatorio(d)
    assert "ENC" in texto and "não escrever por SQL" in texto and "CODIGO, NOME" in texto and "TR_ARTIGOS_LOG" in texto


def test_without_signature_columns_it_does_not_read_the_documents() -> None:
    sage = SageFalso({"IS_NULLABLE": [("ARTIGOS", "CODIGO", "nvarchar", 30, "NO", None)]})
    d = diagnosticar(sage.consultar)
    assert d.colunas_assinatura == [] and d.documentos == {}
    assert not any("GROUP BY" in s for s in sage.pedidas)
    assert "sem colunas de assinatura" in relatorio(d)


def test_a_strange_column_name_is_refused_before_it_reaches_the_query() -> None:
    sage = SageFalso({"IS_NULLABLE": [("DOCGCCAB", "HASH]; DROP TABLE x--", "nvarchar", 9, "YES", None)]})
    with pytest.raises(SageError):
        diagnosticar(sage.consultar)


def test_the_command_prints_the_report_and_writes_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    from lacatoni_ops.sage.__main__ import correr

    sage = sage_com_assinatura()
    assert correr(["--diagnostico"], leitor=sage) == 0          # type: ignore[arg-type]
    assert "não escrever por SQL" in capsys.readouterr().out
    assert all(s.lstrip().upper().startswith("SELECT") for s in sage.pedidas)
    assert correr(["--diagnostico"], leitor=object()) == 1      # type: ignore[arg-type]


@pytest.mark.parametrize(("linhas", "unico"), [
    ([("PK_ARTIGOS", 1, "CODIGO")], True),
    ([("PK_ARTIGOS", 1, "ID"), ("UX_CODIGO", 1, "codigo")], True),
    ([("UX_DOIS", 2, "CODIGO")], False),            # só é único em conjunto com outra coluna
    ([], False),
])
def test_it_says_if_the_sage_itself_refuses_a_repeated_article(linhas: list[tuple[Any, ...]], unico: bool) -> None:
    """A última defesa contra duplicados (PE-211): um escritor que acorda tarde só não duplica se CODIGO for único."""
    sage = sage_com_assinatura()
    sage.respostas = {"sys.indexes": linhas, **sage.respostas}
    d = diagnosticar(sage.consultar)
    assert d.codigo_unico is unico
    texto = relatorio(d)
    assert ("CODIGO é único" in texto) is unico and ("NÃO ligar o escritor" in texto) is not unico
