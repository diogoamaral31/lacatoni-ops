"""Rotas do login próprio (PE-008 / ADR-0005)."""
from __future__ import annotations

import os
from typing import Annotated

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from lacatoni_ops.platform import acesso, sessoes
from lacatoni_ops.platform.qr import qr_data_uri

from .comum import Conn, cookie_seguro, exigir_cabecalho_da_app, nome_do_cookie

router = APIRouter(prefix="/api/auth")
Curto = Annotated[str, Field(max_length=100)]


class Credenciais(BaseModel):
    email: Annotated[str, Field(max_length=254)]
    senha: Annotated[str, Field(max_length=256)]


class SegundoFator(BaseModel):
    desafio: Curto
    codigo: Annotated[str, Field(max_length=20)]


class NovaSenha(BaseModel):
    token: Curto
    senha: Annotated[str, Field(max_length=256)]


def _com_sessao(corpo: dict[str, object], token: str) -> JSONResponse:
    resposta = JSONResponse(corpo)
    resposta.set_cookie(nome_do_cookie(), token, max_age=int(sessoes.DURACAO.total_seconds()), path="/",
                        httponly=True, samesite="lax", secure=cookie_seguro())
    return resposta


@router.get("/estado")
def estado() -> dict[str, bool]:
    return {"dev": os.environ.get("LACATONI_DEV_LOGIN") == "1"}


@router.post("/entrar")
def entrar(body: Credenciais, conn: Conn, request: Request) -> JSONResponse:
    exigir_cabecalho_da_app(request)
    e = acesso.entrar(conn, email=body.email, senha=body.senha, ip=request.client.host if request.client else "")
    if e.sessao:
        return _com_sessao({"segundo_fator": False}, e.sessao)
    corpo: dict[str, object] = {"segundo_fator": True, "desafio": e.desafio, "configurar": e.configurar}
    if e.configurar:
        corpo |= {"segredo": e.segredo, "uri": e.uri, "qr": qr_data_uri(e.uri) if e.uri else None}
    return JSONResponse(corpo)


@router.post("/segundo-fator")
def segundo_fator(body: SegundoFator, conn: Conn, request: Request) -> JSONResponse:
    exigir_cabecalho_da_app(request)
    token, codigos = acesso.confirmar(conn, desafio=body.desafio, codigo=body.codigo)
    return _com_sessao({"codigos_recuperacao": codigos}, token)


@router.post("/definir-senha", status_code=204)
def definir_senha(body: NovaSenha, conn: Conn, request: Request) -> None:
    exigir_cabecalho_da_app(request)
    acesso.definir_senha(conn, token=body.token, senha=body.senha)


@router.post("/sair", status_code=204)
def sair(conn: Conn, request: Request) -> Response:
    exigir_cabecalho_da_app(request)
    if token := request.cookies.get(nome_do_cookie()):
        sessoes.terminar_sessao(conn, token)
    resposta = Response(status_code=204)
    resposta.delete_cookie(nome_do_cookie(), path="/", secure=cookie_seguro())
    return resposta
