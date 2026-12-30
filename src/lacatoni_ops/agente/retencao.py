"""O texto do cliente nos rascunhos segue a retenção da mensagem: quando ela é limpa, o rascunho também."""
from __future__ import annotations

import psycopg


def apagar_rascunhos_antigos(conn: psycopg.Connection) -> int:
    with conn.transaction():
        ids = [r[0] for r in conn.execute(
            "UPDATE pedido_agente p SET prazo_texto = '', notas_design = '', apagado_em = now() FROM mensagem m"
            " WHERE m.id = p.mensagem_id AND m.apagada_em IS NOT NULL AND p.apagado_em IS NULL RETURNING p.id")]
        conn.execute("UPDATE pedido_agente_linha SET descricao = '', molde_texto = '', malha_texto = '',"
                     " cores_texto = '{}', personalizacao = '', briefing = '' WHERE pedido_id = ANY(%s)", (ids,))
    return len(ids)
