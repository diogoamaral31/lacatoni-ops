"""Diagnóstico da escrita no Sage (PE-012, ADR-0006). Só lê, e responde ao que falta saber antes de escrever:

- que colunas um `INSERT` em `ARTIGOS` tem de preencher (obrigatórias e sem valor por omissão);
- se o Sage assina os documentos (colunas de hash/ATCUD em `DOCGCCAB`) e em que tipos: esses nunca por SQL;
- que triggers correm ao escrever nessas tabelas;
- se o próprio Sage recusa dois artigos com o mesmo código (a última defesa contra duplicados, PE-211).

Corre-se à mão, fora de horas: `python -m lacatoni_ops.sage --diagnostico`."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .leitura import SageError

Consultar = Callable[[str], list[tuple[Any, ...]]]

TABELAS = ("ARTIGOS", "DOCGCCAB", "DOCGCLIN")      # as mesmas que estão escritas nas duas queries abaixo
COLUNAS_SQL = (
    "SELECT C.TABLE_NAME, C.COLUMN_NAME, C.DATA_TYPE, C.CHARACTER_MAXIMUM_LENGTH, C.IS_NULLABLE, C.COLUMN_DEFAULT"
    " FROM INFORMATION_SCHEMA.COLUMNS AS C WHERE C.TABLE_SCHEMA = 'dbo'"
    " AND C.TABLE_NAME IN ('ARTIGOS', 'DOCGCCAB', 'DOCGCLIN')"
    " AND COLUMNPROPERTY(OBJECT_ID('dbo.' + C.TABLE_NAME), C.COLUMN_NAME, 'IsIdentity') = 0"
    " AND COLUMNPROPERTY(OBJECT_ID('dbo.' + C.TABLE_NAME), C.COLUMN_NAME, 'IsComputed') = 0"
    " ORDER BY C.TABLE_NAME, C.ORDINAL_POSITION"
)
# Só o último ano, agrupado por tipo de documento: quantos têm cada coluna de assinatura preenchida.
DOCUMENTOS_SQL = (
    "SELECT D.TPDOC, COUNT(*) AS n, {colunas} FROM dbo.DOCGCCAB AS D"
    " WHERE D.ANO >= YEAR(GETDATE()) - 1 GROUP BY D.TPDOC ORDER BY D.TPDOC"
)
TRIGGERS_SQL = (
    "SELECT OBJECT_NAME(T.parent_id) AS tabela, T.name FROM sys.triggers AS T"
    " WHERE OBJECT_NAME(T.parent_id) IN ('ARTIGOS', 'DOCGCCAB', 'DOCGCLIN') ORDER BY 1, 2"
)
# Índices únicos (ou a chave primária) de ARTIGOS que têm a coluna CODIGO, com o número de colunas de cada um.
UNICIDADE_SQL = (
    "SELECT I.name, (SELECT COUNT(*) FROM sys.index_columns AS N WHERE N.object_id = I.object_id"
    " AND N.index_id = I.index_id AND N.is_included_column = 0) AS colunas, C.name AS coluna"
    " FROM sys.indexes AS I JOIN sys.index_columns AS X ON X.object_id = I.object_id AND X.index_id = I.index_id"
    " JOIN sys.columns AS C ON C.object_id = X.object_id AND C.column_id = X.column_id"
    " WHERE I.object_id = OBJECT_ID('dbo.ARTIGOS') AND I.is_unique = 1 AND I.is_disabled = 0 AND I.has_filter = 0"
    " AND X.is_included_column = 0 ORDER BY I.name, X.key_ordinal"
)
_ASSINATURA = re.compile(r"HASH|ATCUD|ASSINA|SIGN|CERTIF", re.I)
_IDENTIFICADOR = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")


@dataclass(frozen=True)
class Diagnostico:
    obrigatorias: dict[str, list[str]]
    colunas_assinatura: list[str]
    documentos: dict[str, tuple[int, dict[str, int]]] = field(default_factory=dict)
    triggers: list[tuple[str, str]] = field(default_factory=list)
    codigo_unico: bool = False

    def assinados(self) -> list[str]:
        """Tipos de documento com alguma coluna de assinatura preenchida: não se escrevem por SQL."""
        return sorted(t for t, (_, cheias) in self.documentos.items() if any(cheias.values()))


def _identificador(nome: str) -> str:
    if not _IDENTIFICADOR.match(nome):
        raise SageError(f"nome de coluna inesperado no Sage: {nome!r}")
    return nome


def diagnosticar(consultar: Consultar) -> Diagnostico:
    obrigatorias: dict[str, list[str]] = {t: [] for t in TABELAS}
    assinatura: list[str] = []
    for tabela, coluna, _tipo, _tam, nulo, omissao in consultar(COLUNAS_SQL):
        tabela, coluna = str(tabela), str(coluna)
        if str(nulo).upper() == "NO" and omissao is None:
            obrigatorias.setdefault(tabela, []).append(coluna)
        if tabela == "DOCGCCAB" and _ASSINATURA.search(coluna):
            assinatura.append(_identificador(coluna))
    documentos: dict[str, tuple[int, dict[str, int]]] = {}
    if assinatura:
        contagens = ", ".join(f"COUNT(NULLIF(LTRIM(RTRIM(CONVERT(nvarchar(400), D.[{c}]))), '')) AS c{i}"
                              for i, c in enumerate(assinatura))
        for tpdoc, n, *cheias in consultar(DOCUMENTOS_SQL.format(colunas=contagens)):
            documentos[str(tpdoc).strip()] = (int(n), {c: int(v or 0) for c, v in zip(assinatura, cheias, strict=True)})
    triggers = [(str(t), str(nome)) for t, nome in consultar(TRIGGERS_SQL)]
    codigo_unico = any(int(n) == 1 and str(coluna).upper() == "CODIGO" for _, n, coluna in consultar(UNICIDADE_SQL))
    return Diagnostico(obrigatorias, assinatura, documentos, triggers, codigo_unico)


def relatorio(d: Diagnostico) -> str:
    linhas = ["Colunas obrigatórias sem valor por omissão (um INSERT tem de as preencher):"]
    linhas += [f"  {t}: {', '.join(c) if c else '(nenhuma)'}" for t, c in d.obrigatorias.items()]
    if not d.colunas_assinatura:
        linhas.append("DOCGCCAB sem colunas de assinatura: confirmar com o parceiro Sage onde fica o hash.")
    else:
        linhas.append(f"Colunas de assinatura em DOCGCCAB: {', '.join(d.colunas_assinatura)}")
        assinados = d.assinados()
        linhas.append("Documentos do último ano com assinatura preenchida (não escrever por SQL):")
        for t in assinados:
            n, cheias = d.documentos[t]
            linhas.append(f"  {t}: {n} documentos, " + ", ".join(f"{c} {v}" for c, v in cheias.items()))
        sem = [t for t in d.documentos if t not in assinados]
        linhas.append(f"Sem assinatura: {', '.join(sem) if sem else '(nenhum)'}")
    linhas.append("Triggers (lógica que corre ao escrever): "
                  + (", ".join(f"{t}.{n}" for t, n in d.triggers) if d.triggers else "(nenhum)"))
    linhas.append("ARTIGOS.CODIGO é único: o Sage recusa um artigo repetido." if d.codigo_unico else
                  "ATENÇÃO: ARTIGOS.CODIGO não tem índice único. Dois escritores ao mesmo tempo podiam duplicar um artigo:"
                  " NÃO ligar o escritor sem o resolver com o parceiro Sage.")
    return "\n".join(linhas)
