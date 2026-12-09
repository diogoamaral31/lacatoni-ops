from __future__ import annotations

import hashlib
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "migrations"
_LOCK_KEY = 74_001_001  # advisory lock: só uma migração de cada vez


def _checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode()).hexdigest()


def migrate(conn: psycopg.Connection, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Aplica por ordem as migrations ainda não aplicadas. Devolve as que aplicou.

    Uma migration já aplicada que mudou de conteúdo é um erro (nunca se edita o passado:
    expand/contract, arquitetura 5.B).
    """
    applied_now: list[str] = []
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migration ("
            " nome text PRIMARY KEY, checksum text NOT NULL,"
            " aplicada_em timestamptz NOT NULL DEFAULT now())"
        )
        done = {r[0]: r[1] for r in conn.execute("SELECT nome, checksum FROM schema_migration")}
        for path in sorted(directory.glob("*.sql")):
            sql = path.read_text(encoding="utf-8")
            if path.name in done:
                if done[path.name] != _checksum(sql):
                    raise RuntimeError(f"Migration já aplicada foi alterada: {path.name}")
                continue
            conn.execute(sql)
            conn.execute(
                "INSERT INTO schema_migration (nome, checksum) VALUES (%s, %s)",
                (path.name, _checksum(sql)),
            )
            applied_now.append(path.name)
    return applied_now


if __name__ == "__main__":
    from lacatoni_ops.platform.db import database_url

    with psycopg.connect(database_url()) as c:
        for name in migrate(c):
            print("aplicada:", name)
