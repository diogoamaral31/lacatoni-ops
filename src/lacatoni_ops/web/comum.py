"""O que as rotas partilham: ligação, utilizador da sessão, armazém e acesso a propostas."""
from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Annotated

import psycopg
from fastapi import Depends, Header, HTTPException

from lacatoni_ops.platform.authz import Papel, Utilizador, pode_ver_proposta
from lacatoni_ops.platform.db import database_url


def url_da_base() -> str:
    return database_url()


def get_conn() -> Iterator[psycopg.Connection]:
    with psycopg.connect(url_da_base(), autocommit=True) as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


def get_user(conn: Conn, x_utilizador: Annotated[str | None, Header()] = None) -> Utilizador:
    if os.environ.get("LACATONI_DEV_LOGIN") != "1":
        raise HTTPException(401, "autenticação SSO ainda não disponível (ADR-0001)")
    if not x_utilizador or not x_utilizador.isdigit():
        raise HTTPException(401, "sem sessão")
    row = conn.execute("SELECT id, ativo FROM utilizador WHERE id = %s", (int(x_utilizador),)).fetchone()
    if row is None or not row[1]:
        raise HTTPException(401, "utilizador inválido")
    papeis = frozenset(Papel(r[0]) for r in conn.execute(
        "SELECT papel FROM utilizador_papel WHERE utilizador_id = %s", (row[0],)))
    return Utilizador(int(row[0]), papeis)


User = Annotated[Utilizador, Depends(get_user)]


def proposta_ou_404(conn: psycopg.Connection, u: Utilizador, pid: int) -> tuple[int, str, str, int]:
    """(id, número, cliente, comercial). Quem não a pode ver recebe o mesmo que se não existisse."""
    row = conn.execute("SELECT p.id, p.numero, c.nome, p.comercial_id FROM proposta p JOIN cliente c"
                       " ON c.id = p.cliente_id WHERE p.id = %s", (pid,)).fetchone()
    if row is None or not pode_ver_proposta(u, row[3]):
        raise HTTPException(404, "proposta não encontrada")
    return int(row[0]), str(row[1]), str(row[2]), int(row[3])


def versao_info(conn: psycopg.Connection, vid: int) -> tuple[int, int, str]:
    """(proposta, n, estado) da versão."""
    row = conn.execute("SELECT proposta_id, n, estado FROM proposta_versao WHERE id = %s", (vid,)).fetchone()
    if row is None:
        raise HTTPException(404, "versão não encontrada")
    return int(row[0]), int(row[1]), str(row[2])
