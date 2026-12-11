"""PE-126: alertas da fila de jobs."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from lacatoni_ops.platform.alertas import Gravidade, alertas_da_fila

pytestmark = pytest.mark.db


def test_stuck_queue_is_critical_and_healthy_queue_is_silent(conn: psycopg.Connection) -> None:
    agora = datetime.now(UTC)
    assert alertas_da_fila(conn, agora) == []
    conn.execute("INSERT INTO job (fila, disponivel_em) VALUES ('emails', %s)", (agora - timedelta(minutes=5),))
    assert alertas_da_fila(conn, agora) == []                                  # ainda dentro do prazo
    conn.execute("INSERT INTO job (fila, disponivel_em) VALUES ('emails', %s)", (agora - timedelta(minutes=30),))
    [a] = alertas_da_fila(conn, agora)
    assert a.codigo == "fila_parada" and a.gravidade == Gravidade.CRITICO and "emails" in a.mensagem


def test_expired_lease_and_failed_jobs_warn(conn: psycopg.Connection) -> None:
    agora = datetime.now(UTC)
    conn.execute("INSERT INTO job (fila, estado, lease_ate) VALUES ('q', 'a_correr', %s)", (agora - timedelta(minutes=1),))
    conn.execute("INSERT INTO job (fila, estado) VALUES ('q', 'falhado')")
    assert {a.codigo for a in alertas_da_fila(conn, agora)} == {"job_com_lease_expirado", "jobs_falhados"}
