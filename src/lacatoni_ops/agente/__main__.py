"""`python -m lacatoni_ops.agente`: o processo do agente de pedidos (ADR-0007). Separado do worker: as chamadas ao LLM
são lentas e não podem atrasar a ingestão nem as notificações.

A cada volta semeia os pedidos novos e corre as filas `agente.extrair` e `agente.resolver` (PE-604). Só lê emails de
caixas sintéticas (Q13: ainda não há fornecedor pago). O intérprete escolhe-se em LACATONI_AGENTE_LLM:
- `simulado` (por omissão): as respostas previstas dos emails simulados (PE-615), sem quota nem rede;
- `gemini`: o plano gratuito, com a quota partilhada na base (PE-603). Precisa de LACATONI_LLM_API_KEY.
Em produção não arranca."""
from __future__ import annotations

import logging
import os
import signal
import threading
from collections.abc import Mapping

from lacatoni_ops import interpretacao as inter
from lacatoni_ops.platform.consumidor import consumir
from lacatoni_ops.platform.db import database_url
from lacatoni_ops.platform.observabilidade import configurar_logging
from lacatoni_ops.platform.segredos import em_producao

from .estados import FILA_EXTRAIR, FILA_RESOLVER
from .extracao import passo_extrair
from .resolucao import passo_resolver
from .semeador import semear
from .simulador import InterpretadorSimulado

LOG = logging.getLogger("lacatoni.agente")


def interpretador_do_ambiente(env: Mapping[str, str] | None = None, *, url: str) -> inter.InterpretadorMensagens:
    e = env if env is not None else os.environ
    if em_producao(e):
        raise SystemExit("o agente ainda não corre em produção: falta escolher um fornecedor pago (Q13)")
    escolha = e.get("LACATONI_AGENTE_LLM", "simulado")
    if escolha == "simulado":
        return InterpretadorSimulado()
    if escolha != "gemini":
        raise SystemExit(f"LACATONI_AGENTE_LLM desconhecido: {escolha} (simulado ou gemini)")
    try:
        return inter.gemini_do_ambiente(e, url_quota=url)
    except ValueError as erro:
        raise SystemExit(f"Gemini indisponível: {erro}. Defina LACATONI_LLM_API_KEY no .env") from erro


def main() -> None:
    configurar_logging()
    url = database_url()
    interpretador = interpretador_do_ambiente(url=url)
    parar = threading.Event()
    for sinal in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sinal, lambda *_: parar.set())
    intervalo = max(1.0, float(os.environ.get("LACATONI_AGENTE_INTERVALO_S", "5")))
    LOG.info("agente a correr", extra={"modelo": interpretador.modelo})
    consumir(url, {FILA_EXTRAIR: passo_extrair(interpretador), FILA_RESOLVER: passo_resolver}, parar,
             intervalo=intervalo, periodico=lambda conn: semear(conn, so_sinteticas=True))


if __name__ == "__main__":
    main()
