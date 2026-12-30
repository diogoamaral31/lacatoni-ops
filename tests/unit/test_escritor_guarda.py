"""ADR-0006: com a conta `sa`, o escritor só aceita um INSERT em dbo.ARTIGOS e SELECTs."""
from __future__ import annotations

from pathlib import Path

import pytest

from lacatoni_ops.sage import SageError
from lacatoni_ops.sage.escritor import (
    ApiHTTP,
    assert_escrita_permitida,
    escritor_do_ambiente,
    insert_artigo,
    rodar_token,
)


@pytest.mark.parametrize("sql", [
    "SELECT NOME FROM dbo.ARTIGOS WHERE CODIGO = ?",
    "INSERT INTO dbo.ARTIGOS (CODIGO, NOME) VALUES (?, ?)",
    "insert into dbo.ARTIGOS ([CODIGO], [NOME], [PRODUCTCATEGORYCODE]) values (?, ?, ?)",
])
def test_allowed(sql: str) -> None:
    assert_escrita_permitida(sql)


@pytest.mark.parametrize("sql", [
    "DELETE FROM dbo.ARTIGOS",
    "UPDATE dbo.ARTIGOS SET NOME = 'x'",
    "INSERT INTO dbo.CLIENTES (CODIGO) VALUES (?)",
    "INSERT INTO dbo.ARTIGOS (CODIGO) VALUES (?); DROP TABLE dbo.ARTIGOS",
    "INSERT INTO dbo.ARTIGOS (CODIGO) SELECT CODIGO FROM dbo.CLIENTES",
    "INSERT INTO dbo.ARTIGOS (CODIGO) VALUES ('x')",
    "EXEC sp_who",
    "MERGE dbo.ARTIGOS AS a USING x ON 1=1 WHEN MATCHED THEN DELETE;",
])
def test_refused(sql: str) -> None:
    with pytest.raises(SageError):
        assert_escrita_permitida(sql)


def test_the_insert_is_built_only_from_safe_column_names() -> None:
    sql, valores = insert_artigo("26LC012", "26LC012", {"PRODUCTCATEGORYCODE": 3})
    assert sql == "INSERT INTO dbo.ARTIGOS ([CODIGO], [NOME], [PRODUCTCATEGORYCODE]) VALUES (?, ?, ?)"
    assert valores == ("26LC012", "26LC012", 3)
    for mau in ("NOME]; DROP TABLE x--", "a b", ""):
        with pytest.raises(SageError):
            insert_artigo("26LC012", "x", {mau: 1})


def test_the_writer_is_configured_from_the_environment(tmp_path: Path) -> None:
    ficheiro = tmp_path / "token"
    env = {"SAGE_CONN_STR": "DRIVER=x", "LACATONI_BRIDGE_URL": "https://app.lacatoni.pt/bridge/v0",
           "SAGE_ESCRITOR_TOKEN_FILE": str(ficheiro), "SAGE_ARTIGOS_COLUNAS": '{"PRODUCTCATEGORYCODE": 3}'}
    with pytest.raises(SageError, match="token"):
        escritor_do_ambiente(env, ficheiro_env=tmp_path / ".env")
    ficheiro.write_text("t0\n", encoding="utf-8")
    e = escritor_do_ambiente(env, ficheiro_env=tmp_path / ".env")
    assert e.colunas == {"PRODUCTCATEGORYCODE": 3} and isinstance(e.api, ApiHTTP) and e.api.token == "t0"  # noqa: S105
    for mau in ({"LACATONI_BRIDGE_URL": "http://app.lacatoni.pt"}, {"SAGE_ARTIGOS_COLUNAS": "[1]"},
                {"LACATONI_BRIDGE_URL": ""}):
        with pytest.raises(SageError):
            escritor_do_ambiente(env | mau, ficheiro_env=tmp_path / ".env")


def test_the_token_is_rotated_and_kept_on_disk(tmp_path: Path) -> None:
    ficheiro = tmp_path / "token"
    ficheiro.write_text("velho", encoding="utf-8")
    api = ApiHTTP("https://app.lacatoni.pt/bridge/v0", "velho")
    api.post = lambda caminho, corpo=None: (200, {"token": "novo"}) if caminho == "/token" else (500, None)  # type: ignore[method-assign]
    rodar_token(api, ficheiro)
    assert api.token == "novo" and ficheiro.read_text(encoding="utf-8") == "novo"  # noqa: S105
    api.post = lambda caminho, corpo=None: (401, None)  # type: ignore[method-assign]
    with pytest.raises(SageError):
        rodar_token(api, ficheiro)
    assert ficheiro.read_text(encoding="utf-8") == "novo"


def test_the_command_line_runs_one_cycle(capsys: pytest.CaptureFixture[str]) -> None:
    from lacatoni_ops.sage.__main__ import correr

    class Escritor:
        def ciclo(self) -> list[str]:
            return ["CONFIRMADO:26LC012", "FALHADO:transitorio:26LC012CO"]
    assert correr(["--escrever", "--uma-vez"], escritor=Escritor()) == 0      # type: ignore[arg-type]
    assert "1 confirmado(s), 1 falhado(s)" in capsys.readouterr().out
    assert correr(["--escrever", "--uma-vez"], env={}) == 1                    # sem configuração não arranca
    assert "LACATONI_BRIDGE_URL" in capsys.readouterr().err


@pytest.mark.parametrize("corpo", [b"HTTP/1.1 200 OK\r\nContent-Length: 50\r\n\r\n{", b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\n<html>"])
def test_a_broken_answer_from_the_app_is_an_error_the_writer_survives(corpo: bytes) -> None:
    import socket
    import threading

    from lacatoni_ops.sage.escritor import ApiHTTP
    s = socket.create_server(("127.0.0.1", 0))

    def servir() -> None:
        c, _ = s.accept()
        recebido = b""
        while not recebido.endswith(b"{}"):        # com o pedido por ler, o fecho seria um RST em vez da resposta
            recebido += c.recv(65536)
        c.sendall(corpo)
        c.close()
    t = threading.Thread(target=servir)
    t.start()
    try:
        with pytest.raises(SageError):
            ApiHTTP(f"http://localhost:{s.getsockname()[1]}", "t", tempo_limite=5).post("/lease")
    finally:
        t.join()
        s.close()
