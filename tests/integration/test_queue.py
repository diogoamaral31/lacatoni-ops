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
    queue.complete(conn, job.id)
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
        queue.fail(conn, job.id, "boom", retry_em_segundos=0)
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
                queue.complete(c, job.id)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(done) == 1000 and len(set(done)) == 1000
