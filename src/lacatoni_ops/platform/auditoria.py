from __future__ import annotations

from typing import Any

import psycopg
from psycopg.types.json import Jsonb


def registar(
    conn: psycopg.Connection,
    *,
    utilizador_id: int | None,
    acao: str,
    objeto_tipo: str,
    objeto_id: str | int,
    dados: dict[str, Any] | None = None,
) -> int:
    """Acrescenta um registo na mesma transação do facto. `utilizador_id=None` = sistema."""
    row = conn.execute(
        "INSERT INTO auditoria (utilizador_id, acao, objeto_tipo, objeto_id, dados)"
        " VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (utilizador_id, acao, objeto_tipo, str(objeto_id), Jsonb(dados or {})),
    ).fetchone()
    if row is None:
        raise RuntimeError("falha ao registar auditoria")
    return int(row[0])
