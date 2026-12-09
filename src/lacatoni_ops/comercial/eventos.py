from __future__ import annotations

from datetime import datetime
from typing import Any

import psycopg
from psycopg.types.json import Jsonb


def emitir_evento(
    conn: psycopg.Connection,
    *,
    tipo: str,
    chave: str,
    proposta_id: int | None = None,
    versao_id: int | None = None,
    de: str | None = None,
    para: str | None = None,
    autor: int | None = None,
    ocorrido_em: datetime | None = None,
    dados: dict[str, Any] | None = None,
) -> None:
    """Grava um facto imutável. Chamar SEMPRE dentro da transação do facto. Idempotente por
    (tipo, chave): repetir não duplica."""
    conn.execute(
        "INSERT INTO evento (tipo, chave, proposta_id, versao_id, de, para, autor, ocorrido_em,"
        " dados) VALUES (%s,%s,%s,%s,%s,%s,%s, coalesce(%s, now()), %s)"
        " ON CONFLICT (tipo, chave) DO NOTHING",
        (tipo, chave, proposta_id, versao_id, de, para, autor, ocorrido_em, Jsonb(dados or {})),
    )
