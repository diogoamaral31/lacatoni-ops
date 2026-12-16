"""PE-009 (decisão de 2026-12-16): liga-se ao Sage como o `sage_con` e o `lacatoni_sage`, com
`SAGE_CONN_STR` e pyodbc em modo de leitura."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from lacatoni_ops.sage import SageError, cadeia_de_ligacao, leitor_do_ambiente

CADEIA = "DRIVER={ODBC Driver 18 for SQL Server};SERVER=srv;UID=u;PWD=segredo-xyz;"


class FakeConn:
    def __init__(self) -> None:
        self.fechada = False

    def cursor(self) -> FakeConn:
        return self

    def execute(self, sql: str) -> None:
        pass

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [("A1", 3)]

    def close(self) -> None:
        self.fechada = True


def falso_pyodbc(monkeypatch: pytest.MonkeyPatch, connect: Any) -> None:
    monkeypatch.setitem(sys.modules, "pyodbc", SimpleNamespace(connect=connect))


def test_connection_string_comes_from_the_environment_or_a_secret_file(tmp_path: Path) -> None:
    nada = tmp_path / "nao-existe"
    assert cadeia_de_ligacao({"SAGE_CONN_STR": CADEIA}, ficheiro_env=nada) == CADEIA
    f = tmp_path / "sage"
    f.write_text(CADEIA + "\n", encoding="utf-8")
    assert cadeia_de_ligacao({"SAGE_CONN_STR_FILE": str(f)}, ficheiro_env=nada) == CADEIA


@pytest.mark.parametrize("linha", [f"SAGE_CONN_STR={CADEIA}", f'SAGE_CONN_STR="{CADEIA}"', f"SAGE_CONN_STR = '{CADEIA}'"])
def test_connection_string_is_read_from_dotenv_like_the_other_projects(tmp_path: Path, linha: str) -> None:
    f = tmp_path / ".env"
    f.write_text(f"# comentário\nOUTRA=1\n{linha}\n", encoding="utf-8-sig")
    assert cadeia_de_ligacao({}, ficheiro_env=f) == CADEIA
    assert cadeia_de_ligacao({"SAGE_CONN_STR": "do-ambiente"}, ficheiro_env=f) == "do-ambiente"


def test_missing_connection_string_is_explained(tmp_path: Path) -> None:
    with pytest.raises(SageError, match="SAGE_CONN_STR"):
        cadeia_de_ligacao({}, ficheiro_env=tmp_path / ".env")


def test_reader_connects_read_only_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    chamadas: list[tuple[str, dict[str, Any]]] = []
    ligacao = FakeConn()

    def connect(cadeia: str, **kw: Any) -> FakeConn:
        chamadas.append((cadeia, kw))
        return ligacao

    falso_pyodbc(monkeypatch, connect)
    assert [a.codigo for a in leitor_do_ambiente({"SAGE_CONN_STR": CADEIA}).artigos()] == ["A1"]
    assert chamadas == [(CADEIA, {"timeout": 30, "readonly": True})]
    assert ligacao.fechada


def test_connection_failure_never_repeats_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    def connect(cadeia: str, **kw: Any) -> None:
        raise RuntimeError(f"falhou com {cadeia}")

    falso_pyodbc(monkeypatch, connect)
    with pytest.raises(SageError) as e:
        leitor_do_ambiente({"SAGE_CONN_STR": CADEIA}).clientes()
    assert "segredo-xyz" not in str(e.value) and e.value.__cause__ is None and e.value.__suppress_context__


def test_missing_driver_package_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pyodbc", None)
    with pytest.raises(SageError, match="pyodbc"):
        leitor_do_ambiente({"SAGE_CONN_STR": CADEIA}).artigos()
