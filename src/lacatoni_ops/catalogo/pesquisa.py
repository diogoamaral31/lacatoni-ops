# ruff: noqa: S608  (os fragmentos de SQL são fixos; os valores vão sempre por parâmetros)
"""Pesquisa de artigos e pedido de artigo novo (PE-109, C13).

Antes de pedir uma maquete procura-se no catálogo: por omissão reutiliza-se o SKU existente (Q4).
Um pedido de artigo novo exige uma pesquisa registada e, havendo candidatos, o motivo de não
reutilizar."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import psycopg
from psycopg.types.json import Jsonb

LIMITE_MAX = 200


class MotivoEmFalta(ValueError):
    pass


@dataclass(frozen=True)
class Candidato:
    codigo: str
    categoria: str
    origem: str   # 'sage' ou 'app' (SKU ainda não visto no Sage)


@dataclass(frozen=True)
class PesquisaRegistada:
    id: int
    candidatos: int
    resultados: tuple[Candidato, ...]


def _like(texto: str) -> str:
    return "%" + texto.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def pesquisar_artigos(conn: psycopg.Connection, *, molde: str | None = None, malha: str | None = None,
                      cor: str | None = None, prefixos: Sequence[str] | None = None,
                      texto: str | None = None, limite: int = 50) -> tuple[int, list[Candidato]]:
    """Devolve (total de candidatos, primeiros `limite`). Critérios por segmento do código
    (molde, malha, cor, prefixos XX do cliente) e texto livre sobre o código."""
    cond: list[str] = ["length(codigo) = 15"]
    args: list[object] = []
    if molde:
        cond.append("substr(codigo, 5, 3) = %s")
        args.append(molde)
    if malha:
        cond.append("substr(codigo, 8, 2) = %s")
        args.append(malha)
    if cor:
        cond.append("(substr(codigo, 10, 2) = %s OR substr(codigo, 12, 2) = %s)")
        args += [cor, cor]
    if prefixos is not None:
        cond.append("substr(codigo, 3, 2) = ANY(%s)")
        args.append(list(prefixos))
    if texto:
        cond.append("codigo ILIKE %s")
        args.append(_like(texto.strip()))
    where = " AND ".join(cond)
    limite = max(1, min(limite, LIMITE_MAX))
    sql = (
        f"WITH todos AS (SELECT codigo, categoria, 'sage' AS origem FROM artigo_sage WHERE ativo"
        f" UNION ALL SELECT s.codigo, 'PACAB', 'app' FROM sku s"
        f" WHERE NOT EXISTS (SELECT 1 FROM artigo_sage a WHERE a.codigo = s.codigo AND a.ativo)),"
        f" f AS (SELECT * FROM todos WHERE {where})"
        f" SELECT codigo, categoria, origem, count(*) OVER () FROM f ORDER BY codigo LIMIT %s")
    rows = conn.execute(sql, [*args, limite]).fetchall()
    return (int(rows[0][3]) if rows else 0), [Candidato(r[0], r[1], r[2]) for r in rows]


def pesquisar_e_registar(conn: psycopg.Connection, *, utilizador_id: int, limite: int = 50,
                         **criterios: object) -> PesquisaRegistada:
    """A pesquisa fica registada (quem, quando, critérios, n.º de candidatos): é a pré-condição do
    pedido de artigo novo."""
    with conn.transaction():
        total, cands = pesquisar_artigos(conn, limite=limite, **criterios)  # type: ignore[arg-type]
        row = conn.execute(
            "INSERT INTO pesquisa_artigo (criterios, candidatos, executada_por) VALUES (%s, %s, %s)"
            " RETURNING id", (Jsonb({k: v for k, v in criterios.items() if v}), total, utilizador_id)
        ).fetchone()
        if row is None:
            raise RuntimeError("falha ao registar pesquisa")
        return PesquisaRegistada(int(row[0]), total, tuple(cands))


def criar_pedido_artigo(conn: psycopg.Connection, *, pesquisa_id: int, descricao: str,
                        criado_por: int, molde: str | None = None, malha: str | None = None,
                        cores: Sequence[str] = (), motivo_nao_reutilizar: str | None = None) -> int:
    """Rascunho de artigo novo. Sem SKU: o SKU só nasce na aprovação (ADR-24)."""
    if not descricao.strip():
        raise ValueError("descrição obrigatória")
    row = conn.execute("SELECT candidatos FROM pesquisa_artigo WHERE id = %s", (pesquisa_id,)).fetchone()
    if row is None:
        raise LookupError(f"pesquisa {pesquisa_id} não existe: pesquise antes de pedir um artigo novo")
    if row[0] > 0 and not (motivo_nao_reutilizar or "").strip():
        raise MotivoEmFalta(f"a pesquisa encontrou {row[0]} candidato(s): indique o motivo de não reutilizar")
    with conn.transaction():
        ids: dict[str, int | None] = {"molde": None, "malha": None}
        for tabela, codigo in (("molde", molde), ("malha", malha)):
            if codigo is None:
                continue
            r = conn.execute(f"SELECT id FROM {tabela} WHERE codigo = %s AND ativo", (codigo,)).fetchone()
            if r is None:
                raise ValueError(f"{tabela} inexistente ou inativo: {codigo}")
            ids[tabela] = int(r[0])
        for c in cores:
            if conn.execute("SELECT 1 FROM cor WHERE codigo = %s AND ativo", (c,)).fetchone() is None:
                raise ValueError(f"cor inexistente ou inativa: {c}")
        novo = conn.execute(
            "INSERT INTO pedido_artigo (descricao, pesquisa_id, molde_id, malha_id, cores,"
            " motivo_nao_reutilizar, criado_por) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (descricao.strip(), pesquisa_id, ids["molde"], ids["malha"], list(cores),
             (motivo_nao_reutilizar or "").strip() or None, criado_por)).fetchone()
        if novo is None:
            raise RuntimeError("falha ao criar pedido")
        return int(novo[0])
