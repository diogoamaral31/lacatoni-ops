from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import psycopg


@dataclass(frozen=True)
class ArtigoSage:
    codigo: str
    categoria: str  # MERC, MPRIMA, PACAB, OUTROS (igual à leitura de produção)


def importar_artigos(conn: psycopg.Connection, artigos: Iterable[ArtigoSage]) -> tuple[int, int]:
    """Espelho idempotente dos artigos do Sage. Ausentes ficam inativos, nunca apagados; uma leitura
    vazia é recusada. Devolve (criados, desativados)."""
    lidos = {a.codigo.strip(): a.categoria.strip() for a in artigos if a.codigo and a.codigo.strip()}
    if not lidos:
        raise ValueError("leitura do Sage vazia: não se desativa nada")
    with conn.transaction():
        antes = {r[0] for r in conn.execute("SELECT codigo FROM artigo_sage")}
        for codigo, categoria in lidos.items():
            conn.execute(
                "INSERT INTO artigo_sage (codigo, categoria) VALUES (%s, %s)"
                " ON CONFLICT (codigo) DO UPDATE SET categoria = EXCLUDED.categoria, ativo = true,"
                " visto_em = now()", (codigo, categoria))
        desativados = conn.execute(
            "UPDATE artigo_sage SET ativo = false WHERE ativo AND codigo <> ALL(%s)",
            (list(lidos),)).rowcount
    return len(lidos.keys() - antes), desativados


def codigo_existe_no_sage(conn: psycopg.Connection, codigo: str) -> bool:
    row = conn.execute("SELECT ativo FROM artigo_sage WHERE codigo = %s", (codigo,)).fetchone()
    return bool(row and row[0])


def skus_da_app_sem_artigo_sage(conn: psycopg.Connection) -> list[str]:
    """Diferença app vs Sage a assinalar: SKUs conhecidos pela app que o Sage não tem (ativos)."""
    return [r[0] for r in conn.execute(
        "SELECT s.codigo FROM sku s LEFT JOIN artigo_sage a ON a.codigo = s.codigo AND a.ativo"
        " WHERE a.codigo IS NULL ORDER BY s.codigo")]
