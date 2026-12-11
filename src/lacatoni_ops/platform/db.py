from __future__ import annotations

import psycopg
from psycopg.rows import dict_row

from .segredos import ler_segredo


def database_url() -> str:
    url = ler_segredo("LACATONI_DATABASE_URL")
    if not url:
        raise RuntimeError("LACATONI_DATABASE_URL não definida (ver .env.example)")
    return url


def connect(url: str | None = None) -> psycopg.Connection[dict[str, object]]:
    """Liga à base de dados. As transações são curtas; nunca ficam abertas durante I/O externo."""
    return psycopg.connect(url or database_url(), row_factory=dict_row)
