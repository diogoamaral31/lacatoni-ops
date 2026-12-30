"""PE-302: a que proposta pertence uma mensagem. Ordem: `In-Reply-To`/`References` → token no
assunto → thread. O remetente sozinho nunca associa, e nenhuma via associa sozinha uma mensagem de quem não é contacto
do cliente da proposta: fica como sugestão na triagem (PE-602; um `In-Reply-To` copia-se de um reencaminhamento)."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

import psycopg

from lacatoni_ops.comercial import contactos_do_cliente

TOKEN = re.compile(r"\bLAC-P-\d{4}-\d{4}\b", re.I)


@dataclass(frozen=True)
class Correlacao:
    proposta_id: int | None = None
    versao_id: int | None = None
    via: str = ""                 # "resposta" | "token" | "thread"
    associar: bool = False        # False com proposta: só é sugestão (vai para triagem)


def _contacto(conn: psycopg.Connection, proposta_id: int, remetente: str) -> bool:
    row = conn.execute("SELECT cliente_id FROM proposta WHERE id = %s", (proposta_id,)).fetchone()
    return row is not None and remetente in {c[2] for c in contactos_do_cliente(conn, int(row[0]))}


def correlacionar(conn: psycopg.Connection, *, in_reply_to: str | None, referencias: Sequence[str],
                  assunto: str, thread_ref: str | None, remetente: str, saida: bool = False) -> Correlacao:
    for mid in [m for m in (in_reply_to, *reversed(referencias)) if m]:
        row = conn.execute("SELECT proposta_id, id FROM proposta_versao WHERE email_envio_id = %s", (mid,)).fetchone()
        if row is None:
            row = conn.execute("SELECT proposta_id, versao_alvo_id FROM mensagem WHERE internet_message_id = %s"
                               " AND proposta_id IS NOT NULL", (mid,)).fetchone()
        if row:
            return Correlacao(int(row[0]), row[1], "resposta", saida or _contacto(conn, int(row[0]), remetente))
    if m := TOKEN.search(assunto):
        row = conn.execute("SELECT id, cliente_id FROM proposta WHERE numero = %s", (m.group(0).upper(),)).fetchone()
        if row:
            contacto = saida or remetente in {c[2] for c in contactos_do_cliente(conn, int(row[1]))}
            return Correlacao(int(row[0]), None, "token", contacto)
    if thread_ref:
        rows = conn.execute("SELECT DISTINCT proposta_id FROM mensagem WHERE thread_ref = %s"
                            " AND proposta_id IS NOT NULL", (thread_ref,)).fetchall()
        if len(rows) == 1:
            return Correlacao(int(rows[0][0]), None, "thread", saida or _contacto(conn, int(rows[0][0]), remetente))
    return Correlacao()
