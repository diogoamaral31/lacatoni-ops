"""PE-008 / ADR-0001: login com conta Microsoft (OpenID Connect), contra um fornecedor falso."""
from __future__ import annotations

import base64
import hashlib
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from lacatoni_ops.platform.authz import Papel, Utilizador
from lacatoni_ops.platform.oidc import ConfigEntra, TokenRecusado
from lacatoni_ops.platform.utilizadores import atualizar
from lacatoni_ops.web import auth, criar_app
from tests.conftest import TEST_URL
from tests.helpers import novo_utilizador

pytestmark = pytest.mark.db
TENANT, CLIENTE = "11111111-2222-3333-4444-555555555555", "app-lacatoni"
CSRF = {"X-Requested-With": "lacatoni"}
CHAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OUTRA_CHAVE = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FornecedorFalso:
    def __init__(self) -> None:
        self.claims: dict[str, Any] = {}
        self.chave_de_assinatura: Any = CHAVE
        self.algoritmo = "RS256"
        self.verifier = ""
        self.falha = False

    def trocar_codigo(self, cfg: ConfigEntra, codigo: str, verifier: str) -> str:
        if self.falha:
            raise TokenRecusado("o fornecedor recusou o código")
        self.verifier = verifier
        chave = None if self.algoritmo == "none" else self.chave_de_assinatura
        return jwt.encode(self.claims, chave, algorithm=self.algoritmo)

    def chave(self, cfg: ConfigEntra, token: str) -> Any:
        return CHAVE.public_key()


def ambiente(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, origem: str) -> FornecedorFalso:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    monkeypatch.delenv("LACATONI_DEV_LOGIN", raising=False)
    monkeypatch.setenv("LACATONI_ENTRA_TENANT", TENANT)
    monkeypatch.setenv("LACATONI_ENTRA_CLIENT_ID", CLIENTE)
    monkeypatch.setenv("LACATONI_ENTRA_CLIENT_SECRET", "segredo-do-cliente")
    monkeypatch.setenv("LACATONI_ENTRA_REDIRECT_URI", origem + "/api/auth/callback")
    falso = FornecedorFalso()
    monkeypatch.setattr(auth, "fornecedor", lambda: falso)
    return falso


@pytest.fixture
def sso(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[TestClient, FornecedorFalso]:
    falso = ambiente(monkeypatch, tmp_path, "http://testserver")
    return TestClient(criar_app()), falso


@pytest.fixture
def ana(conn: psycopg.Connection) -> Utilizador:
    u = novo_utilizador(conn, Papel.ADMINISTRACAO, Papel.COMERCIAL)
    conn.execute("UPDATE utilizador SET email = 'ana@lacatoni.pt', nome = 'Ana' WHERE id = %s", (u.id,))
    return u


def comecar(api: TestClient) -> dict[str, str]:
    r = api.get("/api/auth/login", follow_redirects=False)
    assert r.status_code == 303
    url = urlsplit(r.headers["location"])
    assert url.netloc == "login.microsoftonline.com" and url.path == f"/{TENANT}/oauth2/v2.0/authorize"
    return {k: v[0] for k, v in parse_qs(url.query).items()}


def claims(nonce: str, **outros: Any) -> dict[str, Any]:
    agora = int(time.time())
    base = {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "aud": CLIENTE, "tid": TENANT,
            "oid": "oid-ana", "preferred_username": "Ana@Lacatoni.pt", "name": "Ana", "nonce": nonce,
            "iat": agora, "exp": agora + 600}
    return {k: v for k, v in {**base, **outros}.items() if v is not None}


def entrar(api: TestClient, falso: FornecedorFalso, **outros: Any) -> Any:
    p = comecar(api)
    falso.claims = claims(p["nonce"], **outros)
    return api.get(f"/api/auth/callback?code=abc&state={p['state']}", follow_redirects=False)


def test_known_user_signs_in_with_pkce_and_gets_a_session(sso: tuple[TestClient, FornecedorFalso],
                                                          conn: psycopg.Connection, ana: Utilizador) -> None:
    api, falso = sso
    p = comecar(api)
    assert p["response_type"] == "code" and p["client_id"] == CLIENTE and p["code_challenge_method"] == "S256"
    assert set(p["scope"].split()) == {"openid", "profile"}
    assert p["redirect_uri"] == "http://testserver/api/auth/callback"
    falso.claims = claims(p["nonce"])
    r = api.get(f"/api/auth/callback?code=abc&state={p['state']}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    desafio = base64.urlsafe_b64encode(hashlib.sha256(falso.verifier.encode()).digest()).rstrip(b"=").decode()
    assert desafio == p["code_challenge"]
    cookie = next(c for c in r.headers.get_list("set-cookie") if c.startswith("lacatoni_sessao="))
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    assert api.get("/api/me").json()["id"] == ana.id
    assert conn.execute("SELECT entra_oid FROM utilizador WHERE id = %s", (ana.id,)).fetchone() == ("oid-ana",)
    token = cookie.split(";")[0].split("=", 1)[1]
    assert conn.execute("SELECT count(*) FROM sessao WHERE token_hash = %s", (token,)).fetchone() == (0,)  # só o hash


@pytest.mark.parametrize("caso", ["desconhecido", "inativo"])
def test_who_has_no_active_account_stays_out(sso: tuple[TestClient, FornecedorFalso], conn: psycopg.Connection,
                                             ana: Utilizador, caso: str) -> None:
    api, falso = sso
    if caso == "inativo":
        conn.execute("UPDATE utilizador SET ativo = false WHERE id = %s", (ana.id,))
    r = entrar(api, falso, preferred_username="ana@lacatoni.pt" if caso == "inativo" else "estranho@lacatoni.pt")
    assert r.headers["location"] == "/?erro=sem-acesso"
    assert api.get("/api/me").status_code == 401
    assert conn.execute("SELECT count(*) FROM sessao").fetchone() == (0,)


def test_after_the_first_login_the_identity_counts_not_the_email(sso: tuple[TestClient, FornecedorFalso],
                                                                 conn: psycopg.Connection, ana: Utilizador) -> None:
    api, falso = sso
    assert entrar(api, falso).headers["location"] == "/"
    api.cookies.clear()
    assert entrar(api, falso, preferred_username="ana.silva@lacatoni.pt").headers["location"] == "/"
    api.cookies.clear()
    assert entrar(api, falso, oid="oid-de-outra-pessoa").headers["location"] == "/?erro=sem-acesso"


@pytest.mark.parametrize("outros", [
    {"aud": "outra-app"}, {"iss": "https://login.microsoftonline.com/outro/v2.0"}, {"tid": "outro-tenant"},
    {"nonce": "repetido"}, {"exp": int(time.time()) - 3600}, {"exp": None}, {"oid": None},
    {"preferred_username": None}])
def test_bad_claims_are_refused(sso: tuple[TestClient, FornecedorFalso], ana: Utilizador,
                                outros: dict[str, Any]) -> None:
    api, falso = sso
    p = comecar(api)
    falso.claims = claims(p["nonce"])
    for chave, valor in outros.items():
        if valor is None:
            falso.claims.pop(chave)
        else:
            falso.claims[chave] = valor
    r = api.get(f"/api/auth/callback?code=abc&state={p['state']}", follow_redirects=False)
    assert r.headers["location"] == "/?erro=recusado"
    assert api.get("/api/me").status_code == 401


@pytest.mark.parametrize(("chave", "algoritmo"), [(OUTRA_CHAVE, "RS256"), (None, "none"), ("x" * 40, "HS256")])
def test_tokens_not_signed_by_the_provider_are_refused(sso: tuple[TestClient, FornecedorFalso], ana: Utilizador,
                                                       chave: Any, algoritmo: str) -> None:
    api, falso = sso
    falso.chave_de_assinatura, falso.algoritmo = chave, algoritmo
    assert entrar(api, falso).headers["location"] == "/?erro=recusado"


def test_provider_failure_is_reported_without_a_session(sso: tuple[TestClient, FornecedorFalso],
                                                        ana: Utilizador) -> None:
    api, falso = sso
    falso.falha = True
    assert entrar(api, falso).headers["location"] == "/?erro=recusado"


def test_state_is_bound_to_the_browser_single_use_and_short_lived(
        sso: tuple[TestClient, FornecedorFalso], conn: psycopg.Connection, ana: Utilizador) -> None:
    api, falso = sso
    p = comecar(api)
    falso.claims = claims(p["nonce"])
    url = f"/api/auth/callback?code=abc&state={p['state']}"
    outro_browser = TestClient(api.app)
    assert outro_browser.get(url, follow_redirects=False).headers["location"] == "/?erro=recusado"
    assert api.get(url, follow_redirects=False).headers["location"] == "/"
    api.cookies.clear()
    api.cookies.set("lacatoni_login", p["state"])
    assert api.get(url, follow_redirects=False).headers["location"] == "/?erro=recusado"      # já usado
    api.cookies.clear()
    q = comecar(api)
    conn.execute("UPDATE login_pendente SET criada_em = now() - interval '11 minutes'")
    falso.claims = claims(q["nonce"])
    r = api.get(f"/api/auth/callback?code=abc&state={q['state']}", follow_redirects=False)
    assert r.headers["location"] == "/?erro=recusado"
    assert api.get("/api/auth/callback?error=access_denied", follow_redirects=False).headers["location"] \
        == "/?erro=recusado"


def test_changes_with_a_session_need_the_app_header(sso: tuple[TestClient, FornecedorFalso],
                                                    ana: Utilizador) -> None:
    api, falso = sso
    entrar(api, falso)
    corpo = {"email": "novo@lacatoni.pt", "nome": "Novo", "papeis": []}
    assert api.get("/api/utilizadores").status_code == 200
    assert api.post("/api/utilizadores", json=corpo).status_code == 403
    assert api.post("/api/utilizadores", json=corpo, headers=CSRF).status_code == 201


def test_logout_ends_the_session_on_the_server(sso: tuple[TestClient, FornecedorFalso],
                                               conn: psycopg.Connection, ana: Utilizador) -> None:
    api, falso = sso
    entrar(api, falso)
    token = api.cookies["lacatoni_sessao"]
    assert api.post("/api/auth/sair").status_code == 403
    assert api.post("/api/auth/sair", headers=CSRF).status_code == 204
    api.cookies.set("lacatoni_sessao", token)                      # cookie guardado por alguém
    assert api.get("/api/me").status_code == 401


def test_session_expires_and_deactivation_is_immediate(sso: tuple[TestClient, FornecedorFalso],
                                                       conn: psycopg.Connection, ana: Utilizador) -> None:
    api, falso = sso
    entrar(api, falso)
    conn.execute("UPDATE sessao SET expira_em = now() - interval '1 second'")
    assert api.get("/api/me").status_code == 401
    conn.execute("UPDATE sessao SET expira_em = now() + interval '1 hour'")
    assert api.get("/api/me").status_code == 200
    conn.execute("UPDATE utilizador SET ativo = false WHERE id = %s", (ana.id,))
    assert api.get("/api/me").status_code == 401


def test_deactivating_in_the_app_ends_sessions_and_unlinks_the_account(
        sso: tuple[TestClient, FornecedorFalso], conn: psycopg.Connection, ana: Utilizador) -> None:
    api, falso = sso
    entrar(api, falso)
    chefe = novo_utilizador(conn, Papel.ADMINISTRACAO)
    atualizar(conn, utilizador_id=ana.id, autor=chefe, ativo=False)
    atualizar(conn, utilizador_id=ana.id, autor=chefe, ativo=True)
    assert api.get("/api/me").status_code == 401                        # a sessão antiga não volta
    api.cookies.clear()
    assert entrar(api, falso, oid="oid-conta-nova").headers["location"] == "/"


def test_https_uses_a_secure_host_cookie(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch,
                                         tmp_path: Path, ana: Utilizador) -> None:
    falso = ambiente(monkeypatch, tmp_path, "https://testserver")
    api = TestClient(criar_app(), base_url="https://testserver")
    r = entrar(api, falso)
    cookie = next(c for c in r.headers.get_list("set-cookie") if c.startswith("__Host-lacatoni_sessao="))
    assert "Secure" in cookie and "Path=/" in cookie and "Domain" not in cookie
    assert api.get("/api/me").status_code == 200


def test_login_screen_knows_what_is_available(sso: tuple[TestClient, FornecedorFalso],
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    api, _ = sso
    assert api.get("/api/auth/estado").json() == {"sso": True, "dev": False}
    monkeypatch.delenv("LACATONI_ENTRA_TENANT")
    assert api.get("/api/auth/estado").json() == {"sso": False, "dev": False}
    assert api.get("/api/auth/login", follow_redirects=False).status_code == 404
