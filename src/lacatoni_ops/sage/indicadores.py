"""Factos da fila e das leituras do Sage para o painel de KPIs (PE-118): KS4 e KS7."""
from __future__ import annotations

from datetime import datetime

import psycopg


def resultado_dos_comandos(conn: psycopg.Connection, desde: datetime, ate: datetime) -> tuple[int, int]:
    """(confirmados, terminados) entre os comandos que terminaram na janela. Um `FALHADO` precisou de uma pessoa,
    e continua a contar assim depois de repetido; os cancelados e os que ainda esperam não contam."""
    row = conn.execute(
        "SELECT count(*) FILTER (WHERE estado = 'CONFIRMADO' AND NOT EXISTS (SELECT 1 FROM auditoria a"
        " WHERE a.objeto_tipo = 'sage_comando' AND a.objeto_id = sage_comando.id::text AND a.acao = 'sage.comando_repetido')),"
        " count(*) FROM sage_comando"
        " WHERE estado IN ('CONFIRMADO', 'FALHADO') AND atualizado_em >= %s AND atualizado_em < %s",
        (desde, ate)).fetchone()
    return (int(row[0]), int(row[1])) if row else (0, 0)


def divergencias_das_encomendas(conn: psycopg.Connection, desde: datetime, ate: datetime) -> tuple[int, int | None]:
    """(leituras de encomendas na janela, divergências da última)."""
    row = conn.execute(
        "SELECT count(*), (array_agg(divergencias ORDER BY recebida_em DESC, id DESC))[1] FROM sage_leitura"
        " WHERE tipo = 'encomendas' AND recebida_em >= %s AND recebida_em < %s", (desde, ate)).fetchone()
    if not row or not row[0]:
        return 0, None
    return int(row[0]), int(row[1])
