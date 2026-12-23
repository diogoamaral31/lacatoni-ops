"""Factos do Sage que pertencem à proposta: o documento registado e o erro que impediu o registo.
Quem os descobre é o módulo `sage`; quem os guarda, e deriva deles o estado, é o `comercial`."""
from __future__ import annotations

import psycopg

from lacatoni_ops.platform.authz import Acao, Utilizador, exigir

from .estados import EstadoProposta, validar_transicao_proposta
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


def marcar_producao_concluida(conn: psycopg.Connection, *, proposta_id: int, versao_id: int) -> bool:
    """A encomenda de produção desta versão terminou: a proposta fica pronta a faturar (ADR-0006).
    Quem o descobre é a produção. Idempotente: False se já estava marcada."""
    with conn.transaction():
        _bloquear_proposta(conn, proposta_id)
        antes = estado_proposta_db(conn, proposta_id)
        novo = conn.execute("INSERT INTO proposta_producao_concluida (versao_id, proposta_id) VALUES (%s, %s)"
                            " ON CONFLICT DO NOTHING", (versao_id, proposta_id)).rowcount
        if novo:
            depois = estado_proposta_db(conn, proposta_id)
            if depois != antes:
                validar_transicao_proposta(antes, depois)
            emitir_evento(conn, tipo="producao_concluida", chave=str(versao_id), proposta_id=proposta_id,
                          versao_id=versao_id, de=antes, para=depois)
        return bool(novo)


def registar_fatura(conn: psycopg.Connection, *, proposta_id: int, ref_sage: str, autor: Utilizador) -> None:
    """Opção A do ADR-0006: uma pessoa criou a fatura no Sage e indica o número. A proposta fica registada."""
    exigir(autor, Acao.REGISTAR_FATURA)
    ref = ref_sage.strip()
    if not ref or len(ref) > 60:
        raise ValueError("indica o número da fatura no Sage (até 60 caracteres)")
    with conn.transaction():
        _bloquear_proposta(conn, proposta_id)
        antes = estado_proposta_db(conn, proposta_id)
        if antes != EstadoProposta.A_REGISTAR_SAGE:
            raise ValueError(f"a proposta está {antes}: a fatura só se regista quando está pronta a faturar")
        row = conn.execute("SELECT p.numero, v.id, v.n FROM proposta p JOIN proposta_versao v"
                           " ON v.id = p.versao_aprovada_id WHERE p.id = %s", (proposta_id,)).fetchone()
        if row is None:
            raise LookupError(f"a proposta {proposta_id} não tem versão aprovada")
        ref_externa, versao_id = f"{row[0]}/{row[2]}", int(row[1])
        conn.execute("INSERT INTO proposta_sage_doc (proposta_id, versao_id, ref_externa, ref_sage, estado)"
                     " VALUES (%s, %s, %s, %s, 'ATIVO')", (proposta_id, versao_id, ref_externa, ref))
        depois = estado_proposta_db(conn, proposta_id)
        validar_transicao_proposta(antes, depois)
        emitir_evento(conn, tipo="proposta_registada", chave=str(versao_id), proposta_id=proposta_id,
                      versao_id=versao_id, de=antes, para=depois, autor=autor.id,
                      dados={"ref_externa": ref_externa, "ref_sage": ref, "origem": "manual"})
