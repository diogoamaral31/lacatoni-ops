"""PE-008 / ADR-0001: OpenID Connect com o Microsoft Entra (código de autorização com PKCE).

Só trata do protocolo: construir o pedido, trocar o código e validar o `id_token` (assinatura,
emissor, audiência, tenant, nonce e validade). Quem pode entrar decide-se em `sessoes`."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import jwt

from .segredos import ler_segredo

_TENANT = re.compile(r"[A-Za-z0-9-]{1,64}")     # ID do diretório; nada que mude o endereço
_TEMPO_LIMITE_S = 10
FOLGA_S = 60


class TokenRecusado(Exception):
    """A resposta do fornecedor não serve. A mensagem nunca traz segredos nem testemunhos."""


@dataclass(frozen=True)
class ConfigEntra:
    tenant: str
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str

    @property
    def _base(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant}"

    @property
    def emissor(self) -> str:
        return f"{self._base}/v2.0"

    @property
    def url_autorizacao(self) -> str:
        return f"{self._base}/oauth2/v2.0/authorize"

    @property
    def url_token(self) -> str:
        return f"{self._base}/oauth2/v2.0/token"

    @property
    def url_chaves(self) -> str:
        return f"{self._base}/discovery/v2.0/keys"


@dataclass(frozen=True)
class Identidade:
    oid: str          # imutável por conta no tenant
    email: str        # preferred_username: só serve para a primeira ligação


def config_do_ambiente(env: Mapping[str, str] | None = None) -> ConfigEntra | None:
    """None enquanto o SSO não estiver todo configurado."""
    e = env if env is not None else os.environ
    tenant = e.get("LACATONI_ENTRA_TENANT", "").strip()
    client_id = e.get("LACATONI_ENTRA_CLIENT_ID", "").strip()
    redirect = e.get("LACATONI_ENTRA_REDIRECT_URI", "").strip()
    segredo = ler_segredo("LACATONI_ENTRA_CLIENT_SECRET", e)
    if not (_TENANT.fullmatch(tenant) and client_id and redirect and segredo):
        return None
    return ConfigEntra(tenant, client_id, segredo, redirect)


def segredo_aleatorio() -> str:
    return secrets.token_urlsafe(32)


def desafio_pkce(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def url_de_autorizacao(cfg: ConfigEntra, *, state: str, nonce: str, verifier: str) -> str:
    return cfg.url_autorizacao + "?" + urllib.parse.urlencode({
        "client_id": cfg.client_id, "response_type": "code", "redirect_uri": cfg.redirect_uri,
        "response_mode": "query", "scope": "openid profile", "state": state, "nonce": nonce,
        "code_challenge": desafio_pkce(verifier), "code_challenge_method": "S256"})


class Fornecedor(Protocol):
    def trocar_codigo(self, cfg: ConfigEntra, codigo: str, verifier: str) -> str: ...
    def chave(self, cfg: ConfigEntra, token: str) -> Any: ...


class FornecedorEntra:
    def __init__(self) -> None:
        self._chaves: dict[str, jwt.PyJWKClient] = {}

    def trocar_codigo(self, cfg: ConfigEntra, codigo: str, verifier: str) -> str:
        dados = urllib.parse.urlencode({
            "grant_type": "authorization_code", "code": codigo, "code_verifier": verifier,
            "client_id": cfg.client_id, "client_secret": cfg.client_secret,
            "redirect_uri": cfg.redirect_uri}).encode()
        pedido = urllib.request.Request(cfg.url_token, data=dados,   # noqa: S310 - https fixo
                                        headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(pedido, timeout=_TEMPO_LIMITE_S) as resposta:  # noqa: S310
                corpo = json.load(resposta)
        except (OSError, ValueError) as exc:
            raise TokenRecusado(f"a troca do código falhou ({type(exc).__name__})") from None
        token = corpo.get("id_token") if isinstance(corpo, dict) else None
        if not isinstance(token, str):
            raise TokenRecusado("a resposta não traz id_token")
        return token

    def chave(self, cfg: ConfigEntra, token: str) -> Any:
        cliente = self._chaves.setdefault(
            cfg.url_chaves, jwt.PyJWKClient(cfg.url_chaves, cache_keys=True, timeout=_TEMPO_LIMITE_S))
        try:
            return cliente.get_signing_key_from_jwt(token).key
        except jwt.PyJWTError as exc:
            raise TokenRecusado(f"chave de assinatura indisponível ({type(exc).__name__})") from None


def validar_id_token(token: str, chave: Any, cfg: ConfigEntra, *, nonce: str) -> Identidade:
    try:
        c = jwt.decode(token, chave, algorithms=["RS256"], audience=cfg.client_id, issuer=cfg.emissor,
                       leeway=FOLGA_S, options={"require": ["exp", "iat", "aud", "iss"]})
    except (jwt.PyJWTError, TypeError, ValueError) as exc:
        raise TokenRecusado(f"id_token inválido ({type(exc).__name__})") from None
    if c.get("tid") != cfg.tenant:
        raise TokenRecusado("o id_token é de outro tenant")
    if not secrets.compare_digest(str(c.get("nonce", "")).encode(), nonce.encode()):
        raise TokenRecusado("o nonce não corresponde")
    oid, email = c.get("oid"), c.get("preferred_username")
    if not isinstance(oid, str) or not oid or not isinstance(email, str) or not email:
        raise TokenRecusado("o id_token não identifica a conta")
    return Identidade(oid, email)
