"""O que as rotas partilham: ligação, utilizador da sessão, armazém e acesso a propostas."""
from __future__ import annotations

import base64
import binascii
import os
from collections.abc import Iterator
from typing import Annotated

import psycopg
from fastapi import Depends, Header, HTTPException, Request

from lacatoni_ops.platform.authz import Papel, Utilizador, pode_ver_proposta
from lacatoni_ops.platform.db import database_url
from lacatoni_ops.platform.segredos import em_producao
from lacatoni_ops.platform.sessoes import utilizador_da_sessao


def url_da_base() -> str:
    return database_url()


def get_conn() -> Iterator[psycopg.Connection]:
    with psycopg.connect(url_da_base(), autocommit=True) as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


def cookie_seguro() -> bool:
    return em_producao() or os.environ.get("LACATONI_ENTRA_REDIRECT_URI", "").startswith("https://")


def nome_do_cookie() -> str:
    # o prefixo __Host- impede que um subdomínio escreva o cookie da sessão
    return "__Host-lacatoni_sessao" if cookie_seguro() else "lacatoni_sessao"


def exigir_cabecalho_da_app(request: Request) -> None:
    """Contra pedidos forjados por outros sites: um formulário não consegue pôr este cabeçalho."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-requested-with") != "lacatoni":
        raise HTTPException(403, "pedido sem o cabeçalho da app")


def _utilizador(conn: psycopg.Connection, uid: int) -> Utilizador:
    row = conn.execute("SELECT id, ativo FROM utilizador WHERE id = %s", (uid,)).fetchone()
    if row is None or not row[1]:
        raise HTTPException(401, "utilizador inválido")
    papeis = frozenset(Papel(r[0]) for r in conn.execute(
        "SELECT papel FROM utilizador_papel WHERE utilizador_id = %s", (row[0],)))
    return Utilizador(int(row[0]), papeis)


def get_user(conn: Conn, request: Request, x_utilizador: Annotated[str | None, Header()] = None) -> Utilizador:
    """A sessão do login Microsoft; em desenvolvimento, também o cabeçalho `X-Utilizador`."""
    token = request.cookies.get(nome_do_cookie())
    if token and (uid := utilizador_da_sessao(conn, token)) is not None:
        exigir_cabecalho_da_app(request)
        return _utilizador(conn, uid)
    if os.environ.get("LACATONI_DEV_LOGIN") != "1" or not x_utilizador or not x_utilizador.isdigit():
        raise HTTPException(401, "sem sessão")
    return _utilizador(conn, int(x_utilizador))


User = Annotated[Utilizador, Depends(get_user)]


def dados_base64(texto: str) -> bytes:
    try:
        return base64.b64decode(texto, validate=True)
    except binascii.Error as e:
        raise ValueError("ficheiro mal codificado") from e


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
