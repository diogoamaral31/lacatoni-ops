"""Do email ingerido à sugestão. Só as mensagens do cliente associadas a uma proposta chegam ao
LLM: o que o pré-filtro apanhou ou está por triar não gasta nada (PE-304)."""
from __future__ import annotations

import logging
from typing import Any

import psycopg

from lacatoni_ops.comercial import contactos_do_cliente
from lacatoni_ops.ingestao import (
    CsvRecusado,
    LinhaExtraida,
    extrair_csv_do_cliente,
    extrair_pdf,
    linhas_de_tabelas,
)
from lacatoni_ops.platform.storage import ArmazemObjetos

from .porta import InterpretadorMensagens
from .servico import Interpretacao, interpretar_mensagem

LOG = logging.getLogger("lacatoni.interpretacao")
TEXTO_DE_ANEXO_MAX = 4000


def _ler_anexos(conn: psycopg.Connection, mensagem_id: int, cliente_id: int,
                armazem: ArmazemObjetos) -> tuple[list[LinhaExtraida], str]:
    linhas: list[LinhaExtraida] = []
    textos: list[str] = []
    for tipo, sha in conn.execute("SELECT tipo, sha256 FROM mensagem_anexo WHERE mensagem_id = %s AND sha256 IS NOT"
                                  " NULL ORDER BY id", (mensagem_id,)).fetchall():
        if tipo == "text/csv":
            try:
                linhas += extrair_csv_do_cliente(conn, cliente_id, armazem.ler(f"{sha[:2]}/{sha}")).linhas
            except CsvRecusado as e:
                LOG.warning("CSV recusado", extra={"mensagem": mensagem_id, "motivo": str(e)})
        elif tipo == "application/pdf":
            r = extrair_pdf(armazem.ler(f"{sha[:2]}/{sha}"))
            if r.estado == "ok":
                linhas += linhas_de_tabelas(r.tabelas).linhas
                textos.append(r.texto[:TEXTO_DE_ANEXO_MAX])
    return linhas, "\n".join(textos)


def interpretar_ingerida(conn: psycopg.Connection, *, mensagem_id: int, interpretador: InterpretadorMensagens,
                         armazem: ArmazemObjetos, **opcoes: Any) -> Interpretacao | None:
    """None se a mensagem não deve ir ao LLM. `opcoes` passam para `interpretar_mensagem`."""
    m = conn.execute(
        "SELECT m.internet_message_id, m.corpo, m.proposta_id, m.estado, m.direcao, p.cliente_id FROM mensagem m"
        " LEFT JOIN proposta p ON p.id = m.proposta_id WHERE m.id = %s", (mensagem_id,)).fetchone()
    if m is None:
        raise LookupError(f"mensagem {mensagem_id} não existe")
    ref, corpo, proposta_id, estado, direcao, cliente_id = m
    if estado != "associada" or direcao != "ENTRADA" or proposta_id is None:
        return None
    linhas, texto_anexos = _ler_anexos(conn, mensagem_id, int(cliente_id), armazem)
    texto = f"{corpo}\n\n[texto de um anexo]\n{texto_anexos}" if texto_anexos else str(corpo)
    caixa = conn.execute("SELECT p.caixa_id FROM mensagem_caixa mc JOIN caixa_pasta p ON p.id = mc.pasta_id"
                         " WHERE mc.mensagem_id = %s ORDER BY p.caixa_id LIMIT 1", (mensagem_id,)).fetchone()
    opcoes.setdefault("caixa_id", int(caixa[0]) if caixa else None)
    return interpretar_mensagem(
        conn, proposta_id=int(proposta_id), mensagem_ref=str(ref), texto=texto, interpretador=interpretador,
        linhas_extraidas=linhas, nomes_conhecidos=[c[1] for c in contactos_do_cliente(conn, int(cliente_id))],
        **opcoes)


def recalcular(conn: psycopg.Connection, interpretacao_id: int, *, interpretador: InterpretadorMensagens,
               armazem: ArmazemObjetos, **opcoes: Any) -> Interpretacao | None:
    """PE-308/C16: a versão mudou; a sugestão velha fica obsoleta e faz-se outra sobre a vigente."""
    row = conn.execute("SELECT m.id FROM interpretacao i JOIN mensagem m ON m.internet_message_id = i.mensagem_ref"
                       " WHERE i.id = %s", (interpretacao_id,)).fetchone()
    if row is None:
        raise LookupError(f"não há mensagem ingerida para a interpretação {interpretacao_id}")
    conn.execute("UPDATE interpretacao SET estado = 'obsoleta' WHERE id = %s AND estado = 'pendente'",
                 (interpretacao_id,))
    return interpretar_ingerida(conn, mensagem_id=int(row[0]), interpretador=interpretador, armazem=armazem, **opcoes)
