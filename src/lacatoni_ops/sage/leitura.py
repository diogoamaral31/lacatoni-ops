"""Leitura do Sage 100c (só SELECT). Reutiliza o desenho do `lacatoni_sage` de produção:
uma única instrução SELECT, validada antes de correr. A escrita no Sage NUNCA passa por aqui
(só pelo escritor, através da fila de comandos: ADR-0006)."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Protocol

from lacatoni_ops.catalogo import ArtigoSage
from lacatoni_ops.comercial import ClienteSage

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|exec|execute|grant|into)\b", re.I)

CATEGORIAS = {1: "MERC", 2: "MPRIMA", 3: "PACAB", 0: "OUTROS"}   # igual à leitura de produção

ARTIGOS_SQL = (
    "SELECT LTRIM(RTRIM(CONVERT(nvarchar(100), A.CODIGO))) AS codigo,"
    " A.PRODUCTCATEGORYCODE AS categoria FROM dbo.ARTIGOS AS A"
)
CLIENTES_SQL = (
    "SELECT LTRIM(RTRIM(CONVERT(nvarchar(50), CLI.CODIGO))) AS codigo,"
    " LTRIM(RTRIM(CONVERT(nvarchar(200), CLI.NOME))) AS nome FROM dbo.CLIENTES AS CLI"
)


class SageError(RuntimeError):
    pass


def assert_read_only(sql: str) -> None:
    """A ligação só corre uma instrução SELECT; qualquer outra coisa é recusada."""
    s = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    s = re.sub(r"--[^\n]*", " ", s).strip().rstrip(";").strip()
    if not s.lower().startswith(("select", "with")) or ";" in s:
        raise SageError("A query do Sage tem de ser uma única instrução SELECT.")
    if _FORBIDDEN.search(s):
        raise SageError("A query do Sage contém uma palavra que não é de leitura.")


class LeitorSage(Protocol):
    def artigos(self) -> list[ArtigoSage]: ...
    def clientes(self) -> list[ClienteSage]: ...


class LeitorSQL:
    """Adaptador sobre uma ligação DB-API (pyodbc). `abrir` devolve uma ligação nova com a conta
    SÓ DE LEITURA (PE-009), lida de variável de ambiente ou cofre, nunca de ficheiro."""

    def __init__(self, abrir: Callable[[], Any]) -> None:
        self._abrir = abrir

    def _linhas(self, sql: str) -> list[tuple[Any, ...]]:
        assert_read_only(sql)
        conn = self._abrir()
        try:
            cur = conn.cursor()
            cur.execute(sql)
            return [tuple(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def consultar(self, sql: str) -> list[tuple[Any, ...]]:
        """Uma query de leitura qualquer (o diagnóstico da escrita); passa pela mesma validação."""
        return self._linhas(sql)

    def artigos(self) -> list[ArtigoSage]:
        return [ArtigoSage(str(c).strip(), CATEGORIAS.get(int(k or 0), "OUTROS"))
                for c, k in self._linhas(ARTIGOS_SQL) if c and str(c).strip()]

    def clientes(self) -> list[ClienteSage]:
        return [ClienteSage(str(c).strip(), str(n or "").strip())
                for c, n in self._linhas(CLIENTES_SQL) if c and str(c).strip()]
