from __future__ import annotations

import os
from collections import defaultdict, deque
from collections.abc import Iterator

import psycopg
import pytest

from lacatoni_ops.platform.migrate import migrate
from lacatoni_ops.platform.observabilidade import METRICAS

os.environ.setdefault("LACATONI_ENV", "test")      # sem isto a app trata o ambiente como produção (falha fechado)
TEST_URL = os.environ.get("LACATONI_TEST_DATABASE_URL")


@pytest.fixture(autouse=True)
def _janela_de_erros_limpa(monkeypatch: pytest.MonkeyPatch) -> None:
    """Os 5xx contam-se na memória do processo e o alerta dispara aos 5: cada teste começa sem os do anterior."""
    monkeypatch.setattr(METRICAS, "_recentes", defaultdict(deque))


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
