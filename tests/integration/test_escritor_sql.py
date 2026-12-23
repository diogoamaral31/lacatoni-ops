"""ADR-0006 / PE-012: o escritor SQL pede os comandos à API como a Bridge pedia, cria só artigos com um INSERT em
`dbo.ARTIGOS` e responde com a taxonomia de erros do contrato. O Sage aqui é um SQLite em memória."""
from __future__ import annotations

import sqlite3
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import sage
from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.sage.escritor import Escritor
from tests.helpers import novo_utilizador
from tests.integration.test_faturacao import produzida
from tests.integration.test_web_api import api
from tests.sage_falso import ligar_escrita

pytestmark = pytest.mark.db
__all__ = ["api"]


class ApiPorTestClient:
    def __init__(self, cliente: TestClient, token: str) -> None:
        self.cliente, self.token = cliente, token

    def post(self, caminho: str, corpo: dict[str, Any] | None = None) -> tuple[int, Any]:
        r = self.cliente.post(f"/bridge/v0{caminho}", json=corpo or {}, headers={"Authorization": f"Bearer {self.token}"})
        return r.status_code, (r.json() if r.content else None)


class SageFalso:
    """dbo.ARTIGOS num SQLite. `partir_no_commit` simula a ligação a cair depois de o COMMIT seguir."""

    def __init__(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.execute("ATTACH ':memory:' AS dbo")
        self.db.execute("CREATE TABLE dbo.ARTIGOS (CODIGO TEXT PRIMARY KEY, NOME TEXT NOT NULL,"
                        " PRODUCTCATEGORYCODE INTEGER NOT NULL)")
        self.db.commit()
        self.partir_no_commit = False
        self.sql: list[str] = []

    def abrir(self) -> Any:
        sage_falso = self

        class Ligacao:
            def cursor(self) -> Any:
                cur = sage_falso.db.cursor()

                class Cursor:
                    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
                        sage_falso.sql.append(sql)
                        return cur.execute(sql, params)

                    def fetchone(self) -> Any:
                        return cur.fetchone()

                    def fetchall(self) -> Any:
                        return cur.fetchall()
                return Cursor()

            def commit(self) -> None:
                sage_falso.db.commit()
                if sage_falso.partir_no_commit:
                    raise sqlite3.OperationalError("a ligação caiu")

            def rollback(self) -> None:
                sage_falso.db.rollback()

            def close(self) -> None:
                pass
        return Ligacao()

    def artigos(self) -> dict[str, tuple[str, int]]:
        return {c: (n, k) for c, n, k in self.db.execute("SELECT CODIGO, NOME, PRODUCTCATEGORYCODE FROM dbo.ARTIGOS")}


@pytest.fixture
def montagem(api: TestClient, conn: psycopg.Connection,
             monkeypatch: pytest.MonkeyPatch) -> tuple[Escritor, SageFalso, int]:
    ligar_escrita(conn, monkeypatch)
    pid, _ = produzida(conn)
    assert sage.sincronizar_comandos(conn, pid).criados == 5
    token = sage.criar_dispositivo(conn, nome="escritor", autor=novo_utilizador(conn, Papel.ADMINISTRACAO))
    falso = SageFalso()
    return Escritor(api=ApiPorTestClient(api, token), abrir=falso.abrir, colunas={"PRODUCTCATEGORYCODE": 3}), falso, pid


def estados(conn: psycopg.Connection, pid: int) -> list[str]:
    return [e for (e,) in conn.execute("SELECT estado FROM sage_comando WHERE proposta_id = %s ORDER BY seq", (pid,))]


def test_the_writer_creates_the_articles_and_confirms_them(montagem: tuple[Escritor, SageFalso, int],
                                                           conn: psycopg.Connection) -> None:
    escritor, falso, pid = montagem
    feitos = escritor.ciclo()
    assert len(feitos) == 5 and all(f.startswith("CONFIRMADO:") for f in feitos)
    assert estados(conn, pid) == ["CONFIRMADO"] * 5
    artigos = falso.artigos()
    assert len(artigos) == 5 and {k for _, k in artigos.values()} == {3}
    assert all(n == c for c, (n, _) in artigos.items())                         # sem descrição: o nome é o código
    assert {s.split()[0].upper() for s in falso.sql} <= {"SELECT", "INSERT"}
    assert conn.execute("SELECT count(*) FROM sage_heartbeat").fetchone() == (1,)
    assert escritor.ciclo() == []                                               # nada mais para fazer


def test_an_article_already_in_the_sage_is_confirmed_without_writing(montagem: tuple[Escritor, SageFalso, int],
                                                                     conn: psycopg.Connection) -> None:
    escritor, falso, pid = montagem
    primeiro = conn.execute("SELECT referencia FROM sage_comando WHERE proposta_id = %s ORDER BY seq LIMIT 1",
                            (pid,)).fetchone()
    assert primeiro
    falso.db.execute("INSERT INTO dbo.ARTIGOS VALUES (?, ?, 3)", (primeiro[0], primeiro[0]))
    falso.db.commit()
    assert all(f.startswith("CONFIRMADO:") for f in escritor.ciclo())
    assert len(falso.artigos()) == 5


def test_the_same_code_with_another_name_is_a_definitive_collision(montagem: tuple[Escritor, SageFalso, int],
                                                                   conn: psycopg.Connection) -> None:
    escritor, falso, pid = montagem
    primeiro = conn.execute("SELECT referencia FROM sage_comando WHERE proposta_id = %s ORDER BY seq LIMIT 1",
                            (pid,)).fetchone()
    assert primeiro
    falso.db.execute("INSERT INTO dbo.ARTIGOS VALUES (?, 'OUTRA COISA', 1)", (primeiro[0],))
    falso.db.commit()
    assert escritor.ciclo() == [f"FALHADO:definitivo:{primeiro[0]}"]            # os outros dependem deste
    assert estados(conn, pid)[0] == "FALHADO"
    assert "OUTRA COISA" in (conn.execute("SELECT erro FROM sage_comando WHERE referencia = %s",
                                          (primeiro[0],)).fetchone() or [""])[0]


def test_a_failure_before_the_commit_is_transient(montagem: tuple[Escritor, SageFalso, int],
                                                  conn: psycopg.Connection) -> None:
    escritor, _, pid = montagem

    def sem_rede() -> Any:
        raise OSError("sem rede para o servidor do Sage")
    escritor.abrir = sem_rede
    assert escritor.ciclo() == [f"FALHADO:transitorio:{r}" for (r,) in conn.execute(
        "SELECT referencia FROM sage_comando WHERE proposta_id = %s ORDER BY seq LIMIT 1", (pid,))]
    assert estados(conn, pid)[0] == "PENDENTE"                                  # volta à fila mais tarde


def test_a_lost_commit_is_uncertain_until_the_next_reading(montagem: tuple[Escritor, SageFalso, int],
                                                           conn: psycopg.Connection) -> None:
    escritor, falso, pid = montagem
    falso.partir_no_commit = True
    [feito] = escritor.ciclo()
    assert feito.startswith("FALHADO:resultado_desconhecido:")
    assert estados(conn, pid)[0] == "INCERTO"
    falso.partir_no_commit = False
    feitos = escritor.ciclo()                         # o heartbeat pede a leitura; o artigo está lá: confirma-se
    assert estados(conn, pid) == ["CONFIRMADO"] * 5 and len(feitos) == 4
