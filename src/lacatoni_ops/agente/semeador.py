"""PE-606 e PE-615: um pedido por email elegível, já distribuído, e o job que o vai extrair.

Elegível: entrada, por triar, autenticada, sem proposta, recebida depois de se ligar `agente.pedidos`. Com um fornecedor
gratuito (`so_sinteticas`), só emails que estão apenas em caixas sintéticas (Q13).

Distribuição: uma caixa pessoal fica com o dono; uma partilhada vai para o comercial ativo com menos trabalho pendente
(pedidos por confirmar + propostas ainda não enviadas); no empate, quem recebeu um pedido há mais tempo."""
from __future__ import annotations

import logging

import psycopg

from lacatoni_ops.platform import queue

from .estados import FILA_EXTRAIR, PENDENTES

LOG = logging.getLogger("lacatoni.agente")
_LOCK = 606
LOTE = 200

_CAIXAS = ("FROM mensagem_caixa mc JOIN caixa_pasta cp ON cp.id = mc.pasta_id JOIN caixa_email ce ON ce.id = cp.caixa_id"
           " WHERE mc.mensagem_id = m.id")

_ELEGIVEIS = f"""
    SELECT m.id, (SELECT ce.dono_id {_CAIXAS} AND ce.tipo = 'PESSOAL' ORDER BY ce.id LIMIT 1)
    FROM mensagem m JOIN feature_flag f ON f.nome = 'agente.pedidos' AND f.ativa
    WHERE m.direcao = 'ENTRADA' AND m.estado = 'por_triar' AND m.autenticada AND m.proposta_id IS NULL
      AND m.apagada_em IS NULL AND m.recebida_em >= f.atualizado_em
      AND NOT EXISTS (SELECT 1 FROM pedido_agente p WHERE p.mensagem_id = m.id)
      AND (NOT %(so_sinteticas)s OR (EXISTS (SELECT 1 {_CAIXAS} AND ce.sintetica)
                                     AND NOT EXISTS (SELECT 1 {_CAIXAS} AND NOT ce.sintetica)))
    ORDER BY m.id LIMIT %(lote)s
"""  # noqa: S608 - só constantes deste módulo


def escolher_comercial(conn: psycopg.Connection) -> int | None:
    """O comercial ativo com menos trabalho pendente; no empate, quem recebeu um pedido há mais tempo."""
    row = conn.execute(
        """
        SELECT u.id FROM utilizador u
        JOIN utilizador_papel up ON up.utilizador_id = u.id AND up.papel = 'comercial'
        WHERE u.ativo
        ORDER BY (SELECT count(*) FROM pedido_agente p WHERE p.comercial_id = u.id AND p.estado = ANY(%(pendentes)s))
               + (SELECT count(*) FROM proposta pr WHERE pr.comercial_id = u.id AND pr.cancelada_em IS NULL
                  AND NOT EXISTS (SELECT 1 FROM proposta_versao v WHERE v.proposta_id = pr.id AND v.enviada_em IS NOT NULL)),
                 (SELECT max(p.criado_em) FROM pedido_agente p WHERE p.comercial_id = u.id) NULLS FIRST,
                 u.id
        LIMIT 1
        """,
        {"pendentes": list(PENDENTES)},
    ).fetchone()
    return int(row[0]) if row else None


def semear(conn: psycopg.Connection, *, so_sinteticas: bool) -> int:
    """Cria os pedidos e os jobs que faltam. Devolve quantos criou. Um só semeador de cada vez."""
    criados = 0
    with conn.transaction():
        if not conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (_LOCK,)).fetchone()[0]:  # type: ignore[index]
            return 0
        for mensagem_id, dono in conn.execute(_ELEGIVEIS, {"so_sinteticas": so_sinteticas, "lote": LOTE}).fetchall():
            comercial = dono or escolher_comercial(conn)
            if comercial is None:
                LOG.warning("não há comerciais ativos para receber os pedidos")
                break
            row = conn.execute("INSERT INTO pedido_agente (mensagem_id, comercial_id) VALUES (%s, %s)"
                               " ON CONFLICT (mensagem_id) DO NOTHING RETURNING id", (mensagem_id, comercial)).fetchone()
            if row is not None:
                queue.enqueue(conn, FILA_EXTRAIR, {"pedido_id": int(row[0])}, chave=f"extrair:{row[0]}")
                criados += 1
    return criados
