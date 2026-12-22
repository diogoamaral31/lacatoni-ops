"""PE-008: gestão de utilizadores e papéis."""
from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from lacatoni_ops.platform.utilizadores import atualizar, correr, criar, listar
from lacatoni_ops.web import criar_app
from tests.conftest import TEST_URL
from tests.helpers import novo_utilizador

pytestmark = pytest.mark.db


@pytest.fixture
def api(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_DEV_LOGIN", "1")
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    return TestClient(criar_app())


@pytest.fixture
def admin(conn: psycopg.Connection) -> Utilizador:
    return novo_utilizador(conn, Papel.ADMINISTRACAO)


def como(u: Utilizador) -> dict[str, str]:
    return {"X-Utilizador": str(u.id)}


def auditados(conn: psycopg.Connection, uid: int) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT acao FROM auditoria WHERE objeto_tipo = 'utilizador' AND objeto_id = %s ORDER BY id", (str(uid),))]


def test_only_admin_manages_users(api: TestClient, conn: psycopg.Connection) -> None:
    comercial = novo_utilizador(conn, Papel.COMERCIAL)
    assert api.get("/api/utilizadores", headers=como(comercial)).status_code == 403
    r = api.post("/api/utilizadores", headers=como(comercial),
                 json={"email": "x@l.pt", "nome": "X", "papeis": ["administracao"]})
    assert r.status_code == 403
    assert api.patch(f"/api/utilizadores/{comercial.id}", headers=como(comercial),
                     json={"papeis": ["administracao"]}).status_code == 403
    assert conn.execute("SELECT count(*) FROM utilizador_papel WHERE papel = 'administracao'").fetchone() == (0,)


def test_admin_creates_lists_and_edits_users(api: TestClient, conn: psycopg.Connection, admin: Utilizador) -> None:
    r = api.post("/api/utilizadores", headers=como(admin),
                 json={"email": "  Ana.Silva@Lacatoni.PT ", "nome": " Ana ", "papeis": ["comercial"]})
    assert r.status_code == 201
    uid = r.json()["id"]
    ficha = next(u for u in api.get("/api/utilizadores", headers=como(admin)).json() if u["id"] == uid)
    assert ficha == {"id": uid, "email": "ana.silva@lacatoni.pt", "nome": "Ana", "ativo": True,
                     "papeis": ["comercial"], "senha": False, "dois_fatores": False}
    assert api.patch(f"/api/utilizadores/{uid}", headers=como(admin),
                     json={"nome": "Ana S.", "papeis": ["design", "planeamento"]}).status_code == 200
    ficha = next(u for u in api.get("/api/utilizadores", headers=como(admin)).json() if u["id"] == uid)
    assert ficha["nome"] == "Ana S." and ficha["papeis"] == ["design", "planeamento"]
    assert auditados(conn, uid) == ["utilizador_criado", "convite_criado", "utilizador_alterado"]


def test_deactivated_user_cannot_get_in(api: TestClient, conn: psycopg.Connection, admin: Utilizador) -> None:
    u = novo_utilizador(conn, Papel.COMERCIAL)
    assert api.get("/api/me", headers=como(u)).status_code == 200
    assert api.patch(f"/api/utilizadores/{u.id}", headers=como(admin), json={"ativo": False}).status_code == 200
    assert api.get("/api/me", headers=como(u)).status_code == 401


@pytest.mark.parametrize("corpo", [
    {"email": "sem-arroba", "nome": "A", "papeis": []},
    {"email": "a@l.pt", "nome": "  ", "papeis": []},
    {"email": "a@l.pt", "nome": "A", "papeis": ["chefe"]},
])
def test_invalid_data_is_refused(api: TestClient, admin: Utilizador, corpo: dict[str, object]) -> None:
    assert api.post("/api/utilizadores", headers=como(admin), json=corpo).status_code == 422


def test_duplicate_email_and_unknown_user(api: TestClient, admin: Utilizador) -> None:
    corpo = {"email": "a@l.pt", "nome": "A", "papeis": []}
    assert api.post("/api/utilizadores", headers=como(admin), json=corpo).status_code == 201
    assert api.post("/api/utilizadores", headers=como(admin), json={**corpo, "email": "A@L.PT"}).status_code == 409
    assert api.patch("/api/utilizadores/999999", headers=como(admin), json={"nome": "B"}).status_code == 404


@pytest.mark.parametrize("corpo", [{"ativo": False}, {"papeis": ["comercial"]}])
def test_admin_cannot_lock_themselves_out(api: TestClient, admin: Utilizador, corpo: dict[str, object]) -> None:
    assert api.patch(f"/api/utilizadores/{admin.id}", headers=como(admin), json=corpo).status_code == 403


def test_two_admins_cannot_remove_each_other(conn: psycopg.Connection, admin: Utilizador) -> None:
    outro = novo_utilizador(conn, Papel.ADMINISTRACAO)
    atualizar(conn, utilizador_id=outro.id, autor=admin, papeis=[])
    with pytest.raises(Recusado):   # `outro` ainda traz o papel antigo na sessão: a base é que conta
        atualizar(conn, utilizador_id=admin.id, autor=outro, papeis=[])
    with pytest.raises(Recusado):
        criar(conn, email="z@l.pt", nome="Z", papeis=[], autor=outro)
    assert [f.papeis for f in listar(conn) if f.id == admin.id] == [("administracao",)]


def test_first_admin_is_created_from_the_command_line(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    assert correr(["--admin", "Chefe@Lacatoni.pt", "Chefe"]) == 0
    assert [(f.email, f.papeis) for f in listar(conn)] == [("chefe@lacatoni.pt", ("administracao",))]
    assert correr(["--admin", "outro@lacatoni.pt", "Outro"]) == 1      # já há um: passa a ser pela app
    assert "já existe" in capsys.readouterr().err
    assert len(listar(conn)) == 1


def test_command_line_promotes_an_existing_user_when_there_is_no_admin(conn: psycopg.Connection,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    conn.execute("INSERT INTO utilizador (email, nome, ativo) VALUES ('a@l.pt', 'A', false)")
    assert correr(["--admin", "a@l.pt", "A"]) == 0
    assert [(f.ativo, f.papeis) for f in listar(conn)] == [(True, ("administracao",))]
