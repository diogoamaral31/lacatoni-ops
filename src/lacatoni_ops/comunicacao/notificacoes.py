"""Notificações internas: uma por evento, em caixa de saída, sem duplicados após retry."""
from __future__ import annotations

from datetime import timedelta

import psycopg

from lacatoni_ops.platform.flags import is_enabled

from .portas import CanalIndisponivel, CanalInterno, Notificacao

# tipo de evento -> (tipo de notificação, papel destinatário, assunto)
MAPA = {
    "maquete_pedida": ("maquete_pedida", "design", "Maquete pedida"),
    "maquete_entregue": ("maquete_entregue", "comercial", "Maquete entregue"),
    "maquete_cancelada": ("maquete_cancelada", "design", "Pedido de maquete cancelado"),
    "skus_gerados": ("skus_por_validar", "validador_sku", "SKUs por validar"),
    "excecao_sage": ("excecao_sage", "comercial", "Exceção no registo no Sage"),
}
MAX_TENTATIVAS = 5


def projetar_notificacoes(conn: psycopg.Connection) -> int:
    """Cria a notificação de cada evento relevante ainda sem ela (chave `evt:<id>`).
    Idempotente: correr duas vezes não duplica. Devolve quantas criou."""
    criadas = 0
    guardrail = is_enabled(conn, "sku.aprovacao_humana")
    with conn.transaction():
        rows = conn.execute(
            "SELECT e.id, e.tipo, e.proposta_id, p.numero, p.comercial_id FROM evento e"
            " LEFT JOIN proposta p ON p.id = e.proposta_id WHERE e.tipo = ANY(%s)"
            " AND NOT EXISTS (SELECT 1 FROM notificacao n WHERE n.chave = 'evt:' || e.id) ORDER BY e.id",
            (list(MAPA),)).fetchall()
        for eid, tipo, pid, numero, comercial in rows:
            if tipo == "skus_gerados" and not guardrail:
                continue
            ntipo, papel, assunto = MAPA[tipo]
            criadas += conn.execute(
                "INSERT INTO notificacao (chave, tipo, proposta_id, destinatario_papel, destinatario_id,"
                " assunto, corpo) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (chave) DO NOTHING",
                (f"evt:{eid}", ntipo, pid, papel, comercial if papel == "comercial" else None,
                 f"{assunto}: {numero or ''}".strip(), f"{assunto} na proposta {numero}.")).rowcount
    return criadas


def enviar_pendentes(conn: psycopg.Connection, canal: CanalInterno, *, limite: int = 100,
                     espera: timedelta = timedelta(0)) -> tuple[int, int]:
    """Envia as pendentes/falhadas. Uma falha do canal fica registada e não propaga: devolve
    (enviadas, falhadas). Repetir depois reenvia só o que falta (o canal é idempotente por chave).
    Com `espera`, uma falha só volta a tentar passado esse tempo, que duplica a cada tentativa."""
    enviadas = falhadas = 0
    rows = conn.execute(
        "SELECT id, chave, destinatario_papel, destinatario_id, assunto, corpo FROM notificacao"
        " WHERE estado <> 'enviada' AND tentativas < %s AND proxima_tentativa_em <= now()"
        " ORDER BY id LIMIT %s",
        (MAX_TENTATIVAS, limite)).fetchall()
    for nid, chave, papel, uid, assunto, corpo in rows:
        destino = f"utilizador:{uid}" if uid else f"papel:{papel}"
        try:
            canal.notificar(Notificacao(chave, destino, assunto, corpo))
        except (CanalIndisponivel, OSError) as exc:
            conn.execute("UPDATE notificacao SET estado = 'falhada', tentativas = tentativas + 1,"
                         " erro = %s, proxima_tentativa_em = now() + %s * power(2, tentativas) WHERE id = %s",
                         (str(exc)[:500], espera, nid))
            falhadas += 1
        else:
            conn.execute("UPDATE notificacao SET estado = 'enviada', enviada_em = now(),"
                         " tentativas = tentativas + 1, erro = NULL WHERE id = %s", (nid,))
            enviadas += 1
    return enviadas, falhadas


def notificacoes_falhadas(conn: psycopg.Connection) -> int:
    """Notificações que esgotaram as tentativas (para o alerta de operação, PE-126)."""
    row = conn.execute("SELECT count(*) FROM notificacao WHERE estado = 'falhada'").fetchone()
    return int(row[0]) if row else 0
