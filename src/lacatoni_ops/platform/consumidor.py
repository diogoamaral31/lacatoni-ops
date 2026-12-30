"""PE-604: o consumidor genérico da fila de jobs. Não conhece nenhum módulo de domínio: recebe os passos como funções.

Um passo tem duas fases:
1. `passo(conn, job)` lê o que precisa e faz o que é lento (a chamada ao LLM), **sem transação aberta**: a ligação está
   em autocommit, e nenhuma linha fica presa durante uma chamada HTTP;
2. devolve o `Efeito` (ou None), que se grava **na mesma transação** que o `complete`. Se o lease se perdeu entretanto
   (outro worker apanhou o job), o `complete` devolve False e o efeito é desfeito.

Erros: `Adiar` devolve o job à fila sem gastar tentativa (quota, 429); qualquer outro falha o job com backoff e, esgotadas
as tentativas, vai para dead-letter. Na tabela `job` fica só o tipo do erro: a mensagem pode trazer dados de clientes."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping

import psycopg
from psycopg.pq import TransactionStatus

from . import queue
from .queue import Job

LOG = logging.getLogger("lacatoni.consumidor")

Efeito = Callable[[psycopg.Connection], None]
Passo = Callable[[psycopg.Connection, Job], Efeito | None]


class Adiar(Exception):  # noqa: N818 - é uma instrução ao consumidor, não um erro
    """Espera que não é falha do job: volta à fila daqui a `segundos`, sem gastar tentativa."""

    def __init__(self, motivo: str, *, segundos: float) -> None:
        super().__init__(motivo)
        self.motivo, self.segundos = motivo, segundos


class _LeasePerdido(Exception):
    pass


def processar_um(conn: psycopg.Connection, fila: str, passo: Passo, *, lease_segundos: int = 300,
                 retry_em_segundos: int = 30) -> bool:
    """Reserva um job da `fila` e corre-o. False se não havia nenhum. O lease tem de ser maior do que o passo mais lento
    (o tempo limite da chamada HTTP fica abaixo dele)."""
    if not conn.autocommit or conn.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("o consumidor precisa de uma ligação em autocommit, sem transação aberta")
    job = queue.claim(conn, fila, lease_segundos=lease_segundos)
    if job is None:
        return False
    try:
        efeito = passo(conn, job)
        with conn.transaction():
            if efeito is not None:
                efeito(conn)
            if not queue.complete(conn, job):
                raise _LeasePerdido
    except _LeasePerdido:
        LOG.warning("lease perdido: o efeito foi desfeito", extra={"fila": fila, "job": job.id})
    except Adiar as e:
        if not queue.adiar(conn, job, segundos=e.segundos, motivo=e.motivo):
            LOG.warning("lease perdido antes de adiar", extra={"fila": fila, "job": job.id})
    except Exception as e:  # noqa: BLE001 - um job partido não pára o consumidor
        LOG.error("job falhou", extra={"fila": fila, "job": job.id}, exc_info=True)
        queue.fail(conn, job, type(e).__name__, retry_em_segundos=retry_em_segundos)
    return True


def _periodico(conn: psycopg.Connection, tarefa: Callable[[psycopg.Connection], object]) -> None:
    try:
        tarefa(conn)
    except psycopg.OperationalError:
        raise                                      # sem base: o ciclo de fora volta a ligar
    except Exception:  # noqa: BLE001 - uma avaria na tarefa não pára as filas
        LOG.error("a tarefa periódica falhou", exc_info=True)
        if conn.info.transaction_status != TransactionStatus.IDLE:
            conn.rollback()


def consumir(url: str, passos: Mapping[str, Passo], parar: threading.Event, *, intervalo: float = 5.0,
             lease_segundos: int = 300, periodico: Callable[[psycopg.Connection], object] | None = None) -> None:
    """Corre as filas até `parar`. O sinal só se vê entre jobs: o job em curso acaba (ou volta à fila pelo lease).
    `periodico` corre no início de cada volta (o agente semeia aí os pedidos novos)."""
    while not parar.is_set():
        try:
            with psycopg.connect(url, autocommit=True, connect_timeout=5) as conn:
                while not parar.is_set():
                    if periodico is not None:
                        _periodico(conn, periodico)
                    feitos = 0
                    for fila, passo in passos.items():
                        if parar.is_set():
                            break
                        feitos += processar_um(conn, fila, passo, lease_segundos=lease_segundos)
                    if not feitos:
                        parar.wait(intervalo)
        except psycopg.OperationalError:
            LOG.error("sem ligação à base: tenta de novo", exc_info=True)
            parar.wait(intervalo)
