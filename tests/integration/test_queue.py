from __future__ import annotations

import threading

import psycopg
import pytest

from lacatoni_ops.platform import queue
from tests.conftest import TEST_URL

pytestmark = pytest.mark.db


def test_enqueue_claim_complete(conn: psycopg.Connection) -> None:
    jid = queue.enqueue(conn, "ingestao", {"x": 1})
    job = queue.claim(conn, "ingestao")
    assert job is not None and job.id == jid and job.payload == {"x": 1}
    assert queue.claim(conn, "ingestao") is None  # já reservado
    queue.complete(conn, job)
    assert conn.execute("SELECT estado FROM job").fetchone() == ("concluido",)


def test_one_active_job_per_key(conn: psycopg.Connection) -> None:
    assert queue.enqueue(conn, "ingestao", chave="caixa-1") is not None
    assert queue.enqueue(conn, "ingestao", chave="caixa-1") is None
    assert queue.enqueue(conn, "ingestao", chave="caixa-2") is not None


def test_abandoned_job_returns_to_queue(conn: psycopg.Connection) -> None:
    queue.enqueue(conn, "llm")
    first = queue.claim(conn, "llm", lease_segundos=0)  # lease expira logo
    assert first is not None
    again = queue.claim(conn, "llm")
    assert again is not None and again.id == first.id and again.tentativas == 2


def test_failed_job_retries_then_dead_letters(conn: psycopg.Connection) -> None:
    conn.execute("INSERT INTO job (fila, max_tentativas) VALUES ('llm', 2)")
    for _ in range(2):
        job = queue.claim(conn, "llm")
        assert job is not None
        queue.fail(conn, job, "boom", retry_em_segundos=0)
    assert queue.claim(conn, "llm") is None
    assert conn.execute("SELECT estado, erro FROM job").fetchone() == ("falhado", "boom")


def test_two_workers_1000_jobs_none_executed_twice(conn: psycopg.Connection) -> None:
    conn.execute("INSERT INTO job (fila) SELECT 'bulk' FROM generate_series(1, 1000)")
    done: list[int] = []
    lock = threading.Lock()

    def worker() -> None:
        assert TEST_URL
        with psycopg.connect(TEST_URL, autocommit=True) as c:
            while (job := queue.claim(c, "bulk")) is not None:
                with lock:
                    done.append(job.id)
                queue.complete(c, job)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(done) == 1000 and len(set(done)) == 1000


# PE-601: cada reserva tem um dono. Quem perdeu o lease já não mexe no job (fencing).


def _dois_donos(conn: psycopg.Connection) -> tuple[queue.Job, queue.Job]:
    queue.enqueue(conn, "llm")
    antigo = queue.claim(conn, "llm", lease_segundos=0)  # o lease expira logo: outro worker apanha-o
    novo = queue.claim(conn, "llm")
    assert antigo is not None and novo is not None
    assert antigo.id == novo.id and antigo.dono != novo.dono
    return antigo, novo


def test_complete_by_a_worker_that_lost_the_lease_returns_false(conn: psycopg.Connection) -> None:
    antigo, novo = _dois_donos(conn)
    assert queue.complete(conn, antigo) is False
    assert conn.execute("SELECT estado FROM job").fetchone() == ("a_correr",)
    assert queue.complete(conn, novo) is True
    assert conn.execute("SELECT estado FROM job").fetchone() == ("concluido",)


def test_fail_by_a_worker_that_lost_the_lease_changes_nothing(conn: psycopg.Connection) -> None:
    antigo, novo = _dois_donos(conn)
    assert queue.fail(conn, antigo, "atrasado", retry_em_segundos=0) is False
    assert conn.execute("SELECT estado, erro, dono FROM job").fetchone() == ("a_correr", None, novo.dono)


def test_renewing_extends_only_the_owners_lease(conn: psycopg.Connection) -> None:
    antigo, novo = _dois_donos(conn)
    assert queue.renovar(conn, antigo, lease_segundos=600) is False
    assert queue.renovar(conn, novo, lease_segundos=600) is True
    row = conn.execute("SELECT extract(epoch FROM lease_ate - now()) FROM job").fetchone()
    assert row is not None and row[0] > 500


def test_postponing_does_not_spend_an_attempt(conn: psycopg.Connection) -> None:
    conn.execute("INSERT INTO job (fila, max_tentativas) VALUES ('llm', 1)")
    for _ in range(3):  # quota esgotada três vezes seguidas: o job nunca vai para dead-letter
        job = queue.claim(conn, "llm")
        assert job is not None and job.tentativas == 1
        assert queue.adiar(conn, job, segundos=0, motivo="quota esgotada") is True
    assert conn.execute("SELECT estado, tentativas, erro, dono FROM job").fetchone() == (
        "pendente", 0, "quota esgotada", None)


def test_a_postponed_job_waits_for_its_time(conn: psycopg.Connection) -> None:
    queue.enqueue(conn, "llm")
    job = queue.claim(conn, "llm")
    assert job is not None
    assert queue.adiar(conn, job, segundos=3600, motivo="quota esgotada") is True
    assert queue.claim(conn, "llm") is None


def test_postponing_by_a_worker_that_lost_the_lease_changes_nothing(conn: psycopg.Connection) -> None:
    antigo, novo = _dois_donos(conn)
    assert queue.adiar(conn, antigo, segundos=0, motivo="quota esgotada") is False
    assert conn.execute("SELECT estado, dono FROM job").fetchone() == ("a_correr", novo.dono)


def test_many_exhausted_jobs_do_not_blow_the_stack(conn: psycopg.Connection) -> None:
    conn.execute(
        "INSERT INTO job (fila, estado, tentativas, max_tentativas, lease_ate)"
        " SELECT 'llm', 'a_correr', 3, 3, now() - interval '1 minute' FROM generate_series(1, 3000)"
    )
    queue.enqueue(conn, "llm", {"bom": True})
    job = queue.claim(conn, "llm")
    assert job is not None and job.payload == {"bom": True}
    assert conn.execute("SELECT count(*) FROM job WHERE estado = 'falhado'").fetchone() == (3000,)
