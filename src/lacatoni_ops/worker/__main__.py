"""`python -m lacatoni_ops.worker`: corre um ciclo a cada LACATONI_WORKER_INTERVALO_S (60 s).

Com LACATONI_IMAP_HOST, ingere o correio das caixas registadas pelo servidor IMAP da Lacatoni (só leitura); sem
ele não ingere. Notifica dentro da app (e por email a quem o prefere, com LACATONI_SMTP_HOST) e aplica a retenção. Nunca usa adaptadores falsos, para não dar como
enviado o que não saiu."""
from __future__ import annotations

import logging
import os
import signal
import threading

import psycopg

from lacatoni_ops.comunicacao import (
    CanalInternoEmail,
    CanalPorPreferencia,
    canal_email_do_ambiente,
)
from lacatoni_ops.ingestao import fonte_imap_do_ambiente
from lacatoni_ops.platform.alertas import credenciais_do_ambiente
from lacatoni_ops.platform.db import database_url
from lacatoni_ops.platform.observabilidade import configurar_logging
from lacatoni_ops.platform.segredos import problemas_de_configuracao
from lacatoni_ops.platform.storage import armazem_do_ambiente

from .ciclo import ciclo

LOG = logging.getLogger("lacatoni.worker")


def main() -> None:
    configurar_logging()
    if problemas := problemas_de_configuracao():
        raise SystemExit("configuração inválida para produção: " + "; ".join(problemas))
    intervalo = max(5.0, float(os.environ.get("LACATONI_WORKER_INTERVALO_S", "60")))
    parar = threading.Event()
    for sinal in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sinal, lambda *_: parar.set())
    armazem = armazem_do_ambiente()
    expiram = credenciais_do_ambiente(os.environ.get("LACATONI_CREDENCIAIS_EXPIRAM"))
    fonte = fonte_imap_do_ambiente() if os.environ.get("LACATONI_IMAP_HOST") else None
    authserv_id = os.environ.get("LACATONI_AUTHSERV_ID") or None   # obrigatório em produção com IMAP (PE-602)
    correio = canal_email_do_ambiente() if os.environ.get("LACATONI_SMTP_HOST") else None
    while not parar.is_set():
        try:
            with psycopg.connect(database_url(), autocommit=True, connect_timeout=5) as conn:
                canal = CanalPorPreferencia(conn, email=CanalInternoEmail(conn, correio) if correio else None)
                r = ciclo(conn, canal=canal, armazem=armazem, expiram=expiram, fonte=fonte, authserv_id=authserv_id)
            if r and (r.alertas or r.enviadas or r.falhadas or r.apagadas or r.erros):
                LOG.info("ciclo", extra={"alertas": r.alertas, "enviadas": r.enviadas, "falhadas": r.falhadas, "apagadas": r.apagadas,
                                         "erros": "; ".join(r.erros)})
        except Exception:  # noqa: BLE001 - a base pode estar a reiniciar: tenta no ciclo seguinte
            LOG.error("ciclo falhou", exc_info=True)
        parar.wait(intervalo)


if __name__ == "__main__":
    main()
