"""PE-604: o consumidor genérico da fila. O passo lê e chama o que for lento sem transação aberta; o efeito e o
`complete` gravam-se juntos, e um lease perdido desfaz o efeito."""
from __future__ import annotations

import threading

import psycopg
import pytest
from psycopg.pq import TransactionStatus

from lacatoni_ops.platform import queue
from lacatoni_ops.platform.consumidor import Adiar, Efeito, consumir, processar_um
from tests.conftest import TEST_URL

pytestmark = pytest.mark.db


def _estado(conn: psycopg.Connection, fila: str = "a") -> tuple[object, ...] | None:
    return conn.execute("SELECT estado, tentativas, erro, disponivel_em > now() FROM job WHERE fila = %s", (fila,)).fetchone()


def _enfileira_em_b(c: psycopg.Connection) -> None:
    queue.enqueue(c, "b", {"de": "a"})


def test_the_effect_and_the_completion_are_saved_together(conn: psycopg.Connection) -> None:
    queue.enqueue(conn, "a")
    assert processar_um(conn, "a", lambda c, job: _enfileira_em_b) is True
    assert _estado(conn)[:2] == ("concluido", 1)  # type: ignore[index]
    assert conn.execute("SELECT count(*) FROM job WHERE fila = 'b'").fetchone() == (1,)
    assert processar_um(conn, "a", lambda c, job: None) is False          # fila vazia


def test_no_transaction_is_open_during_the_step(conn: psycopg.Connection) -> None:
    queue.enqueue(conn, "a")
    vistos: list[TransactionStatus] = []

    def passo(c: psycopg.Connection, job: queue.Job) -> Efeito | None:
        vistos.append(c.info.transaction_status)           # aqui é que se chama o LLM
        return None

    processar_um(conn, "a", passo)
    assert vistos == [TransactionStatus.IDLE]


def test_a_lost_lease_undoes_the_effect(conn: psycopg.Connection) -> None:
    queue.enqueue(conn, "a")
    assert TEST_URL

    def lento(c: psycopg.Connection, job: queue.Job) -> Efeito | None:
        with psycopg.connect(TEST_URL, autocommit=True) as outro:   # o lease expirou: outro worker apanhou o job
            assert queue.claim(outro, "a") is not None
        return _enfileira_em_b

    processar_um(conn, "a", lento, lease_segundos=0)
    assert conn.execute("SELECT count(*) FROM job WHERE fila = 'b'").fetchone() == (0,)
    assert _estado(conn)[:2] == ("a_correr", 2)  # type: ignore[index]   # continua com o outro worker


def test_a_transient_error_postpones_without_spending_an_attempt(conn: psycopg.Connection) -> None:
    queue.enqueue(conn, "a")

    def quota(c: psycopg.Connection, job: queue.Job) -> Efeito | None:
        raise Adiar("quota do LLM esgotada", segundos=3600)

    processar_um(conn, "a", quota)
    assert _estado(conn) == ("pendente", 0, "quota do LLM esgotada", True)


def test_an_error_fails_with_backoff_and_then_dead_letters(conn: psycopg.Connection) -> None:
    conn.execute("INSERT INTO job (fila, max_tentativas) VALUES ('a', 2)")

    def partido(c: psycopg.Connection, job: queue.Job) -> Efeito | None:
        raise ValueError("dados de um cliente que não podem ir para a tabela job")

    processar_um(conn, "a", partido)
    assert _estado(conn) == ("pendente", 1, "ValueError", True)       # só o tipo: a mensagem pode ter dados pessoais
    conn.execute("UPDATE job SET disponivel_em = now()")
    processar_um(conn, "a", partido)
    assert _estado(conn)[:3] == ("falhado", 2, "ValueError")  # type: ignore[index]


def test_an_error_in_the_effect_also_fails_the_job(conn: psycopg.Connection) -> None:
    queue.enqueue(conn, "a")

    def efeito_partido(c: psycopg.Connection) -> None:
        queue.enqueue(c, "b")
        raise KeyError("x")

    processar_um(conn, "a", lambda c, job: efeito_partido)
    assert _estado(conn)[:3] == ("pendente", 1, "KeyError")  # type: ignore[index]
    assert conn.execute("SELECT count(*) FROM job WHERE fila = 'b'").fetchone() == (0,)


def test_it_stops_on_a_signal_without_losing_a_job(conn: psycopg.Connection) -> None:
    queue.enqueue(conn, "a", {"n": 1})
    queue.enqueue(conn, "a", {"n": 2})
    parar = threading.Event()
    feitos: list[int] = []

    def passo(c: psycopg.Connection, job: queue.Job) -> Efeito | None:
        feitos.append(job.payload["n"])
        parar.set()                                     # o sinal chega a meio do primeiro job
        return None

    assert TEST_URL
    consumir(TEST_URL, {"a": passo}, parar, intervalo=0.01)
    assert feitos == [1]
    assert [r[0] for r in conn.execute("SELECT estado FROM job ORDER BY id")] == ["concluido", "pendente"]


def test_it_needs_a_connection_without_an_open_transaction(conn: psycopg.Connection) -> None:
    queue.enqueue(conn, "a")
    with conn.transaction(), pytest.raises(RuntimeError, match="autocommit"):
        processar_um(conn, "a", lambda c, job: None)


def test_the_periodic_task_runs_between_rounds_and_its_jobs_are_taken(conn: psycopg.Connection) -> None:
    """O agente semeia os pedidos entre voltas: o que a tarefa enfileira é apanhado na mesma execução."""
    parar = threading.Event()
    voltas: list[int] = []

    def semeia(c: psycopg.Connection) -> None:
        voltas.append(1)
        if len(voltas) == 1:
            queue.enqueue(c, "a", {"n": 1})

    def passo(c: psycopg.Connection, job: queue.Job) -> Efeito | None:
        parar.set()
        return None

    assert TEST_URL
    consumir(TEST_URL, {"a": passo}, parar, intervalo=0.01, periodico=semeia)
    assert voltas and _estado(conn)[0] == "concluido"  # type: ignore[index]


def test_an_error_in_the_periodic_task_does_not_stop_the_queues(conn: psycopg.Connection) -> None:
    queue.enqueue(conn, "a")
    parar = threading.Event()

    def avaria(c: psycopg.Connection) -> None:
        raise ValueError("avaria")

    def passo(c: psycopg.Connection, job: queue.Job) -> Efeito | None:
        parar.set()
        return None

    assert TEST_URL
    consumir(TEST_URL, {"a": passo}, parar, intervalo=0.01, periodico=avaria)
    assert _estado(conn)[0] == "concluido"  # type: ignore[index]
