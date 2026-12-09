from __future__ import annotations

from typing import Any

import pytest

from lacatoni_ops.sage import LeitorSQL, SageError, assert_read_only
from lacatoni_ops.sage.leitura import ARTIGOS_SQL, CLIENTES_SQL


@pytest.mark.parametrize("sql", ["SELECT 1", "  select * from dbo.ARTIGOS;", "WITH x AS (SELECT 1) SELECT * FROM x",
                                 "-- c\nSELECT 1 /* x */", ARTIGOS_SQL, CLIENTES_SQL])
def test_read_only_accepts_select(sql: str) -> None:
    assert_read_only(sql)


@pytest.mark.parametrize("sql", ["UPDATE dbo.ARTIGOS SET X=1", "DELETE FROM dbo.ARTIGOS", "SELECT 1; DROP TABLE x",
                                 "EXEC sp_who", "INSERT INTO t VALUES (1)", "SELECT * INTO nova FROM dbo.ARTIGOS",
                                 "", "GRANT SELECT ON x TO y", "TRUNCATE TABLE x"])
def test_read_only_rejects_everything_else(sql: str) -> None:
    with pytest.raises(SageError):
        assert_read_only(sql)


class FakeConn:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows, self.fechada, self.sql = rows, False, ""

    def cursor(self) -> FakeConn:
        return self

    def execute(self, sql: str) -> None:
        self.sql = sql

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows

    def close(self) -> None:
        self.fechada = True


def test_reader_maps_rows_and_always_closes_the_connection() -> None:
    c = FakeConn([(" 26LC012COAZBRXL ", 3), ("MERC001", 1), ("X", None), ("", 3), (None, 3)])
    artigos = LeitorSQL(lambda: c).artigos()
    assert [(a.codigo, a.categoria) for a in artigos] == [
        ("26LC012COAZBRXL", "PACAB"), ("MERC001", "MERC"), ("X", "OUTROS")]
    assert c.fechada and c.sql == ARTIGOS_SQL
    c2 = FakeConn([("C1", "Clube A"), ("C2", None)])
    assert [(x.codigo, x.nome) for x in LeitorSQL(lambda: c2).clientes()] == [("C1", "Clube A"), ("C2", "")]


def test_reader_closes_connection_even_on_error() -> None:
    class Boom(FakeConn):
        def execute(self, sql: str) -> None:
            raise RuntimeError("rede")

    c = Boom([])
    with pytest.raises(RuntimeError):
        LeitorSQL(lambda: c).artigos()
    assert c.fechada
