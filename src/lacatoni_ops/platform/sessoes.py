"""PE-008: sessões no servidor. Guarda-se só o hash do testemunho: uma cópia da base não dá sessões."""
from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

import psycopg

from .auditoria import registar

DURACAO = timedelta(hours=10)


def _hash(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


def criar_sessao(conn: psycopg.Connection, utilizador_id: int) -> str:
    token = secrets.token_urlsafe(32)
    with conn.transaction():
        conn.execute("DELETE FROM sessao WHERE expira_em < now()")
        conn.execute("INSERT INTO sessao (token_hash, utilizador_id, expira_em) VALUES (%s, %s, now() + %s)",
                     (_hash(token), utilizador_id, DURACAO))
        registar(conn, utilizador_id=utilizador_id, acao="sessao_iniciada", objeto_tipo="utilizador",
                 objeto_id=utilizador_id)
    return token


def utilizador_da_sessao(conn: psycopg.Connection, token: str) -> int | None:
    row = conn.execute("SELECT utilizador_id FROM sessao WHERE token_hash = %s AND expira_em > now()",
                       (_hash(token),)).fetchone()
    return int(row[0]) if row else None


def terminar_sessao(conn: psycopg.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessao WHERE token_hash = %s", (_hash(token),))
