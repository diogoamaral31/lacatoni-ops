"""PE-609: em que fase está a proposta que nasceu de um pedido. Calcula-se do que está na base, não se guarda
(ADR-0007): as tarefas de Design e o envio da última versão.

- `aguarda_maquete`: há maquetes pedidas que ainda não chegaram;
- `pronta_a_enviar`: chegaram todas (ou não havia nenhuma), e a última versão ainda não foi enviada;
- `enviada`: o email da última versão foi enviado ao cliente;
- `cancelada`: a proposta foi cancelada."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import psycopg


def fases(conn: psycopg.Connection, proposta_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
    """{proposta: {fase, maquetes, entregues}}, numa só consulta."""
    if not proposta_ids:
        return {}
    rows = conn.execute(
        """
        SELECT p.id, p.cancelada_em IS NOT NULL,
               count(t.id) FILTER (WHERE t.estado <> 'cancelada'), count(t.id) FILTER (WHERE t.estado = 'entregue'),
               EXISTS (SELECT 1 FROM envio_versao e
                       WHERE e.estado = 'enviado' AND e.versao_id = (SELECT v.id FROM proposta_versao v
                                                                     WHERE v.proposta_id = p.id ORDER BY v.n DESC LIMIT 1))
        FROM proposta p LEFT JOIN design_tarefa t ON t.proposta_id = p.id
        WHERE p.id = ANY(%s) GROUP BY p.id
        """, (list(proposta_ids),)).fetchall()
    out: dict[int, dict[str, Any]] = {}
    for pid, cancelada, maquetes, entregues, enviada in rows:
        fase = ("cancelada" if cancelada else "enviada" if enviada
                else "aguarda_maquete" if entregues < maquetes else "pronta_a_enviar")
        out[int(pid)] = {"fase": fase, "maquetes": int(maquetes), "entregues": int(entregues)}
    return out
