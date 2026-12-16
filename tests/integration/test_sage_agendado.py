"""PE-122: a sincronização agendada não se sobrepõe e avisa quando pára."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from lacatoni_ops.operacao import alertas_da_operacao
from lacatoni_ops.platform.alertas import Alerta
from lacatoni_ops.sage import (
    SageError,
    alertas_do_sage,
    sincronizar_artigos,
    sincronizar_clientes,
)
from lacatoni_ops.sage.__main__ import correr
from tests.conftest import TEST_URL
from tests.integration.test_clientes_catalogos_sync import _LeitorFixo

pytestmark = pytest.mark.db

T0 = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)


class _SemLigacao(_LeitorFixo):
    def artigos(self):  # type: ignore[no-untyped-def]
        raise SageError("não foi possível ligar ao Sage (OperationalError)")


def _codigos(alertas: list[Alerta]) -> list[tuple[str, str]]:
    return [(a.codigo, a.alvo) for a in alertas]


def test_a_run_is_skipped_while_another_is_still_going(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    conn.execute("SELECT pg_advisory_lock(122)")
    assert correr([], leitor=_LeitorFixo()) == 0
    assert "já há uma sincronização" in capsys.readouterr().out
    assert conn.execute("SELECT count(*) FROM sage_sync").fetchone() == (0,)
    conn.execute("SELECT pg_advisory_unlock(122)")
    assert correr([], leitor=_LeitorFixo()) == 0
    assert conn.execute("SELECT count(*) FROM sage_sync").fetchone() == (2,)


def test_nothing_is_said_before_the_first_sync(conn: psycopg.Connection) -> None:
    assert alertas_do_sage(conn, T0) == []


def test_alert_when_the_last_good_sync_is_too_old(conn: psycopg.Connection) -> None:
    sincronizar_artigos(conn, _LeitorFixo(), T0)
    sincronizar_clientes(conn, _LeitorFixo(), T0)
    assert alertas_do_sage(conn, T0 + timedelta(minutes=29)) == []
    alertas = alertas_do_sage(conn, T0 + timedelta(minutes=31))
    assert _codigos(alertas) == [("sage_desatualizado", "artigos"), ("sage_desatualizado", "clientes")]
    assert "há 31 min" in alertas[0].mensagem


def test_alert_when_every_attempt_has_failed(conn: psycopg.Connection) -> None:
    with pytest.raises(SageError):
        sincronizar_artigos(conn, _SemLigacao(), T0)
    with pytest.raises(SageError):
        sincronizar_artigos(conn, _SemLigacao(), T0 + timedelta(minutes=45))
    assert _codigos(alertas_do_sage(conn, T0 + timedelta(minutes=46))) == [("sage_desatualizado", "artigos")]


def test_stale_sync_reaches_the_operation_alerts(conn: psycopg.Connection) -> None:
    sincronizar_artigos(conn, _LeitorFixo(), datetime.now(UTC) - timedelta(hours=26))
    [a] = alertas_da_operacao(conn, expiram={})
    assert a.codigo == "sage_desatualizado" and "há 26 h" in a.mensagem
