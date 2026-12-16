"""PE-311: MIME e anexos guardam-se 2 anos. Depois apaga-se o conteúdo pessoal e os ficheiros; a
linha fica (deduplicação e indicadores). As cópias de segurança expiram pela sua própria rotação."""
from __future__ import annotations

import psycopg

from lacatoni_ops.platform.restauro import referenciado
from lacatoni_ops.platform.storage import ArmazemObjetos

RETENCAO_DIAS = 730


def apagar_mensagens_antigas(conn: psycopg.Connection, armazem: ArmazemObjetos, *,
                             dias: int = RETENCAO_DIAS) -> int:
    ficheiros: set[str] = set()
    with conn.transaction():
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM mensagem WHERE apagada_em IS NULL AND recebida_em < now() - make_interval(days => %s)"
            " FOR UPDATE", (dias,))]
        if not ids:
            return 0
        ficheiros |= {r[0] for r in conn.execute("SELECT raw_sha FROM mensagem WHERE id = ANY(%s)", (ids,)) if r[0]}
        ficheiros |= {r[0] for r in conn.execute("SELECT sha256 FROM mensagem_anexo WHERE mensagem_id = ANY(%s)",
                                                 (ids,)) if r[0]}
        conn.execute("UPDATE mensagem_anexo SET sha256 = NULL, nome = '', aviso = 'apagado pela retenção'"
                     " WHERE mensagem_id = ANY(%s)", (ids,))
        conn.execute("UPDATE mensagem SET remetente = '', assunto = '', corpo = '', referencias = '{}',"
                     " raw_sha = NULL, apagada_em = now() WHERE id = ANY(%s)", (ids,))
    for sha in ficheiros:          # só depois do commit, e só o que mais nada usa
        if not referenciado(conn, sha):
            armazem.apagar(f"{sha[:2]}/{sha}")
    return len(ids)
