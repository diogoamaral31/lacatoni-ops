"""PE-603: a quota do LLM é contada no Postgres e vale para todos os processos (app, agente, worker)."""
from __future__ import annotations

import threading
from datetime import UTC, datetime

import psycopg
import pytest

from lacatoni_ops.interpretacao import PlanoGemini, QuotaDiariaEsgotada, QuotaPartilhada
from tests.conftest import TEST_URL

pytestmark = pytest.mark.db

# 10h00 de Lisboa: 02h00 no Pacífico, longe da meia-noite de lá (onde muda o dia da quota)
INICIO = datetime(2026, 12, 30, 10, 0, 5, tzinfo=UTC).timestamp()


class _Cheio(Exception):
    pass


class Relogio:
    def __init__(self, t: float = INICIO) -> None:
        self.t = t
        self.esperas: list[float] = []

    def agora(self) -> float:
        return self.t

    def dormir(self, s: float) -> None:
        self.esperas.append(s)
        self.t += s


def _cheio(_: float) -> None:
    raise _Cheio


def _quota(plano: PlanoGemini, relogio: Relogio | None = None, *, dormir: object = None) -> QuotaPartilhada:
    r = relogio or Relogio()
    assert TEST_URL
    return QuotaPartilhada(plano, modelo="m", url=TEST_URL, agora=r.agora,
                           dormir=dormir or r.dormir)  # type: ignore[arg-type]


def test_two_processes_never_pass_the_per_minute_limit(conn: psycopg.Connection) -> None:
    plano = PlanoGemini(15, 10_000_000, 500)
    feitos: list[int] = []
    trinco = threading.Lock()

    def processo() -> None:
        q = _quota(plano, dormir=_cheio)        # quem tivesse de esperar pelo minuto seguinte, para aqui
        for _ in range(20):
            try:
                q.pedir(100)
            except _Cheio:
                return
            with trinco:
                feitos.append(1)

    fios = [threading.Thread(target=processo) for _ in range(2)]
    [f.start() for f in fios]
    [f.join() for f in fios]
    assert len(feitos) == 15


def test_a_full_minute_waits_for_the_next_one(conn: psycopg.Connection) -> None:
    r = Relogio()
    q = _quota(PlanoGemini(1, 10_000_000, 500), r)
    q.pedir(100)
    q.pedir(100)
    assert len(r.esperas) == 1 and 54 < r.esperas[0] <= 60.5


def test_the_tokens_per_minute_also_count(conn: psycopg.Connection) -> None:
    r = Relogio()
    q = _quota(PlanoGemini(100, 1_000, 500), r)
    q.pedir(600)
    q.pedir(600)                                # 1 200 tokens no mesmo minuto: espera
    assert len(r.esperas) == 1


def test_the_daily_limit_is_shared(conn: psycopg.Connection) -> None:
    plano = PlanoGemini(100, 10_000_000, 3)
    a, b = _quota(plano), _quota(plano)
    a.pedir(10)
    b.pedir(10)
    a.pedir(10)
    for q in (a, b):
        with pytest.raises(QuotaDiariaEsgotada):
            q.pedir(10)


def test_exhausted_by_google_until_the_next_pacific_day(conn: psycopg.Connection) -> None:
    r = Relogio()
    q = _quota(PlanoGemini(100, 10_000_000, 500), r)
    q.acabou()                                  # a Google diz que acabou, qualquer que seja a nossa conta
    with pytest.raises(QuotaDiariaEsgotada):
        _quota(PlanoGemini(100, 10_000_000, 500), r).pedir(10)
    r.t += 24 * 3600
    q.pedir(10)


def test_the_reservation_survives_a_rollback(conn: psycopg.Connection) -> None:
    q = _quota(PlanoGemini(100, 10_000_000, 500))
    with pytest.raises(RuntimeError), conn.transaction():
        q.pedir(10)                                 # a chamada ao fornecedor foi feita: conta, mesmo que o job falhe
        raise RuntimeError("o job falhou depois da chamada")
    assert conn.execute("SELECT pedidos FROM llm_quota WHERE janela = 'dia'").fetchone() == (1,)
