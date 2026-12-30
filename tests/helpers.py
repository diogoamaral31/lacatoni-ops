from __future__ import annotations

import itertools

import psycopg

from lacatoni_ops.platform.authz import Papel, Utilizador

_seq = itertools.count(1)


def novo_utilizador(conn: psycopg.Connection, *papeis: Papel) -> Utilizador:
    n = next(_seq)
    row = conn.execute("INSERT INTO utilizador (email, nome) VALUES (%s, %s) RETURNING id",
                       (f"u{n}@teste.pt", f"U{n}")).fetchone()
    assert row
    for p in papeis:
        conn.execute("INSERT INTO utilizador_papel VALUES (%s, %s)", (row[0], p.value))
    return Utilizador(int(row[0]), frozenset(papeis))


def novo_cliente(conn: psycopg.Connection) -> int:
    row = conn.execute("INSERT INTO cliente (nome) VALUES ('Clube Teste') RETURNING id").fetchone()
    assert row
    return int(row[0])


def _b36(n: int) -> str:
    out = ""
    while n:
        n, r = divmod(n, 36)
        out = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[r] + out
    return out or "0"


def novo_sku(conn: psycopg.Connection) -> int:
    n = next(_seq)
    row = conn.execute("INSERT INTO sku (codigo) VALUES (%s) RETURNING id",
                       (f"26LC012COAZ{_b36(n):0>4}",)).fetchone()
    assert row
    return int(row[0])


def novo_sku_da_variante(conn: psycopg.Connection, cor: str, tamanho: str, artigo: str = "LC012CO", ano: str = "26") -> int:
    """O SKU de uma cor e tamanho de um artigo (AA + XX+molde+malha + CCCC + TT)."""
    row = conn.execute("INSERT INTO sku (codigo) VALUES (%s) RETURNING id", (f"{ano}{artigo}{cor}{tamanho}",)).fetchone()
    assert row
    return int(row[0])


def novo_pedido_artigo(conn: psycopg.Connection) -> int:
    u = novo_utilizador(conn, Papel.COMERCIAL)
    pesq = conn.execute("INSERT INTO pesquisa_artigo (criterios, candidatos, executada_por)"
                        " VALUES ('{}', 0, %s) RETURNING id", (u.id,)).fetchone()
    assert pesq
    row = conn.execute("INSERT INTO pedido_artigo (descricao, pesquisa_id, criado_por)"
                       " VALUES ('Camisola nova', %s, %s) RETURNING id", (pesq[0], u.id)).fetchone()
    assert row
    return int(row[0])


def produzir(conn: psycopg.Connection, proposta_id: int) -> int:
    """Lança a encomenda de produção da proposta aprovada e conclui tudo pela ordem dos passos: a proposta fica
    pronta a faturar (`a_registar_sage`, ADR-0006). Devolve a encomenda."""
    from lacatoni_ops import producao

    oid = producao.lancar(conn, proposta_id)
    assert oid, "a proposta não está em produção"
    autor = novo_utilizador(conn, Papel.PRODUCAO)
    for op_id, falta in conn.execute(
            "SELECT id, necessaria - concluida FROM operacao WHERE ordem_id = %s AND concluida < necessaria"
            " ORDER BY item_id NULLS FIRST, passo", (oid,)).fetchall():
        producao.concluir(conn, operacao_id=int(op_id), qtd=int(falta), autor=autor)
    return oid
