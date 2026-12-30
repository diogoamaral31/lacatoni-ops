"""PE-211: o que acontece aos comandos quando algo falha a meio, com o escritor de artigos (ADR-0006) e um Sage falso.

Invariantes, em qualquer caso: nenhum artigo criado duas vezes, nenhum comando perdido (acaba confirmado ou, se não
se consegue, falhado e à vista) e o escritor nunca morre com o Sage ou a app em baixo.
"""
from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import sage
from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.sage.__main__ import escrever
from lacatoni_ops.sage.escritor import Escritor
from tests.helpers import novo_utilizador
from tests.integration.test_escritor_sql import ApiPorTestClient, SageFalso
from tests.integration.test_faturacao import produzida
from tests.integration.test_web_api import api
from tests.sage_falso import ligar_escrita

pytestmark = pytest.mark.db
__all__ = ["api"]
LOTES, POR_LOTE = 10, 20                                            # 200 execuções; os lotes correm em paralelo


class ErroODBC(Exception):
    """Como o `pyodbc.Error`: não é um OSError."""


class Caos:
    """Falha nos pontos pedidos: cada ponto diz o seu nome e a função decide se parte ali."""

    def __init__(self) -> None:
        self.decidir: Callable[[str], bool] = lambda _: False
        self.partidos: Counter[str] = Counter()

    def ponto(self, nome: str, erro: type[Exception]) -> None:
        if self.decidir(nome):
            self.partidos[nome] += 1
            raise erro(nome)

    def uma_vez(self, nome: str) -> None:
        self.decidir = lambda p: p == nome and not self.partidos[nome]


class ApiComFalhas(ApiPorTestClient):
    def __init__(self, cliente: TestClient, token: str, caos: Caos) -> None:
        super().__init__(cliente, token)
        self.caos = caos

    def post(self, caminho: str, corpo: dict[str, Any] | None = None) -> tuple[int, Any]:
        nome = caminho.rsplit("/", 1)[-1]
        self.caos.ponto(f"{nome}:pedido_perdido", ConnectionResetError)
        r = super().post(caminho, corpo)
        self.caos.ponto(f"{nome}:resposta_perdida", TimeoutError)
        return r


class SageComFalhas(SageFalso):
    def __init__(self, caos: Caos) -> None:
        super().__init__()
        self.caos = caos
        self.criados: Counter[str] = Counter()
        self.antes_do_insert: Callable[[], None] | None = None

    def abrir(self) -> Any:
        self.caos.ponto("sage:abrir", ErroODBC)
        base, eu = super().abrir(), self

        class Ligacao:
            def __init__(self) -> None:
                self.pendentes: list[str] = []
                self.viva = True

            def cursor(self) -> Any:
                cur, lig = base.cursor(), self

                class Cursor:
                    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
                        insert = sql.startswith("INSERT")
                        try:
                            eu.caos.ponto("sage:insert" if insert else "sage:select", ErroODBC)
                        except ErroODBC:
                            lig.viva = False
                            raise
                        if insert and (gancho := eu.antes_do_insert):
                            eu.antes_do_insert = None
                            gancho()
                        r = cur.execute(sql, params)
                        if insert:
                            lig.pendentes.append(str(params[0]))
                        return r

                    def fetchone(self) -> Any:
                        return cur.fetchone()
                return Cursor()

            def commit(self) -> None:
                try:
                    eu.caos.ponto("sage:commit_perdido", ErroODBC)
                except ErroODBC:
                    base.rollback()
                    raise
                base.commit()
                eu.criados.update(self.pendentes)
                eu.caos.ponto("sage:commit_sem_resposta", ErroODBC)

            def rollback(self) -> None:
                base.rollback()
                if not self.viva:              # com a ligação caída, o próprio ROLLBACK falha
                    raise ErroODBC("a ligação caiu")

            def close(self) -> None:
                if not self.viva:
                    raise ErroODBC("a ligação caiu")
        return Ligacao()


class Montagem:
    def __init__(self, conn: psycopg.Connection, cliente: TestClient) -> None:
        self.conn, self.caos = conn, Caos()
        self.pid, _ = produzida(conn)
        assert sage.sincronizar_comandos(conn, self.pid).criados == 5
        self.token = sage.criar_dispositivo(conn, nome="escritor", autor=novo_utilizador(conn, Papel.ADMINISTRACAO))
        self.sage = SageComFalhas(self.caos)
        self.cliente = cliente

    def escritor(self) -> Escritor:
        """Um processo novo: o escritor não guarda estado entre arranques."""
        return Escritor(api=ApiComFalhas(self.cliente, self.token, self.caos), abrir=self.sage.abrir,
                        colunas={"PRODUCTCATEGORYCODE": 3})

    def estados(self) -> list[str]:
        return [e for (e,) in self.conn.execute("SELECT estado FROM sage_comando ORDER BY seq")]

    def passar_o_tempo(self) -> None:
        self.conn.execute("UPDATE sage_comando SET lease_ate = now() - interval '1 second' WHERE lease_ate IS NOT NULL")
        self.conn.execute("UPDATE sage_comando SET disponivel_em = now() WHERE estado = 'PENDENTE'")

    def recuperar(self, voltas: int = 12) -> None:
        for _ in range(voltas):
            self.passar_o_tempo()
            assert escrever(self.escritor(), uma_vez=True) in (0, 1)
            if set(self.estados()) <= {"CONFIRMADO", "FALHADO"}:
                return

    def verificar(self) -> None:
        assert self.estados() == ["CONFIRMADO"] * 5
        assert len(self.sage.artigos()) == 5 and set(self.sage.criados.values()) == {1}, self.sage.criados

    def reiniciar(self) -> None:
        self.caos.decidir = lambda _: False
        self.conn.execute("UPDATE sage_comando SET estado = 'PENDENTE', lease_ate = NULL, ref_sage = NULL, erro = NULL,"
                          " tentativas = 0, disponivel_em = now()")
        self.sage.db.execute("DELETE FROM dbo.ARTIGOS")
        self.sage.db.commit()
        self.sage.criados.clear()


@pytest.fixture
def m(api: TestClient, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> Montagem:
    ligar_escrita(conn, monkeypatch)
    return Montagem(conn, api)


PONTOS = [f"{r}:{q}" for r in ("heartbeat", "lease", "executando", "resultado")
          for q in ("pedido_perdido", "resposta_perdida")] + [
    "sage:abrir", "sage:select", "sage:insert", "sage:commit_perdido", "sage:commit_sem_resposta"]


@pytest.mark.parametrize("ponto", PONTOS)
def test_a_failure_at_any_point_neither_duplicates_nor_loses(m: Montagem, ponto: str) -> None:
    m.caos.uma_vez(ponto)
    assert escrever(m.escritor(), uma_vez=True) in (0, 1)
    assert m.caos.partidos[ponto] == 1
    m.recuperar()
    m.verificar()


def test_a_failure_while_reading_back_keeps_the_doubt(m: Montagem) -> None:
    m.caos.uma_vez("sage:commit_sem_resposta")
    escrever(m.escritor(), uma_vez=True)
    assert m.estados()[0] == "INCERTO"
    m.caos.decidir = lambda p: p == "sage:select"
    assert escrever(m.escritor(), uma_vez=True) == 1               # não se sabe: não avança nem morre
    assert m.estados()[0] == "INCERTO"
    m.caos.decidir = lambda _: False
    m.recuperar()
    m.verificar()


def test_the_process_killed_in_the_middle_of_a_command(m: Montagem) -> None:
    class Morto(BaseException):
        pass

    def morrer() -> None:
        raise Morto
    m.sage.antes_do_insert = morrer
    with pytest.raises(Morto):
        m.escritor().ciclo()
    assert m.estados()[0] == "EXECUTANDO"
    m.recuperar()
    m.verificar()


def test_a_writer_that_wakes_up_after_losing_its_lease(m: Montagem) -> None:
    """O primeiro pára antes do INSERT; o lease acaba e um segundo escritor faz tudo; o primeiro acorda."""
    def segundo() -> None:
        m.recuperar()
        m.verificar()
    m.sage.antes_do_insert = segundo
    [feito] = m.escritor().ciclo()
    assert feito.startswith("FALHADO:")
    m.verificar()                                                  # a falha tardia não estraga o que ficou confirmado


def test_two_writers_never_hold_a_command_at_the_same_time(m: Montagem) -> None:
    vistos: list[list[str]] = []
    m.sage.antes_do_insert = lambda: vistos.append(m.escritor().ciclo())
    assert len(m.escritor().ciclo()) == 5
    assert vistos == [[]]
    m.verificar()


def test_the_app_restored_to_an_earlier_point_does_not_write_again(m: Montagem) -> None:
    escrever(m.escritor(), uma_vez=True)
    m.conn.execute("UPDATE sage_comando SET estado = 'PENDENTE', ref_sage = NULL WHERE seq > (SELECT min(seq) + 1"
                   " FROM sage_comando)")
    m.recuperar()
    m.verificar()


@pytest.mark.parametrize("lote", range(LOTES))
def test_random_failures_never_duplicate_nor_lose(m: Montagem, lote: int) -> None:
    """Falhas aleatórias (até 4 em cada execução, abaixo do limite de tentativas de um comando)."""
    r = random.Random(21100 + lote)                                         # noqa: S311 - reprodutível, não é criptografia
    total: Counter[str] = Counter()
    for _ in range(POR_LOTE):
        m.reiniciar()
        m.caos.partidos.clear()
        m.caos.decidir = lambda _: sum(m.caos.partidos.values()) < 4 and r.random() < 0.12
        m.recuperar()
        m.verificar()
        total += m.caos.partidos
    assert len(total) >= len(PONTOS) // 2 and sum(total.values()) > POR_LOTE     # as falhas aconteceram mesmo
