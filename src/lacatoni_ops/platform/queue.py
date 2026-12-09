from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.types.json import Jsonb


@dataclass(frozen=True)
class Job:
    id: int
    fila: str
    chave: str | None
    payload: dict[str, Any]
    tentativas: int


def enqueue(
    conn: psycopg.Connection,
    fila: str,
    payload: dict[str, Any] | None = None,
    *,
    chave: str | None = None,
) -> int | None:
    """Enfileira um job. Com `chave`, só existe um job ativo por (fila, chave): devolve None
    se já houver um pendente ou a correr."""
    row = conn.execute(
        "INSERT INTO job (fila, chave, payload) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING"
        " RETURNING id",
        (fila, chave, Jsonb(payload or {})),
    ).fetchone()
    return int(row[0]) if row else None


def claim(conn: psycopg.Connection, fila: str, *, lease_segundos: int = 60) -> Job | None:
    """Reserva o próximo job elegível com FOR UPDATE SKIP LOCKED (dois workers nunca o recebem
    em simultâneo). Recupera também jobs abandonados cujo lease expirou."""
    with conn.transaction():
        row = conn.execute(
            """
            UPDATE job SET estado = 'a_correr', tentativas = tentativas + 1,
                   lease_ate = now() + make_interval(secs => %(lease)s), atualizado_em = now()
            WHERE id = (
                SELECT id FROM job
                WHERE fila = %(fila)s
                  AND ((estado = 'pendente' AND disponivel_em <= now())
                       OR (estado = 'a_correr' AND lease_ate < now()))
                ORDER BY disponivel_em, id
                FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING id, fila, chave, payload, tentativas, max_tentativas
            """,
            {"fila": fila, "lease": lease_segundos},
        ).fetchone()
        if row is None:
            return None
        if row[4] > row[5]:  # excedeu as tentativas (job abandonado repetidamente)
            conn.execute(
                "UPDATE job SET estado = 'falhado', erro = 'tentativas esgotadas' WHERE id = %s",
                (row[0],),
            )
            return claim(conn, fila, lease_segundos=lease_segundos)
        return Job(id=row[0], fila=row[1], chave=row[2], payload=row[3], tentativas=row[4])


def complete(conn: psycopg.Connection, job_id: int) -> None:
    conn.execute(
        "UPDATE job SET estado = 'concluido', lease_ate = NULL, atualizado_em = now()"
        " WHERE id = %s AND estado = 'a_correr'",
        (job_id,),
    )


def fail(conn: psycopg.Connection, job_id: int, erro: str, *, retry_em_segundos: int = 30) -> None:
    """Falha com backoff exponencial; esgotadas as tentativas, fica `falhado` (dead-letter)."""
    conn.execute(
        """
        UPDATE job SET erro = %(erro)s, lease_ate = NULL, atualizado_em = now(),
               estado = CASE WHEN tentativas >= max_tentativas THEN 'falhado' ELSE 'pendente' END,
               disponivel_em = now() + make_interval(secs => %(base)s * power(2, tentativas - 1))
        WHERE id = %(id)s AND estado = 'a_correr'
        """,
        {"id": job_id, "erro": erro, "base": retry_em_segundos},
    )
