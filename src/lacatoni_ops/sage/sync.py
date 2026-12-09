"""Sincronização contínua de artigos e clientes do Sage (PE-122): só leitura, idempotente.

O módulo `sage` orquestra; quem escreve nas tabelas é `catalogo` e `comercial` (um módulo nunca
escreve em tabelas de outro)."""
from __future__ import annotations

from datetime import UTC, datetime

import psycopg

from lacatoni_ops.catalogo import importar_artigos
from lacatoni_ops.comercial import importar_clientes

from .leitura import LeitorSage

LIMITE_ATRASO_MIN = 15.0


def _agora() -> datetime:
    return datetime.now(UTC)


def _executar(conn: psycopg.Connection, tipo: str, agora: datetime | None, trabalho) -> int:  # type: ignore[no-untyped-def]
    inicio = agora or _agora()
    row = conn.execute("INSERT INTO sage_sync (tipo, iniciada_em) VALUES (%s, %s) RETURNING id",
                       (tipo, inicio)).fetchone()
    if row is None:
        raise RuntimeError("falha ao registar sync")
    sid = int(row[0])
    try:
        lidos, criados, desativados = trabalho()
    except Exception as exc:
        conn.execute("UPDATE sage_sync SET erro = %s WHERE id = %s", (str(exc)[:500], sid))
        raise
    conn.execute("UPDATE sage_sync SET concluida_em = %s, lidos = %s, criados = %s, desativados = %s"
                 " WHERE id = %s", (agora or _agora(), lidos, criados, desativados, sid))
    return sid


def sincronizar_artigos(conn: psycopg.Connection, leitor: LeitorSage, agora: datetime | None = None) -> int:
    def trabalho() -> tuple[int, int, int]:
        artigos = leitor.artigos()
        criados, desativados = importar_artigos(conn, artigos)
        return len(artigos), criados, desativados
    return _executar(conn, "artigos", agora, trabalho)


def sincronizar_clientes(conn: psycopg.Connection, leitor: LeitorSage, agora: datetime | None = None) -> int:
    def trabalho() -> tuple[int, int, int]:
        clientes = leitor.clientes()
        r = importar_clientes(conn, clientes)
        return len(clientes), r.criados, r.desativados
    return _executar(conn, "clientes", agora, trabalho)


def atraso_minutos(conn: psycopg.Connection, tipo: str, agora: datetime | None = None) -> float | None:
    """Minutos desde a última sincronização concluída; None se nunca correu."""
    row = conn.execute("SELECT max(concluida_em) FROM sage_sync WHERE tipo = %s", (tipo,)).fetchone()
    if row is None or row[0] is None:
        return None
    ultima: datetime = row[0]
    return float(((agora or _agora()) - ultima).total_seconds() / 60)


def desatualizado(conn: psycopg.Connection, tipo: str, agora: datetime | None = None,
                  limite_min: float = LIMITE_ATRASO_MIN) -> bool:
    a = atraso_minutos(conn, tipo, agora)
    return a is None or a > limite_min
