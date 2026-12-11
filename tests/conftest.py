from __future__ import annotations

import os
from collections.abc import Iterator

import psycopg
import pytest

from lacatoni_ops.platform.migrate import migrate

os.environ.setdefault("LACATONI_ENV", "test")      # sem isto a app trata o ambiente como produção (falha fechado)
TEST_URL = os.environ.get("LACATONI_TEST_DATABASE_URL")


@pytest.fixture
def conn() -> Iterator[psycopg.Connection]:
    """Base limpa por teste: recria o schema `public` e aplica as migrations."""
    if not TEST_URL:
        pytest.skip("LACATONI_TEST_DATABASE_URL não definida")
    c = psycopg.connect(TEST_URL, autocommit=True)
    c.execute("DROP SCHEMA public CASCADE")
    c.execute("CREATE SCHEMA public")
    migrate(c)
    yield c
    c.close()
