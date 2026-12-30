"""Fila de jobs em Postgres (ADR-23) com `FOR UPDATE SKIP LOCKED`.

Cada `claim` gera um `dono`. `complete`, `fail`, `renovar` e `adiar` só mexem no job se o dono ainda for o mesmo,
e devolvem `False` caso contrário: um worker que perdeu o lease (por exemplo, numa chamada lenta ao LLM) não desfaz
o trabalho de quem o apanhou a seguir (PE-601)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb


@dataclass(frozen=True)
class Job:
    id: int
    fila: str
    chave: str | None
    payload: dict[str, Any]
    tentativas: int
    dono: UUID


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


def _esgotar_abandonados(conn: psycopg.Connection, fila: str) -> None:
    """Jobs abandonados (lease expirado) que já gastaram as tentativas vão para dead-letter de uma vez."""
    conn.execute(
        """
        UPDATE job SET estado = 'falhado', erro = 'tentativas esgotadas', lease_ate = NULL, dono = NULL,
               atualizado_em = now()
        WHERE id IN (
            SELECT id FROM job
            WHERE fila = %s AND estado = 'a_correr' AND lease_ate < now() AND tentativas >= max_tentativas
            FOR UPDATE SKIP LOCKED)
        """,
        (fila,),
    )


def claim(conn: psycopg.Connection, fila: str, *, lease_segundos: int = 60) -> Job | None:
    """Reserva o próximo job elegível com FOR UPDATE SKIP LOCKED (dois workers nunca o recebem
    em simultâneo). Recupera também jobs abandonados cujo lease expirou. O lease escolhe-se por fila:
    tem de ser maior do que o passo mais lento (uma chamada ao LLM, por exemplo)."""
    _esgotar_abandonados(conn, fila)
    while True:  # um ciclo, não recursão: muitos jobs esgotados não rebentam a pilha
        with conn.transaction():
            row = conn.execute(
                """
                UPDATE job SET estado = 'a_correr', tentativas = tentativas + 1, dono = gen_random_uuid(),
                       lease_ate = now() + make_interval(secs => %(lease)s), atualizado_em = now()
                WHERE id = (
                    SELECT id FROM job
                    WHERE fila = %(fila)s
                      AND ((estado = 'pendente' AND disponivel_em <= now())
                           OR (estado = 'a_correr' AND lease_ate < now()))
                    ORDER BY disponivel_em, id
                    FOR UPDATE SKIP LOCKED LIMIT 1)
                RETURNING id, fila, chave, payload, tentativas, max_tentativas, dono
                """,
                {"fila": fila, "lease": lease_segundos},
            ).fetchone()
            if row is None:
                return None
            if row[4] <= row[5]:
                return Job(id=row[0], fila=row[1], chave=row[2], payload=row[3], tentativas=row[4], dono=row[6])
            # O lease expirou entre a limpeza e esta reserva e o job já não tem tentativas: dead-letter.
            conn.execute(
                "UPDATE job SET estado = 'falhado', erro = 'tentativas esgotadas', lease_ate = NULL, dono = NULL"
                " WHERE id = %s",
                (row[0],),
            )


def complete(conn: psycopg.Connection, job: Job) -> bool:
    """Conclui o job. `False` se o lease já não é deste worker: quem chama deve desfazer o efeito."""
    cur = conn.execute(
        "UPDATE job SET estado = 'concluido', lease_ate = NULL, dono = NULL, atualizado_em = now()"
        " WHERE id = %s AND dono = %s AND estado = 'a_correr'",
        (job.id, job.dono),
    )
    return cur.rowcount == 1


def fail(conn: psycopg.Connection, job: Job, erro: str, *, retry_em_segundos: int = 30) -> bool:
    """Falha com backoff exponencial; esgotadas as tentativas, fica `falhado` (dead-letter).
    `False` se o lease já não é deste worker."""
    cur = conn.execute(
        """
        UPDATE job SET erro = %(erro)s, lease_ate = NULL, dono = NULL, atualizado_em = now(),
               estado = CASE WHEN tentativas >= max_tentativas THEN 'falhado' ELSE 'pendente' END,
               disponivel_em = now() + make_interval(secs => %(base)s * power(2, tentativas - 1))
        WHERE id = %(id)s AND dono = %(dono)s AND estado = 'a_correr'
        """,
        {"id": job.id, "dono": job.dono, "erro": erro, "base": retry_em_segundos},
    )
    return cur.rowcount == 1


def renovar(conn: psycopg.Connection, job: Job, *, lease_segundos: int) -> bool:
    """Prolonga o lease de um passo longo. `False` se o lease já não é deste worker: deve parar."""
    cur = conn.execute(
        "UPDATE job SET lease_ate = now() + make_interval(secs => %s), atualizado_em = now()"
        " WHERE id = %s AND dono = %s AND estado = 'a_correr'",
        (lease_segundos, job.id, job.dono),
    )
    return cur.rowcount == 1


def adiar(conn: psycopg.Connection, job: Job, *, segundos: float, motivo: str) -> bool:
    """Devolve o job à fila para daqui a `segundos`, **sem gastar tentativa**: serve para esperas que não são
    falhas do job (quota do LLM esgotada, 429). `False` se o lease já não é deste worker."""
    cur = conn.execute(
        """
        UPDATE job SET estado = 'pendente', tentativas = greatest(tentativas - 1, 0), erro = %(motivo)s,
               lease_ate = NULL, dono = NULL, atualizado_em = now(),
               disponivel_em = now() + make_interval(secs => %(segundos)s)
        WHERE id = %(id)s AND dono = %(dono)s AND estado = 'a_correr'
        """,
        {"id": job.id, "dono": job.dono, "motivo": motivo, "segundos": segundos},
    )
    return cur.rowcount == 1
