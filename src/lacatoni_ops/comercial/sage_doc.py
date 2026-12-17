"""Factos do Sage que pertencem à proposta: o documento registado e o erro que impediu o registo.
Quem os descobre é o módulo `sage`; quem os guarda, e deriva deles o estado, é o `comercial`."""
from __future__ import annotations

import psycopg

from .eventos import emitir_evento
from .servico import _bloquear_proposta, estado_proposta_db


def registar_documento_sage(conn: psycopg.Connection, *, proposta_id: int, versao_id: int, ref_externa: str,
                            ref_sage: str) -> bool:
    """A encomenda desta versão foi vista no Sage. Idempotente: False se já estava registada."""
    with conn.transaction():
        _bloquear_proposta(conn, proposta_id)
        antes = estado_proposta_db(conn, proposta_id)
        novo = conn.execute(
            "INSERT INTO proposta_sage_doc (proposta_id, versao_id, ref_externa, ref_sage, estado)"
            " VALUES (%s, %s, %s, %s, 'ATIVO') ON CONFLICT (ref_externa) WHERE estado = 'ATIVO' DO NOTHING",
            (proposta_id, versao_id, ref_externa, ref_sage)).rowcount
        if novo:
            emitir_evento(conn, tipo="proposta_registada", chave=str(versao_id), proposta_id=proposta_id,
                          versao_id=versao_id, de=antes, para=estado_proposta_db(conn, proposta_id),
                          dados={"ref_externa": ref_externa, "ref_sage": ref_sage})
        return bool(novo)


def marcar_erro_sage(conn: psycopg.Connection, *, proposta_id: int, versao_id: int, mensagem: str) -> None:
    """Um comando desta versão falhou de vez: a proposta passa a `erro_sage` e o comercial é avisado."""
    with conn.transaction():
        _bloquear_proposta(conn, proposta_id)
        antes = estado_proposta_db(conn, proposta_id)
        if conn.execute("INSERT INTO proposta_sage_erro (versao_id, proposta_id, mensagem) VALUES (%s, %s, %s)"
                        " ON CONFLICT DO NOTHING", (versao_id, proposta_id, mensagem)).rowcount:
            emitir_evento(conn, tipo="excecao_sage", chave=str(versao_id), proposta_id=proposta_id,
                          versao_id=versao_id, de=antes, para=estado_proposta_db(conn, proposta_id),
                          dados={"mensagem": mensagem})
