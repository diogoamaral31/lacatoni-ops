"""PE-607: do texto do cliente para o código do catálogo, sem adivinhar (ADR-0007).

Aceita-se só a igualdade exata com o nome (ou o código) de um valor ativo, depois de normalizar dos dois lados:
acentos, maiúsculas, hífenes, o plural simples e o género (verdes → verde, brancas → branco). Se o texto bater em mais
de um código, ou em nenhum, a resposta é None: a linha fica por decidir e escolhe uma pessoa."""
from __future__ import annotations

import re
import unicodedata

import psycopg

CATALOGOS_DE_NOMES = ("molde", "malha", "cor", "tamanho")


def _singular(p: str) -> str:
    if len(p) > 3 and p.endswith("oes"):
        return p[:-3] + "ao"
    if len(p) > 3 and p.endswith("uis"):                       # azuis → azul
        return p[:-3] + "ul"
    if len(p) > 3 and p.endswith("es") and p[-3] in "rzs":     # cores → cor
        return p[:-2]
    if len(p) > 2 and p.endswith("s"):
        return p[:-1]
    return p


def _masculino(p: str) -> str:
    return p[:-1] + "o" if len(p) > 3 and p.endswith("a") else p


def normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return " ".join(_masculino(_singular(p)) for p in re.sub(r"[^a-z0-9]+", " ", t).split())


class Nomes:
    """Os nomes ativos dos catálogos, carregados uma vez (uma consulta por catálogo)."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._por_nome: dict[str, dict[str, set[str]]] = {}
        self._nome: dict[str, dict[str, str]] = {}
        for cat in CATALOGOS_DE_NOMES:
            mapa: dict[str, set[str]] = {}
            self._nome[cat] = {}
            for codigo, nome in conn.execute(f"SELECT codigo, nome FROM {cat} WHERE ativo"):  # noqa: S608 - nomes fixos
                self._nome[cat][codigo] = nome
                for chave in {normalizar(nome), normalizar(codigo)}:
                    mapa.setdefault(chave, set()).add(codigo)
            self._por_nome[cat] = mapa

    def codigo(self, catalogo: str, texto: str) -> str | None:
        codigos = self._por_nome[catalogo].get(normalizar(texto or ""), set())
        return next(iter(codigos)) if len(codigos) == 1 else None

    def nome(self, catalogo: str, codigo: str) -> str:
        return self._nome[catalogo].get(codigo, codigo)

    def existe(self, catalogo: str, codigo: str) -> bool:
        """O código é um valor ativo do catálogo."""
        return codigo in self._nome[catalogo]
