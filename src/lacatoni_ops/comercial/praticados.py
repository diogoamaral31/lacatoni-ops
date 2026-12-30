"""PE-614: os preços praticados. Quando um artigo não tem preço na tabela, o preço que o comercial escreve fica guardado,
ligado à proposta, e o rascunho seguinte do mesmo artigo (molde + malha + cor) sugere-o: primeiro o desse cliente; se não
houver, o mais recente. Só entram preços de propostas que quem recebe a sugestão já pode ver (privilégio mínimo).
A sugestão vem só daqui, nunca do LLM."""
from __future__ import annotations

from decimal import Decimal

import psycopg

from lacatoni_ops.platform.authz import VE_TODAS_AS_PROPOSTAS, Acao, Utilizador, exigir, exigir_dono, pode


def registar_preco_praticado(conn: psycopg.Connection, *, proposta_id: int, molde: str, malha: str, cor: str,
                             preco: Decimal, autor: Utilizador) -> None:
    """Guarda o preço que `autor` praticou nesta proposta (a dele) para o artigo."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    if preco <= 0:
        raise ValueError("o preço tem de ser maior que zero")
    row = conn.execute("SELECT comercial_id, cliente_id FROM proposta WHERE id = %s", (proposta_id,)).fetchone()
    if row is None:
        raise LookupError(f"proposta {proposta_id} não existe")
    exigir_dono(autor, int(row[0]))
    conn.execute("INSERT INTO preco_praticado (molde, malha, cor, cliente_id, proposta_id, preco, utilizador_id)"
                 " VALUES (%s, %s, %s, %s, %s, %s, %s)", (molde, malha, cor, row[1], proposta_id, preco, autor.id))


def preco_praticado(conn: psycopg.Connection, *, para: Utilizador, molde: str | None, malha: str | None,
                    cor: str | None, cliente_id: int | None) -> Decimal | None:
    """O preço a sugerir a `para`, ou None. Só de propostas que `para` pode ver."""
    if not (molde and malha and cor) or not pode(para, Acao.VER_PROPOSTA):
        return None
    row = conn.execute(
        "SELECT pp.preco FROM preco_praticado pp JOIN proposta p ON p.id = pp.proposta_id"
        " WHERE pp.molde = %(molde)s AND pp.malha = %(malha)s AND pp.cor = %(cor)s"
        " AND (%(todas)s OR p.comercial_id = %(eu)s)"
        " ORDER BY pp.cliente_id IS NOT DISTINCT FROM %(cliente)s::bigint DESC, pp.criado_em DESC, pp.id DESC LIMIT 1",
        {"molde": molde, "malha": malha, "cor": cor, "todas": bool(para.papeis & VE_TODAS_AS_PROPOSTAS),
         "eu": para.id, "cliente": cliente_id}).fetchone()
    return row[0] if row else None
