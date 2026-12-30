"""PE-126: os alertas chegam à administração como avisos na app, sem repetições."""
from __future__ import annotations

import sys
from collections import defaultdict, deque
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.comunicacao import (
    CanalPorPreferencia,
    avisar_alertas,
    enviar_pendentes,
    ler_inbox,
)
from lacatoni_ops.operacao import alertas_da_operacao
from lacatoni_ops.platform.alertas import Alerta, Gravidade
from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.platform.observabilidade import METRICAS
from lacatoni_ops.web.app import criar_app
from lacatoni_ops.worker.ciclo import ciclo
from tests.conftest import TEST_URL
from tests.helpers import novo_utilizador
from tests.integration.test_lote3 import armazem as armazem_local

pytestmark = pytest.mark.db

DIA = date(2026, 12, 16)


def _alerta(gravidade: Gravidade = Gravidade.AVISO, alvo: str = "emails") -> Alerta:
    return Alerta("fila_parada", gravidade, f"fila '{alvo}' parada", alvo)


def _avisos(conn: psycopg.Connection) -> list[tuple[str, str, str]]:
    return [(r[0], r[1], r[2]) for r in conn.execute(
        "SELECT destinatario_papel, assunto, corpo FROM notificacao WHERE tipo = 'alerta' ORDER BY id")]


def test_same_problem_is_announced_once_a_day(conn: psycopg.Connection) -> None:
    assert avisar_alertas(conn, [_alerta()], dia=DIA) == 1
    assert avisar_alertas(conn, [_alerta()], dia=DIA) == 0
    assert avisar_alertas(conn, [_alerta()], dia=DIA + timedelta(days=1)) == 1
    [(papel, assunto, corpo), _] = _avisos(conn)
    assert (papel, assunto, corpo) == ("administracao", "Aviso: fila 'emails' parada", "fila 'emails' parada")


def test_worsening_and_a_second_target_are_announced_again(conn: psycopg.Connection) -> None:
    assert avisar_alertas(conn, [_alerta()], dia=DIA) == 1
    assert avisar_alertas(conn, [_alerta(Gravidade.CRITICO)], dia=DIA) == 1
    assert avisar_alertas(conn, [_alerta(Gravidade.CRITICO, "pdf")], dia=DIA) == 1
    assert _avisos(conn)[1][1].startswith("Alerta crítico: ")


def test_undeliverable_alerts_do_not_raise_more_alerts(conn: psycopg.Connection) -> None:
    """Sem ninguém na administração o aviso falha; isso não pode gerar alertas sobre os próprios avisos."""
    avisar_alertas(conn, [_alerta()], dia=DIA)
    for _ in range(6):
        enviar_pendentes(conn, CanalPorPreferencia(conn))
    conn.execute("UPDATE notificacao SET criada_em = now() - interval '1 hour',"
                 " proxima_tentativa_em = now() - interval '1 hour'")
    assert alertas_da_operacao(conn, expiram={}) == []
    conn.execute("UPDATE notificacao SET tentativas = 1")
    assert alertas_da_operacao(conn, expiram={}) == []


def test_worker_delivers_alerts_to_the_administration_only(conn: psycopg.Connection, tmp_path: Path) -> None:
    admin, ana = novo_utilizador(conn, Papel.ADMINISTRACAO), novo_utilizador(conn, Papel.COMERCIAL)
    conn.execute("INSERT INTO job (fila, disponivel_em) VALUES ('emails', %s)",
                 (datetime.now(UTC) - timedelta(minutes=30),))
    armazem = armazem_local(tmp_path)
    r = ciclo(conn, canal=CanalPorPreferencia(conn), armazem=armazem, expiram={"graph": date(2020, 1, 1)})
    assert r is not None and r.erros == [] and r.alertas == 2
    textos = " | ".join(i.corpo for i in ler_inbox(conn, admin.id))
    assert "fila 'emails'" in textos and "'graph'" in textos
    assert ler_inbox(conn, ana.id) == []
    r = ciclo(conn, canal=CanalPorPreferencia(conn), armazem=armazem, expiram={"graph": date(2020, 1, 1)})
    assert r is not None and r.alertas == 0 and len(ler_inbox(conn, admin.id)) == 2


def test_application_errors_are_announced_by_the_web_process(conn: psycopg.Connection, tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """Os 5xx só existem na memória da web: é ela que cria o aviso."""
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setattr(METRICAS, "_recentes", defaultdict(deque))
    monkeypatch.setattr(sys.modules["lacatoni_ops.web.app"], "MIGRATIONS_DIR", tmp_path)      # /readyz passa a dar 503
    cliente = TestClient(criar_app())
    for _ in range(4):
        assert cliente.get("/readyz").status_code == 503
    assert _avisos(conn) == []
    for _ in range(3):
        cliente.get("/readyz")
    [(papel, assunto, _corpo)] = _avisos(conn)
    assert papel == "administracao" and "5xx" in assunto


def test_a_dead_database_does_not_break_the_error_response(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LACATONI_DATABASE_URL", "postgresql://x:y@127.0.0.1:1/z")
    monkeypatch.setattr(METRICAS, "_recentes", defaultdict(deque))
    monkeypatch.setattr(sys.modules["lacatoni_ops.web.app"], "MIGRATIONS_DIR", tmp_path)
    cliente = TestClient(criar_app())
    for _ in range(6):
        assert cliente.get("/readyz").status_code == 503


def test_a_stopped_worker_is_noticed(conn: psycopg.Connection, tmp_path: Path) -> None:
    """Sem isto, um worker que nunca arrancou só se notava quando houvesse avisos por entregar."""
    def codigos() -> list[str]:
        return [a.codigo for a in alertas_da_operacao(conn, expiram={})]
    assert "worker_parado" not in codigos()
    conn.execute("UPDATE worker_batimento SET em = now() - interval '16 minutes'")
    assert "worker_parado" in codigos()
    ciclo(conn, canal=CanalPorPreferencia(conn), armazem=armazem_local(tmp_path))
    assert "worker_parado" not in codigos()
