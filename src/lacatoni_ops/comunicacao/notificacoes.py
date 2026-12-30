"""Notificações internas: uma por evento, em caixa de saída, sem duplicados após retry."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

import psycopg

from lacatoni_ops.platform.alertas import Alerta, Gravidade
from lacatoni_ops.platform.flags import is_enabled

from .portas import CanalIndisponivel, CanalInterno, Notificacao

# tipo de evento -> (tipo de notificação, papel destinatário, assunto)
MAPA = {
    "maquete_pedida": ("maquete_pedida", "design", "Maquete pedida"),
    "maquete_entregue": ("maquete_entregue", "comercial", "Maquete entregue"),
    "maquete_cancelada": ("maquete_cancelada", "design", "Pedido de maquete cancelado"),
    "skus_gerados": ("skus_por_validar", "validador_sku", "SKUs por validar"),
    "skus_rejeitados": ("skus_rejeitados", "comercial", "SKUs rejeitados"),
    "excecao_sage": ("excecao_sage", "comercial", "Exceção no registo no Sage"),
}
MAX_TENTATIVAS = 5


PRONTA = ("pronta_a_enviar", "comercial", "Pronta a enviar")


def _corpo(tipo: str, assunto: str, numero: str | None, dados: dict[str, Any]) -> str:
    if tipo == "maquete_entregue" and dados.get("ultima"):
        return f"Chegou a última maquete da proposta {numero}. Revê a proposta e envia-a ao cliente."
    base = f"{assunto} na proposta {numero}."
    if tipo == "excecao_sage" and dados.get("mensagem"):
        return f"{base} {dados['mensagem']}"
    if tipo != "skus_rejeitados":
        return base
    codigos = list(dados.get("codigos", ()))
    resto = f" e mais {len(codigos) - 10}" if len(codigos) > 10 else ""
    return (f"{base} {', '.join(codigos[:10])}{resto}. Motivo ({dados.get('tipo_erro')}: {dados.get('motivo')})."
            " Corrige o artigo e gera os SKUs outra vez.")


def projetar_notificacoes(conn: psycopg.Connection) -> int:
    """Cria a notificação de cada evento relevante ainda sem ela (chave `evt:<id>`).
    Idempotente: correr duas vezes não duplica. Devolve quantas criou."""
    criadas = 0
    guardrail = is_enabled(conn, "sku.aprovacao_humana")
    with conn.transaction():
        rows = conn.execute(
            "SELECT e.id, e.tipo, e.proposta_id, p.numero, p.comercial_id, e.dados FROM evento e"
            " LEFT JOIN proposta p ON p.id = e.proposta_id WHERE e.tipo = ANY(%s)"
            " AND NOT EXISTS (SELECT 1 FROM notificacao n WHERE n.chave = 'evt:' || e.id) ORDER BY e.id",
            (list(MAPA),)).fetchall()
        for eid, tipo, pid, numero, comercial, dados in rows:
            if tipo == "skus_gerados" and not guardrail:
                continue
            # PE-609: a última maquete da proposta avisa "Pronta a enviar", uma vez (é a notificação dessa entrega)
            ntipo, papel, assunto = PRONTA if tipo == "maquete_entregue" and dados.get("ultima") else MAPA[tipo]
            criadas += conn.execute(
                "INSERT INTO notificacao (chave, tipo, proposta_id, destinatario_papel, destinatario_id,"
                " assunto, corpo) VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (chave) DO NOTHING",
                (f"evt:{eid}", ntipo, pid, papel, comercial if papel == "comercial" else None,
                 f"{assunto}: {numero or ''}".strip(), _corpo(tipo, assunto, numero, dados))).rowcount
    return criadas


def avisar_alertas(conn: psycopg.Connection, alertas: Sequence[Alerta], *, dia: date) -> int:
    """PE-126: um aviso à administração por problema (código e alvo), gravidade e dia. Repetir não
    duplica; um agravamento volta a avisar. Devolve quantos criou."""
    criados = 0
    for a in alertas:
        titulo = "Alerta crítico" if a.gravidade == Gravidade.CRITICO else "Aviso"
        criados += conn.execute(
            "INSERT INTO notificacao (chave, tipo, destinatario_papel, assunto, corpo)"
            " VALUES (%s, 'alerta', 'administracao', %s, %s) ON CONFLICT (chave) DO NOTHING",
            (f"alerta:{a.codigo}:{a.alvo}:{a.gravidade.value}:{dia.isoformat()}",
             f"{titulo}: {a.mensagem}"[:200], a.mensagem)).rowcount
    return criados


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
    """Notificações falhadas, para o alerta de operação (PE-126). Os próprios avisos de alerta não
    contam, senão um aviso por entregar gerava outro aviso."""
    row = conn.execute("SELECT count(*) FROM notificacao WHERE estado = 'falhada' AND tipo <> 'alerta'").fetchone()
    return int(row[0]) if row else 0


def notificacoes_paradas(conn: psycopg.Connection) -> int:
    """Por enviar há mais de 15 minutos (o worker pode estar em baixo)."""
    row = conn.execute("SELECT count(*) FROM notificacao WHERE estado <> 'enviada' AND tentativas < %s"
                       " AND tipo <> 'alerta' AND criada_em < now() - interval '15 minutes'"
                       " AND proxima_tentativa_em < now() - interval '15 minutes'", (MAX_TENTATIVAS,)).fetchone()
    return int(row[0]) if row else 0
