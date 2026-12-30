"""PE-214: o interruptor de emergência. Desligar uma função não pode exigir SQL à mão na base de produção."""
from __future__ import annotations

import psycopg
import pytest

from lacatoni_ops.platform import flags
from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.platform.flags import correr, is_enabled, set_flag
from tests.conftest import TEST_URL
from tests.helpers import novo_utilizador

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))


def email(conn: psycopg.Connection, *papeis: Papel) -> str:
    row = conn.execute("SELECT email FROM utilizador WHERE id = %s", (novo_utilizador(conn, *papeis).id,)).fetchone()
    assert row
    return str(row[0])


def test_an_administrator_turns_a_function_off_and_it_is_audited(conn: psycopg.Connection,
                                                                 capsys: pytest.CaptureFixture[str]) -> None:
    set_flag(conn, "llm.assistido", True, autor="teste")
    admin = email(conn, Papel.ADMINISTRACAO)
    assert correr(["--desligar", "llm.assistido", "--autor", admin]) == 0
    assert not is_enabled(conn, "llm.assistido")
    assert conn.execute("SELECT u.email, a.objeto_id, a.dados FROM auditoria a JOIN utilizador u ON u.id = a.utilizador_id"
                        " WHERE a.acao = 'flag_alterada'").fetchall() == [(admin, "llm.assistido", {"ativa": False})]
    assert correr(["--listar"]) == 0
    assert "llm.assistido" in capsys.readouterr().out


def test_only_an_active_administrator(conn: psycopg.Connection) -> None:
    set_flag(conn, "llm.assistido", True, autor="teste")
    inativo = email(conn, Papel.ADMINISTRACAO)
    conn.execute("UPDATE utilizador SET ativo = false WHERE email = %s", (inativo,))
    for autor in (email(conn, Papel.COMERCIAL), inativo, "ninguem@x.pt"):
        assert correr(["--desligar", "llm.assistido", "--autor", autor]) == 1
    assert is_enabled(conn, "llm.assistido")


@pytest.mark.parametrize("flag", ["sage.escrita", "sage.documento_pela_api"])
def test_only_the_superadmin_turns_on_writing_to_the_sage(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str], flag: str) -> None:
    admin = email(conn, Papel.ADMINISTRACAO)
    assert correr(["--ligar", flag, "--autor", admin]) == 1 and not is_enabled(conn, flag)
    assert "superadmin" in capsys.readouterr().err
    # o papel ainda não existe na base: outro papel faz aqui de superadmin
    monkeypatch.setattr(flags, "SUPERADMIN", Papel.PRODUCAO.value)
    chefe = email(conn, Papel.PRODUCAO)
    assert correr(["--ligar", flag, "--autor", admin]) == 1
    assert correr(["--ligar", flag, "--autor", chefe]) == 0 and is_enabled(conn, flag)
    assert correr(["--desligar", flag, "--autor", admin]) == 0 and not is_enabled(conn, flag)


def test_the_sku_guardrail_is_never_changed_here(conn: psycopg.Connection) -> None:
    assert correr(["--desligar", "sku.aprovacao_humana", "--autor", email(conn, Papel.ADMINISTRACAO)]) == 1
    assert is_enabled(conn, "sku.aprovacao_humana")


def test_an_unknown_flag_is_an_error(conn: psycopg.Connection) -> None:
    assert correr(["--desligar", "llm.asistido", "--autor", email(conn, Papel.ADMINISTRACAO)]) == 1
