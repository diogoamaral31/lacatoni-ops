"""Rotas do login com a conta Microsoft (PE-008 / ADR-0001)."""
from __future__ import annotations

import logging
import os
import secrets
from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from lacatoni_ops.platform import oidc, sessoes

from .comum import Conn, cookie_seguro, exigir_cabecalho_da_app, nome_do_cookie

router = APIRouter(prefix="/api/auth")
LOG = logging.getLogger("lacatoni.web")
COOKIE_LOGIN = "lacatoni_login"
_ENTRA = oidc.FornecedorEntra()


def fornecedor() -> oidc.Fornecedor:
    return _ENTRA


def _config() -> oidc.ConfigEntra:
    cfg = oidc.config_do_ambiente()
    if cfg is None:
        raise HTTPException(404, "o login Microsoft não está configurado")
    return cfg


def _voltar(erro: str = "") -> RedirectResponse:
    resposta = RedirectResponse(f"/?erro={erro}" if erro else "/", status_code=303)
    resposta.delete_cookie(COOKIE_LOGIN, path="/api/auth")
    return resposta


@router.get("/estado")
def estado() -> dict[str, bool]:
    return {"sso": oidc.config_do_ambiente() is not None, "dev": os.environ.get("LACATONI_DEV_LOGIN") == "1"}


@router.get("/login")
def login(conn: Conn) -> RedirectResponse:
    cfg = _config()
    state, nonce, verifier = sessoes.iniciar_login(conn)
    resposta = RedirectResponse(oidc.url_de_autorizacao(cfg, state=state, nonce=nonce, verifier=verifier),
                                status_code=303)
    resposta.set_cookie(COOKIE_LOGIN, state, max_age=600, path="/api/auth", httponly=True,
                        samesite="lax", secure=cookie_seguro())
    return resposta


@router.get("/callback")
def callback(conn: Conn, code: str | None = None, state: str | None = None,
             inicio: Annotated[str | None, Cookie(alias=COOKIE_LOGIN)] = None) -> RedirectResponse:
    cfg = _config()
    # o `state` tem de ser o que este browser recebeu: senão alguém o fazia entrar na conta de outro
    if not code or not state or not inicio or not secrets.compare_digest(state.encode(), inicio.encode()):
        return _voltar("recusado")
    pendente = sessoes.consumir_login(conn, state)
    if pendente is None:
        return _voltar("recusado")
    nonce, verifier = pendente
    try:
        entra = fornecedor()
        token = entra.trocar_codigo(cfg, code, verifier)
        identidade = oidc.validar_id_token(token, entra.chave(cfg, token), cfg, nonce=nonce)
    except oidc.TokenRecusado as exc:
        LOG.warning("login recusado", extra={"motivo": str(exc)})
        return _voltar("recusado")
    uid = sessoes.ligar_identidade(conn, identidade)
    if uid is None:
        return _voltar("sem-acesso")
    resposta = _voltar()
    resposta.set_cookie(nome_do_cookie(), sessoes.criar_sessao(conn, uid),
                        max_age=int(sessoes.DURACAO.total_seconds()), path="/", httponly=True,
                        samesite="lax", secure=cookie_seguro())
    return resposta


@router.post("/sair", status_code=204)
def sair(conn: Conn, request: Request) -> Response:
    exigir_cabecalho_da_app(request)
    if token := request.cookies.get(nome_do_cookie()):
        sessoes.terminar_sessao(conn, token)
    resposta = Response(status_code=204)
    resposta.delete_cookie(nome_do_cookie(), path="/", secure=cookie_seguro())
    return resposta
