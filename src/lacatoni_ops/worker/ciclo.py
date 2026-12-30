"""Um ciclo do worker: ingerir, lançar a produção, avisar dos alertas, notificar e aplicar a retenção. Cada passo é independente: a falha de
um fica registada e não impede os outros. Um lock na base garante um só ciclo de cada vez."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

import psycopg

from lacatoni_ops.agente import apagar_rascunhos_antigos
from lacatoni_ops.comunicacao import (
    CanalInterno,
    avisar_alertas,
    enviar_pendentes,
    projetar_notificacoes,
)
from lacatoni_ops.ingestao import FonteCorreio, apagar_mensagens_antigas, ingerir_todas
from lacatoni_ops.interpretacao import apagar_interpretacoes_antigas, apagar_quota_antiga
from lacatoni_ops.kpi import verificar_kp4
from lacatoni_ops.operacao import alertas_da_operacao
from lacatoni_ops.platform.alertas import registar_batimento
from lacatoni_ops.platform.janela import hoje
from lacatoni_ops.platform.storage import ArmazemObjetos
from lacatoni_ops.producao import lancar_pendentes
from lacatoni_ops.sage import expirar_leases, sincronizar_pendentes

LOG = logging.getLogger("lacatoni.worker")
_LOCK = 117
ESPERA = timedelta(minutes=1)          # 1, 2, 4, 8, 16 minutos entre tentativas


@dataclass
class ResultadoCiclo:
    ingeridas: int = 0
    alertas: int = 0
    enviadas: int = 0
    falhadas: int = 0
    apagadas: int = 0
    lancadas: int = 0
    erros: list[str] = field(default_factory=list)


def ciclo(conn: psycopg.Connection, *, canal: CanalInterno, armazem: ArmazemObjetos,
          fonte: FonteCorreio | None = None, expiram: dict[str, date] | None = None,
          authserv_id: str | None = None) -> ResultadoCiclo | None:
    """None se outro worker está a meio de um ciclo. Sem `fonte` (ainda não há a real) não ingere. `authserv_id` é o
    nome com que o servidor de correio da Lacatoni assina o seu Authentication-Results (PE-315, PE-602)."""
    row = conn.execute("SELECT pg_try_advisory_lock(%s)", (_LOCK,)).fetchone()
    if not row or not row[0]:
        return None
    r = ResultadoCiclo()

    def ingerir(f: FonteCorreio) -> None:
        total = ingerir_todas(conn, fonte=f, armazem=armazem, authserv_id=authserv_id)
        r.ingeridas = total.novas
        r.erros += [f"caixa {caixa}: {erro}" for caixa, erro in total.falhas.items()]

    def alertar() -> None:
        r.alertas = avisar_alertas(conn, alertas_da_operacao(conn, expiram=expiram or {}), dia=hoje())

    def notificar() -> None:
        projetar_notificacoes(conn)
        r.enviadas, r.falhadas = enviar_pendentes(conn, canal, espera=ESPERA)

    def reter() -> None:
        r.apagadas = apagar_mensagens_antigas(conn, armazem) + apagar_interpretacoes_antigas(conn)
        apagar_quota_antiga(conn)
        apagar_rascunhos_antigos(conn)

    def verificar() -> None:
        if valor := verificar_kp4(conn, hoje()):
            LOG.error("KP4: decisões sem autor humano", extra={"valor": valor})

    def produzir() -> None:
        r.lancadas = lancar_pendentes(conn)

    def sage() -> None:
        expirar_leases(conn)
        sincronizar_pendentes(conn)

    passos: list[tuple[str, Callable[[], None]]] = [
        ("KP4", verificar), ("produção", produzir), ("Sage", sage), ("alertas", alertar), ("notificações", notificar), ("retenção", reter)]
    if fonte is not None:
        passos.insert(0, ("ingestão", lambda: ingerir(fonte)))
    try:
        for nome, passo in passos:
            try:
                passo()
            except Exception as e:  # noqa: BLE001 - um passo partido não pára os outros
                LOG.error("passo do worker falhou", extra={"passo": nome}, exc_info=True)
                r.erros.append(f"{nome}: {type(e).__name__}")
        registar_batimento(conn)
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (_LOCK,))
    return r
