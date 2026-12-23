"""PE-008 (login próprio, ADR-0005): palavra-passe para todos, segundo fator só para a administração."""
from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.platform import acesso, totp
from lacatoni_ops.platform.authz import Papel, Utilizador
from lacatoni_ops.platform.utilizadores import atualizar, correr
from lacatoni_ops.web import criar_app
from tests.conftest import TEST_URL
from tests.helpers import novo_utilizador

pytestmark = pytest.mark.db
CSRF = {"X-Requested-With": "lacatoni"}
SENHA = "cavalo correto bateria"
AGORA = 1_800_000_010.0


@pytest.fixture
def api(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    monkeypatch.delenv("LACATONI_DEV_LOGIN", raising=False)
    monkeypatch.setattr(acesso, "agora", lambda: AGORA)
    return TestClient(criar_app())


@pytest.fixture
def chefe(conn: psycopg.Connection) -> Utilizador:
    return novo_utilizador(conn, Papel.ADMINISTRACAO)


def pessoa(conn: psycopg.Connection, email: str, *papeis: Papel, senha: str | None = SENHA) -> Utilizador:
    u = novo_utilizador(conn, *papeis)
    conn.execute("UPDATE utilizador SET email = %s WHERE id = %s", (email, u.id))
    if senha:
        acesso.definir_senha(conn, token=acesso.criar_convite(conn, utilizador_id=u.id, autor=None), senha=senha)
    return u


def entrar(api: TestClient, email: str, senha: str = SENHA) -> Any:
    return api.post("/api/auth/entrar", json={"email": email, "senha": senha}, headers=CSRF)


def confirmar(api: TestClient, desafio: str, codigo: str) -> Any:
    return api.post("/api/auth/segundo-fator", json={"desafio": desafio, "codigo": codigo}, headers=CSRF)


def admin_com_2fa(api: TestClient, email: str) -> str:
    """Entra pela primeira vez, configura a app autenticadora e sai. Devolve o segredo."""
    r = entrar(api, email).json()
    assert r["configurar"]
    assert confirmar(api, r["desafio"], totp.codigo(r["segredo"], AGORA)).status_code == 200
    assert api.post("/api/auth/sair", headers=CSRF).status_code == 204
    return str(r["segredo"])


# ------------------------------------------------------------------ palavra-passe
def test_an_invited_user_sets_a_password_and_signs_in(api: TestClient, conn: psycopg.Connection,
                                                      chefe: Utilizador) -> None:
    ana = pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL, senha=None)
    token = acesso.criar_convite(conn, utilizador_id=ana.id, autor=chefe)
    assert entrar(api, "ana@lacatoni.pt").status_code == 401                 # ainda sem palavra-passe
    corpo = {"token": token, "senha": SENHA}
    assert api.post("/api/auth/definir-senha", json={**corpo, "senha": "curta"}, headers=CSRF).status_code == 422
    assert api.post("/api/auth/definir-senha", json=corpo, headers=CSRF).status_code == 204
    assert api.post("/api/auth/definir-senha", json=corpo, headers=CSRF).status_code == 410   # uso único
    errada, desconhecido = entrar(api, "ana@lacatoni.pt", "outra coisa qualquer"), entrar(api, "ninguem@x.pt")
    assert errada.status_code == desconhecido.status_code == 401
    assert errada.json()["erro"] == desconhecido.json()["erro"]                # não diz se o email existe
    r = entrar(api, " Ana@Lacatoni.PT ")
    assert r.status_code == 200 and r.json() == {"segundo_fator": False}
    assert api.get("/api/me").json()["id"] == ana.id
    row = conn.execute("SELECT senha_hash FROM utilizador WHERE id = %s", (ana.id,)).fetchone()
    assert row and row[0].startswith("scrypt$") and SENHA not in row[0]


def test_an_invite_expires_and_a_new_one_replaces_the_old(api: TestClient, conn: psycopg.Connection,
                                                          chefe: Utilizador) -> None:
    ana = pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL, senha=None)
    velho = acesso.criar_convite(conn, utilizador_id=ana.id, autor=chefe)
    novo = acesso.criar_convite(conn, utilizador_id=ana.id, autor=chefe)
    with pytest.raises(acesso.ConviteInvalido):
        acesso.definir_senha(conn, token=velho, senha=SENHA)
    conn.execute("UPDATE convite SET expira_em = now() - interval '1 second'")
    with pytest.raises(acesso.ConviteInvalido):
        acesso.definir_senha(conn, token=novo, senha=SENHA)
    with pytest.raises(acesso.ConviteInvalido):
        acesso.definir_senha(conn, token=secrets.token_urlsafe(32), senha=SENHA)
    assert conn.execute("SELECT count(*) FROM convite WHERE token_hash IN (%s, %s)", (velho, novo)).fetchone() == (0,)


def test_a_new_password_ends_the_old_sessions(api: TestClient, conn: psycopg.Connection, chefe: Utilizador) -> None:
    ana = pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL)
    entrar(api, "ana@lacatoni.pt")
    acesso.definir_senha(conn, token=acesso.criar_convite(conn, utilizador_id=ana.id, autor=chefe),
                         senha="outra frase bem comprida")
    assert api.get("/api/me").status_code == 401
    assert entrar(api, "ana@lacatoni.pt").status_code == 401
    assert entrar(api, "ana@lacatoni.pt", "outra frase bem comprida").status_code == 200


def test_repeated_failures_lock_the_account_for_a_while(api: TestClient, conn: psycopg.Connection) -> None:
    pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL)
    for _ in range(acesso.FALHAS_MAX):
        assert entrar(api, "ana@lacatoni.pt", "tentativa errada").status_code == 401
    assert entrar(api, "ana@lacatoni.pt").status_code == 429                   # nem com a certa
    for _ in range(acesso.FALHAS_MAX):
        entrar(api, "ninguem@lacatoni.pt", "tentativa errada")
    assert entrar(api, "ninguem@lacatoni.pt").status_code == 429               # um email que não existe responde igual
    conn.execute("UPDATE tentativa_login SET em = em - interval '16 minutes'")
    assert entrar(api, "ana@lacatoni.pt").status_code == 200


def test_many_failures_from_one_address_are_slowed_down(api: TestClient, conn: psycopg.Connection) -> None:
    pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL)
    for i in range(acesso.FALHAS_MAX_IP):
        entrar(api, f"pessoa{i}@lacatoni.pt", "tentativa errada")
    assert entrar(api, "ana@lacatoni.pt").status_code == 429


def test_an_inactive_user_cannot_sign_in(api: TestClient, conn: psycopg.Connection, chefe: Utilizador) -> None:
    ana = pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL)
    entrar(api, "ana@lacatoni.pt")
    atualizar(conn, utilizador_id=ana.id, autor=chefe, ativo=False)
    assert api.get("/api/me").status_code == 401
    assert entrar(api, "ana@lacatoni.pt").status_code == 401
    with pytest.raises(acesso.ConviteInvalido):
        acesso.definir_senha(conn, token=acesso.criar_convite(conn, utilizador_id=ana.id, autor=chefe), senha=SENHA)


# ------------------------------------------------------------------ segundo fator (administração)
def test_an_administrator_sets_up_the_authenticator_on_the_first_login(api: TestClient,
                                                                       conn: psycopg.Connection) -> None:
    rui = pessoa(conn, "rui@lacatoni.pt", Papel.ADMINISTRACAO)
    r = entrar(api, "rui@lacatoni.pt")
    corpo = r.json()
    assert r.status_code == 200 and corpo["segundo_fator"] and corpo["configurar"]
    assert corpo["uri"].startswith("otpauth://totp/Lacatoni:rui%40lacatoni.pt?")
    assert corpo["qr"].startswith("data:image/svg+xml;base64,")                 # para ler com a câmara
    assert api.get("/api/me").status_code == 401                               # ainda sem sessão
    assert confirmar(api, corpo["desafio"], "000000").status_code == 401
    ok = confirmar(api, corpo["desafio"], totp.codigo(corpo["segredo"], AGORA))
    codigos = ok.json()["codigos_recuperacao"]
    assert ok.status_code == 200 and len(codigos) == 10 and len(set(codigos)) == 10
    assert api.get("/api/me").json()["id"] == rui.id
    guardado = conn.execute("SELECT u::text FROM utilizador u WHERE id = %s", (rui.id,)).fetchone()
    assert guardado and corpo["segredo"] not in guardado[0]                   # o segredo não fica na base
    assert all(c not in str(conn.execute("SELECT array_agg(codigo_hash) FROM codigo_recuperacao").fetchone())
               for c in codigos)


def test_an_administrator_signs_in_with_a_fresh_code(api: TestClient, conn: psycopg.Connection,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    pessoa(conn, "rui@lacatoni.pt", Papel.ADMINISTRACAO)
    segredo = admin_com_2fa(api, "rui@lacatoni.pt")
    r = entrar(api, "rui@lacatoni.pt").json()
    assert r["segundo_fator"] and not r["configurar"] and "segredo" not in r and "uri" not in r and "qr" not in r
    assert confirmar(api, r["desafio"], totp.codigo(segredo, AGORA)).status_code == 401   # já foi usado
    monkeypatch.setattr(acesso, "agora", lambda: AGORA + 30)
    ok = confirmar(api, r["desafio"], totp.codigo(segredo, AGORA + 30))
    assert ok.status_code == 200 and ok.json() == {"codigos_recuperacao": None}
    assert api.get("/api/me").status_code == 200


def test_a_recovery_code_works_once(api: TestClient, conn: psycopg.Connection) -> None:
    pessoa(conn, "rui@lacatoni.pt", Papel.ADMINISTRACAO)
    r = entrar(api, "rui@lacatoni.pt").json()
    codigos = confirmar(api, r["desafio"], totp.codigo(r["segredo"], AGORA)).json()["codigos_recuperacao"]
    api.post("/api/auth/sair", headers=CSRF)
    d = entrar(api, "rui@lacatoni.pt").json()["desafio"]
    assert confirmar(api, d, codigos[0].lower()).status_code == 200
    api.post("/api/auth/sair", headers=CSRF)
    d = entrar(api, "rui@lacatoni.pt").json()["desafio"]
    assert confirmar(api, d, codigos[0]).status_code == 401


def test_the_second_step_is_single_use_short_and_limited(api: TestClient, conn: psycopg.Connection) -> None:
    pessoa(conn, "rui@lacatoni.pt", Papel.ADMINISTRACAO)
    r = entrar(api, "rui@lacatoni.pt").json()
    certo = totp.codigo(r["segredo"], AGORA)
    for _ in range(acesso.TENTATIVAS_2FA):
        assert confirmar(api, r["desafio"], "000000").status_code == 401
    assert confirmar(api, r["desafio"], certo).status_code == 401              # o desafio morreu
    r = entrar(api, "rui@lacatoni.pt").json()
    conn.execute("UPDATE desafio_login SET criado_em = now() - interval '6 minutes'")
    assert confirmar(api, r["desafio"], totp.codigo(r["segredo"], AGORA)).status_code == 401
    r = entrar(api, "rui@lacatoni.pt").json()
    assert confirmar(api, r["desafio"], totp.codigo(r["segredo"], AGORA)).status_code == 200
    assert confirmar(api, r["desafio"], totp.codigo(r["segredo"], AGORA)).status_code == 401


def test_who_becomes_administrator_sets_up_the_second_factor_next_time(
        api: TestClient, conn: psycopg.Connection, chefe: Utilizador) -> None:
    ana = pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL)
    assert entrar(api, "ana@lacatoni.pt").json() == {"segundo_fator": False}
    atualizar(conn, utilizador_id=ana.id, autor=chefe, papeis=["comercial", "administracao"])
    assert api.get("/api/me").status_code == 401                               # a promoção acaba as sessões
    assert entrar(api, "ana@lacatoni.pt").json()["configurar"]


def test_an_administrator_resets_the_second_factor_of_another(api: TestClient, conn: psycopg.Connection,
                                                              chefe: Utilizador) -> None:
    rui = pessoa(conn, "rui@lacatoni.pt", Papel.ADMINISTRACAO)
    admin_com_2fa(api, "rui@lacatoni.pt")
    r = entrar(api, "rui@lacatoni.pt").json()
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    with pytest.raises(acesso.Recusado):
        acesso.repor_segundo_fator(conn, utilizador_id=rui.id, autor=ana)
    acesso.repor_segundo_fator(conn, utilizador_id=rui.id, autor=chefe)
    assert confirmar(api, r["desafio"], "000000").status_code == 401
    assert entrar(api, "rui@lacatoni.pt").json()["configurar"]
    assert conn.execute("SELECT count(*) FROM codigo_recuperacao WHERE utilizador_id = %s", (rui.id,)).fetchone() == (0,)
    assert conn.execute("SELECT acao FROM auditoria WHERE objeto_id = %s ORDER BY id DESC LIMIT 1",
                        (str(rui.id),)).fetchone() == ("segundo_fator_reposto",)


# ------------------------------------------------------------------ sessões
def test_changes_with_a_session_need_the_app_header(api: TestClient, conn: psycopg.Connection) -> None:
    pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL)
    assert api.post("/api/auth/entrar", json={"email": "ana@lacatoni.pt", "senha": SENHA}).status_code == 403
    entrar(api, "ana@lacatoni.pt")
    assert api.get("/api/me").status_code == 200
    assert api.post("/api/auth/sair").status_code == 403


def test_logout_ends_the_session_on_the_server(api: TestClient, conn: psycopg.Connection) -> None:
    pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL)
    entrar(api, "ana@lacatoni.pt")
    token = api.cookies["lacatoni_sessao"]
    assert api.post("/api/auth/sair", headers=CSRF).status_code == 204
    api.cookies.set("lacatoni_sessao", token)                                  # cookie guardado por alguém
    assert api.get("/api/me").status_code == 401


def test_the_session_expires(api: TestClient, conn: psycopg.Connection) -> None:
    pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL)
    entrar(api, "ana@lacatoni.pt")
    conn.execute("UPDATE sessao SET expira_em = now() - interval '1 second'")
    assert api.get("/api/me").status_code == 401


def test_https_uses_a_secure_host_cookie(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch,
                                         tmp_path: Path) -> None:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    monkeypatch.setenv("LACATONI_HTTPS", "1")
    pessoa(conn, "ana@lacatoni.pt", Papel.COMERCIAL)
    api = TestClient(criar_app(), base_url="https://testserver")
    r = entrar(api, "ana@lacatoni.pt")
    cookie = next(c for c in r.headers.get_list("set-cookie") if c.startswith("__Host-lacatoni_sessao="))
    assert "Secure" in cookie and "HttpOnly" in cookie and "Path=/" in cookie and "Domain" not in cookie
    assert api.get("/api/me").status_code == 200


def test_login_screen_knows_whether_the_development_login_is_on(api: TestClient,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    assert api.get("/api/auth/estado").json() == {"dev": False}
    monkeypatch.setenv("LACATONI_DEV_LOGIN", "1")
    assert api.get("/api/auth/estado").json() == {"dev": True}


# ------------------------------------------------------------------ administração
def test_the_administration_hands_out_access_links(api: TestClient, conn: psycopg.Connection) -> None:
    pessoa(conn, "chefe@lacatoni.pt", Papel.ADMINISTRACAO)
    r = entrar(api, "chefe@lacatoni.pt").json()
    confirmar(api, r["desafio"], totp.codigo(r["segredo"], AGORA))
    novo = api.post("/api/utilizadores", json={"email": "teresa@lacatoni.pt", "nome": "Teresa", "papeis": ["comercial"]},
                    headers=CSRF).json()
    assert len(novo["convite"]) >= 32
    lista = {u["email"]: u for u in api.get("/api/utilizadores").json()}
    assert (lista["teresa@lacatoni.pt"]["senha"], lista["chefe@lacatoni.pt"]["senha"]) == (False, True)
    assert lista["chefe@lacatoni.pt"]["dois_fatores"] and not lista["teresa@lacatoni.pt"]["dois_fatores"]
    outro = api.post(f"/api/utilizadores/{novo['id']}/convite", headers=CSRF).json()["convite"]
    assert outro != novo["convite"]
    assert api.post(f"/api/utilizadores/{novo['id']}/repor-2fa", headers=CSRF).status_code == 204


def test_command_line_for_the_first_administrator_and_lost_access(conn: psycopg.Connection,
                                                                  capsys: pytest.CaptureFixture[str],
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    assert correr(["--admin", "primeiro@lacatoni.pt", "Primeiro"]) == 0
    link = re.search(r"#/definir/(\S+)", capsys.readouterr().out)
    assert link
    acesso.definir_senha(conn, token=link.group(1), senha=SENHA)
    assert correr(["--convite", "primeiro@lacatoni.pt"]) == 0
    assert "#/definir/" in capsys.readouterr().out
    assert correr(["--repor-2fa", "primeiro@lacatoni.pt"]) == 0
    assert correr(["--convite", "ninguem@lacatoni.pt"]) == 1
