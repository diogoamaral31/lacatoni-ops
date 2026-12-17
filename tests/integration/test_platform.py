from __future__ import annotations

import psycopg
import pytest

from lacatoni_ops.platform import flags
from lacatoni_ops.platform.migrate import migrate
from tests.conftest import TEST_URL

pytestmark = pytest.mark.db


def test_migrations_apply_on_empty_db_and_are_idempotent(conn: psycopg.Connection) -> None:
    assert migrate(conn) == []  # a fixture já aplicou tudo


def test_changed_applied_migration_is_rejected(conn: psycopg.Connection, tmp_path) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "0001_x.sql").write_text("SELECT 1;")
    conn.execute("DROP SCHEMA public CASCADE")
    conn.execute("CREATE SCHEMA public")
    assert migrate(conn, tmp_path) == ["0001_x.sql"]
    (tmp_path / "0001_x.sql").write_text("SELECT 2;")
    with pytest.raises(RuntimeError, match="alterada"):
        migrate(conn, tmp_path)


def test_sku_flag_is_on_by_default_and_change_is_audited(conn: psycopg.Connection) -> None:
    assert flags.is_enabled(conn, "sku.aprovacao_humana") is True
    flags.set_flag(conn, "sku.aprovacao_humana", False, autor="ana")
    assert flags.is_enabled(conn, "sku.aprovacao_humana") is False
    assert conn.execute("SELECT atualizado_por FROM feature_flag WHERE nome = 'sku.aprovacao_humana'"
                        ).fetchone() == ("ana",)
    assert flags.is_enabled(conn, "sage.escrita") is False                     # a escrita no Sage nasce desligada
    with pytest.raises(KeyError):
        flags.is_enabled(conn, "nao.existe")
    with pytest.raises(ValueError):
        flags.set_flag(conn, "sku.aprovacao_humana", True, autor="")
    assert TEST_URL
