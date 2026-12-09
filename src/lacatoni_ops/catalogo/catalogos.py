"""Manutenção dos catálogos de codificação (PE-102). Valores nunca se apagam: desativam-se."""
from __future__ import annotations

from collections.abc import Iterable

import psycopg

from .codigos import decompor

# lista fechada: o nome da tabela nunca vem de input
CATALOGOS = {"molde": "nome", "malha": "nome", "cor": "nome", "tamanho": "nome", "prefixo": "descricao"}
PROCESSOS = ("corte", "sublimado", "merchandise", "emblema", "transfer", "outro")


def _tabela(nome: str) -> str:
    if nome not in CATALOGOS:
        raise ValueError(f"catálogo desconhecido: {nome}")
    return nome


def adicionar_valor(conn: psycopg.Connection, catalogo: str, codigo: str, nome: str, *,
                    ordem: int | None = None, processo_padrao: str | None = None) -> int:
    t = _tabela(catalogo)
    if t == "tamanho" and ordem is None:
        raise ValueError("tamanho precisa de ordem")
    if t == "malha" and processo_padrao is not None and processo_padrao not in PROCESSOS:
        raise ValueError(f"processo_padrao inválido: {processo_padrao}")
    colunas, valores = ["codigo", CATALOGOS[t]], [codigo, nome]
    if t == "tamanho":
        colunas.append("ordem")
        valores.append(ordem)  # type: ignore[arg-type]
    if t == "malha" and processo_padrao:
        colunas.append("processo_padrao")
        valores.append(processo_padrao)
    ph = ", ".join(["%s"] * len(valores))
    row = conn.execute(f"INSERT INTO {t} ({', '.join(colunas)}) VALUES ({ph}) RETURNING id",  # noqa: S608
                       valores).fetchone()
    if row is None:
        raise RuntimeError("falha ao inserir")
    return int(row[0])


def definir_ativo(conn: psycopg.Connection, catalogo: str, codigo: str, ativo: bool) -> None:
    t = _tabela(catalogo)
    if conn.execute(f"UPDATE {t} SET ativo = %s WHERE codigo = %s", (ativo, codigo)).rowcount == 0:  # noqa: S608
        raise LookupError(f"{catalogo} {codigo} não existe")


def valores_ativos(conn: psycopg.Connection, catalogo: str) -> set[str]:
    t = _tabela(catalogo)
    return {r[0] for r in conn.execute(f"SELECT codigo FROM {t} WHERE ativo")}  # noqa: S608


def segmentos_em_falta(conn: psycopg.Connection, codigo: str) -> list[str]:
    """Segmentos do código que não existem (ativos) nos catálogos. Vazio = decompõe-se."""
    seg = decompor(codigo)
    if seg is None:
        return ["forma"]
    falta: list[str] = []
    if seg.xx not in valores_ativos(conn, "prefixo"):
        falta.append("prefixo")
    if seg.molde not in valores_ativos(conn, "molde"):
        falta.append("molde")
    if seg.malha not in valores_ativos(conn, "malha"):
        falta.append("malha")
    cores = valores_ativos(conn, "cor")
    if not all(c in cores for c in seg.cores):
        falta.append("cor")
    if seg.tamanho not in valores_ativos(conn, "tamanho"):
        falta.append("tamanho")
    return falta


def taxa_decomposicao(conn: psycopg.Connection, codigos: Iterable[str]) -> float:
    """% de códigos que se decompõem nos catálogos (meta PE-102: >= 95 % dos PACAB conformes)."""
    lista = list(codigos)
    if not lista:
        return 0.0
    return 100 * sum(1 for c in lista if not segmentos_em_falta(conn, c)) / len(lista)


def carregar_de_analise(conn: psycopg.Connection, frequencias: dict[str, dict[str, int]],
                        nomes: dict[tuple[str, str], str] | None = None) -> dict[str, int]:
    """Carrega os valores revistos por uma pessoa (saída de `analisar`). Idempotente.
    Os tamanhos recebem a ordem por ordem de chegada: a ordem real revê-se à mão."""
    nomes = nomes or {}
    criados = {"prefixo": 0, "molde": 0, "malha": 0, "cor": 0, "tamanho": 0}
    for segmento, catalogo in (("xx", "prefixo"), ("molde", "molde"), ("malha", "malha"),
                               ("tamanho", "tamanho")):
        for codigo in sorted(frequencias.get(segmento, {})):
            if conn.execute(f"SELECT 1 FROM {catalogo} WHERE codigo = %s", (codigo,)).fetchone():  # noqa: S608
                continue
            ordem = None
            if catalogo == "tamanho":
                row = conn.execute("SELECT coalesce(max(ordem), 0) + 1 FROM tamanho").fetchone()
                ordem = int(row[0]) if row else 1
            adicionar_valor(conn, catalogo, codigo, nomes.get((catalogo, codigo), codigo), ordem=ordem)
            criados[catalogo] += 1
    cores = {c for par in frequencias.get("cor", {}) for c in (par[:2], par[2:])}
    for codigo in sorted(cores):
        if not conn.execute("SELECT 1 FROM cor WHERE codigo = %s", (codigo,)).fetchone():
            adicionar_valor(conn, "cor", codigo, nomes.get(("cor", codigo), codigo))
            criados["cor"] += 1
    return criados
