from __future__ import annotations

import psycopg
import pytest

from lacatoni_ops.platform.auditoria import registar

pytestmark = pytest.mark.db


def _utilizador(conn: psycopg.Connection) -> int:
    row = conn.execute(
        "INSERT INTO utilizador (email, nome) VALUES ('a@x.pt', 'Ana') RETURNING id"
    ).fetchone()
    assert row
    return int(row[0])


def test_audit_append_and_read(conn: psycopg.Connection) -> None:
    uid = _utilizador(conn)
    registar(conn, utilizador_id=uid, acao="flag.alterada", objeto_tipo="flag",
             objeto_id="sku.aprovacao_humana", dados={"para": False})
    registar(conn, utilizador_id=None, acao="job.falhado", objeto_tipo="job", objeto_id=7)
    assert conn.execute("SELECT count(*) FROM auditoria").fetchone() == (2,)


@pytest.mark.parametrize("sql", [
    "UPDATE auditoria SET acao = 'x'",
    "DELETE FROM auditoria",
    "TRUNCATE auditoria",
])
def test_audit_is_immutable_even_for_the_owner(conn: psycopg.Connection, sql: str) -> None:
    registar(conn, utilizador_id=None, acao="a", objeto_tipo="t", objeto_id=1)
    with pytest.raises(psycopg.errors.RaiseException, match="só de acréscimo"):
        conn.execute(sql)  # type: ignore[arg-type]


def test_app_role_cannot_alter_audit_and_does_not_own_tables(conn: psycopg.Connection) -> None:
    registar(conn, utilizador_id=None, acao="a", objeto_tipo="t", objeto_id=1)
    conn.execute("SET ROLE lacatoni_app")
    try:
        conn.execute("INSERT INTO auditoria (acao, objeto_tipo, objeto_id) VALUES ('b','t','2')")
        for sql in ("UPDATE auditoria SET acao='x'", "DELETE FROM auditoria",
                    "TRUNCATE auditoria", "DROP TABLE auditoria",
                    "ALTER TABLE auditoria DISABLE TRIGGER ALL"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(sql)  # type: ignore[arg-type]
    finally:
        conn.execute("RESET ROLE")
