"""PE-308: que tamanhos existem em cada molde, e que variantes um artigo já tem."""
from __future__ import annotations

from collections.abc import Iterable

import psycopg

from lacatoni_ops.platform import auditoria
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir


def tamanhos_do_molde(conn: psycopg.Connection, molde: str) -> set[str]:
    """Vazio = o molde não está configurado e não restringe."""
    return {str(r[0]) for r in conn.execute(
        "SELECT t.codigo FROM molde_tamanho mt JOIN molde m ON m.id = mt.molde_id JOIN tamanho t ON t.id ="
        " mt.tamanho_id WHERE m.codigo = %s", (molde,))}


def definir_tamanhos_do_molde(conn: psycopg.Connection, *, autor: Utilizador, molde: str,
                              tamanhos: Iterable[str]) -> None:
    exigir(autor, Acao.GERIR_CATALOGOS)
    codigos = sorted({t.strip().upper() for t in tamanhos})
    with conn.transaction():
        m = conn.execute("SELECT id FROM molde WHERE codigo = %s FOR UPDATE", (molde,)).fetchone()
        if m is None:
            raise ValueError(f"molde inexistente: {molde}")
        ids = conn.execute("SELECT id FROM tamanho WHERE codigo = ANY(%s)", (codigos,)).fetchall()
        if len(ids) != len(codigos):
            raise ValueError("há tamanhos que não existem no catálogo")
        antes = sorted(tamanhos_do_molde(conn, molde))
        conn.execute("DELETE FROM molde_tamanho WHERE molde_id = %s", (m[0],))
        for (tid,) in ids:
            conn.execute("INSERT INTO molde_tamanho VALUES (%s, %s)", (m[0], tid))
        auditoria.registar(conn, utilizador_id=autor.id, acao="tamanhos_do_molde", objeto_tipo="molde",
                           objeto_id=molde, dados={"antes": antes, "depois": codigos})


def codigos_dos_skus(conn: psycopg.Connection, ids: Iterable[int]) -> dict[int, str]:
    return {int(r[0]): str(r[1])
            for r in conn.execute("SELECT id, codigo FROM sku WHERE id = ANY(%s)", (list(ids),))}


def variantes_do_artigo(conn: psycopg.Connection, artigo: str) -> set[str]:
    """`artigo` = XX + molde + malha (posições 3 a 9 do código). Devolve as variantes `CCCCTT` que já
    existem, no Sage ou na app, de qualquer ano: um artigo repetido reutiliza o SKU (Q4)."""
    return {str(r[0]) for r in conn.execute(
        "SELECT substr(codigo, 10) FROM artigo_sage WHERE ativo AND length(codigo) = 15 AND substr(codigo, 3, 7) = %s"
        " UNION SELECT substr(codigo, 10) FROM sku WHERE substr(codigo, 3, 7) = %s", (artigo, artigo))}


def codigo_da_variante(conn: psycopg.Connection, artigo: str, variante: str) -> str | None:
    """O código existente (o do ano mais recente) para um artigo (XX+molde+malha) e uma variante CCCCTT."""
    row = conn.execute(
        "SELECT codigo FROM (SELECT codigo FROM artigo_sage WHERE ativo AND length(codigo) = 15 UNION"
        " SELECT codigo FROM sku) c WHERE substr(codigo, 3, 7) = %s AND substr(codigo, 10) = %s"
        " ORDER BY codigo DESC LIMIT 1", (artigo, variante)).fetchone()
    return str(row[0]) if row else None
