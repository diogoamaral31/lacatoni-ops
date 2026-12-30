"""PE-606: o passo `agente.extrair`. Fase 1 (sem transação): lê o email e chama o LLM. Fase 2 (com o `complete`): grava
a classe e as linhas e enfileira a resolução. Repetir o passo não duplica nada: só grava quem encontra o pedido ainda
`por_classificar`."""
from __future__ import annotations

import psycopg
from psycopg.types.json import Jsonb

from lacatoni_ops import interpretacao as inter
from lacatoni_ops.platform import queue
from lacatoni_ops.platform.consumidor import Adiar, Efeito, Passo
from lacatoni_ops.platform.queue import Job

from .estados import FILA_RESOLVER, EstadoPedido

INCERTO = "o agente não tem a certeza de que é um pedido"


def _gravar(conn: psycopg.Connection, pedido_id: int, r: inter.ResultadoExtracao) -> None:
    e = r.extracao
    if e is None:                                  # o comercial trata o email à mão
        estado, classe, motivo = EstadoPedido.RASCUNHO_PRONTO, "incerto", r.motivo
    elif e.classe == "nao_pedido":
        estado, classe, motivo = EstadoPedido.NAO_PEDIDO, "nao_pedido", ""
    else:
        estado, classe, motivo = EstadoPedido.POR_RESOLVER, e.classe, (INCERTO if e.classe == "incerto" else "")
    row = conn.execute(
        "UPDATE pedido_agente SET estado = %s, classe = %s, confianca = %s, modelo = %s, versao_prompt = %s, motivo = %s,"
        " prazo_texto = %s, notas_design = %s, descartados = %s, atualizado_em = now()"
        " WHERE id = %s AND estado = 'por_classificar' RETURNING revisao",
        (estado, classe, round(e.confianca, 2) if e else None, r.modelo, r.versao_prompt, motivo,
         e.prazo_texto if e else "", e.notas_design if e else "", r.descartados, pedido_id)).fetchone()
    if row is None or e is None or estado != EstadoPedido.POR_RESOLVER:
        return
    for ordem, linha in enumerate(e.linhas, start=1):
        conn.execute(
            "INSERT INTO pedido_agente_linha (pedido_id, ordem, descricao, molde_texto, malha_texto, cores_texto,"
            " personalizacao, quantidades) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (pedido_id, ordem, linha.descricao, linha.molde, linha.malha, linha.cores, linha.personalizacao,
             Jsonb([t.model_dump() for t in linha.tamanhos])))
    queue.enqueue(conn, FILA_RESOLVER, {"pedido_id": pedido_id}, chave=f"resolver:{pedido_id}:{row[0]}")


def passo_extrair(interpretador: inter.InterpretadorMensagens) -> Passo:
    def passo(conn: psycopg.Connection, job: Job) -> Efeito | None:
        pedido_id = int(job.payload["pedido_id"])
        row = conn.execute(
            "SELECT p.estado, m.internet_message_id, m.assunto, m.corpo, m.remetente FROM pedido_agente p"
            " JOIN mensagem m ON m.id = p.mensagem_id WHERE p.id = %s", (pedido_id,)).fetchone()
        if row is None or row[0] != EstadoPedido.POR_CLASSIFICAR:
            return None                            # já feito (ou descartado): o job conclui sem efeito
        nomes = [r[0] for r in conn.execute("SELECT nome FROM contacto_cliente WHERE email = lower(%s)", (row[4],))]
        try:
            r = inter.extrair_pedido(conn, mensagem_ref=str(row[1]), texto=f"Assunto: {row[2]}\n\n{row[3]}",
                                     interpretador=interpretador, nomes_conhecidos=nomes)
        except inter.Indisponivel as e:
            raise Adiar(e.motivo, segundos=e.segundos) from e
        return lambda c: _gravar(c, pedido_id, r)
    return passo
