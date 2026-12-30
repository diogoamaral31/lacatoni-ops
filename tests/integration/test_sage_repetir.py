"""PE-208/PE-214: um comando que falhou de vez não fica preso. A administração vê a causa, resolve-a no Sage e
repete-o; fica na auditoria. Repetir é seguro porque o escritor lê o Sage antes de escrever."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import sage
from lacatoni_ops.comercial import Conflito, EstadoProposta, estado_proposta_db
from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from tests.helpers import novo_utilizador
from tests.integration.test_faturacao import produzida
from tests.integration.test_web_api import api, h
from tests.sage_falso import BridgeFalsa, ligar_escrita

pytestmark = pytest.mark.db
__all__ = ["api"]


@pytest.fixture
def admin(conn: psycopg.Connection) -> Utilizador:
    return novo_utilizador(conn, Papel.ADMINISTRACAO)


@pytest.fixture
def falhada(api: TestClient, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch,
            admin: Utilizador) -> tuple[int, int, BridgeFalsa]:
    """(proposta, comando falhado, bridge)"""
    ligar_escrita(conn, monkeypatch)
    pid, _ = produzida(conn)
    sage.sincronizar_comandos(conn, pid)
    bridge = BridgeFalsa(api, sage.criar_dispositivo(conn, nome="escritor", autor=admin))
    cmd = bridge.lease()
    assert cmd and bridge.executando(cmd) == 204 and bridge.falhar(cmd, "definitivo", "falta a categoria") == 204
    assert estado_proposta_db(conn, pid) == EstadoProposta.ERRO_SAGE
    return pid, int(cmd["id"]), bridge


def test_repeating_puts_the_proposal_back_and_the_queue_goes_on(
        conn: psycopg.Connection, falhada: tuple[int, int, BridgeFalsa], admin: Utilizador) -> None:
    pid, cid, bridge = falhada
    [f] = sage.comandos_falhados(conn, autor=admin)
    assert (f.id, f.erro, f.propostas) == (cid, "falta a categoria", [pid])
    assert bridge.lease() is None                                     # os outros dependem deste
    sage.repetir_comando(conn, cid, autor=admin)
    assert estado_proposta_db(conn, pid) == EstadoProposta.A_REGISTAR_SAGE
    assert sage.comandos_falhados(conn, autor=admin) == []
    assert len(bridge.correr()) == 5
    linha = conn.execute("SELECT utilizador_id, dados->>'erro' FROM auditoria WHERE acao = 'sage.comando_repetido'"
                         " AND objeto_id = %s", (str(cid),)).fetchone()
    assert linha == (admin.id, "falta a categoria")


def test_it_still_counts_as_needing_a_person(conn: psycopg.Connection, falhada: tuple[int, int, BridgeFalsa],
                                             admin: Utilizador) -> None:
    _, cid, bridge = falhada
    sage.repetir_comando(conn, cid, autor=admin)
    bridge.correr()
    agora = datetime.now(UTC)
    assert sage.resultado_dos_comandos(conn, agora - timedelta(hours=1), agora + timedelta(hours=1)) == (4, 5)


def test_a_second_failure_is_told_again(conn: psycopg.Connection, falhada: tuple[int, int, BridgeFalsa],
                                        admin: Utilizador) -> None:
    pid, cid, bridge = falhada
    sage.repetir_comando(conn, cid, autor=admin)
    cmd = bridge.lease()
    assert cmd and cmd["id"] == cid and bridge.executando(cmd) == 204
    assert bridge.falhar(cmd, "definitivo", "falta o IVA") == 204
    assert estado_proposta_db(conn, pid) == EstadoProposta.ERRO_SAGE
    avisos = [m for (m,) in conn.execute("SELECT dados->>'mensagem' FROM evento WHERE tipo = 'excecao_sage' ORDER BY id")]
    assert len(avisos) == 2 and "falta o IVA" in avisos[1]


def test_only_a_failed_article_command_can_be_repeated(conn: psycopg.Connection, admin: Utilizador,
                                                       falhada: tuple[int, int, BridgeFalsa]) -> None:
    _, cid, _ = falhada
    for papel in (Papel.COMERCIAL, Papel.PLANEAMENTO):
        with pytest.raises(Recusado):
            sage.repetir_comando(conn, cid, autor=novo_utilizador(conn, papel))
        with pytest.raises(Recusado):
            sage.comandos_falhados(conn, autor=novo_utilizador(conn, papel))
    with pytest.raises(LookupError):
        sage.repetir_comando(conn, 999_999, autor=admin)
    sage.repetir_comando(conn, cid, autor=admin)
    with pytest.raises(Conflito):
        sage.repetir_comando(conn, cid, autor=admin)                  # já não está falhado


def test_a_failed_order_is_never_repeated(conn: psycopg.Connection, admin: Utilizador,
                                          falhada: tuple[int, int, BridgeFalsa]) -> None:
    """Pode existir no Sage com outro total: confere-se à mão."""
    _, cid, _ = falhada
    conn.execute("ALTER TABLE sage_comando DISABLE TRIGGER sage_comando_assinado")
    conn.execute("UPDATE sage_comando SET tipo = 'CRIAR_ENCOMENDA' WHERE id = %s", (cid,))
    with pytest.raises(Conflito):
        sage.repetir_comando(conn, cid, autor=admin)


def test_the_failure_of_a_cancelled_proposal_is_cleared_without_writing(
        conn: psycopg.Connection, admin: Utilizador, falhada: tuple[int, int, BridgeFalsa]) -> None:
    pid, cid, bridge = falhada
    conn.execute("UPDATE proposta SET cancelada_em = now(), motivo_cancelamento = 'desistiu' WHERE id = %s", (pid,))
    sage.repetir_comando(conn, cid, autor=admin)
    assert bridge.lease() is None and bridge.artigos == set()
    assert conn.execute("SELECT estado FROM sage_comando WHERE id = %s", (cid,)).fetchone() == ("CANCELADO",)


def test_the_app_role_is_enough(conn: psycopg.Connection, admin: Utilizador,
                                falhada: tuple[int, int, BridgeFalsa]) -> None:
    pid, cid, _ = falhada
    conn.execute("SET ROLE lacatoni_app")
    try:
        sage.repetir_comando(conn, cid, autor=admin)
        assert estado_proposta_db(conn, pid) == EstadoProposta.A_REGISTAR_SAGE
    finally:
        conn.execute("RESET ROLE")


def test_over_http(api: TestClient, conn: psycopg.Connection, admin: Utilizador,
                   falhada: tuple[int, int, BridgeFalsa]) -> None:
    pid, cid, _ = falhada
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    assert api.get("/api/bridge/falhados", headers=h(ana.id)).status_code == 403
    assert api.post(f"/api/bridge/comandos/{cid}/repetir", headers=h(ana.id)).status_code == 403
    [f] = api.get("/api/bridge/falhados", headers=h(admin.id)).json()
    assert f["id"] == cid and f["erro"] == "falta a categoria" and f["propostas"][0]["id"] == pid
    assert api.post(f"/api/bridge/comandos/{cid}/repetir", headers=h(admin.id)).status_code == 204
    assert api.post(f"/api/bridge/comandos/{cid}/repetir", headers=h(admin.id)).status_code == 409
