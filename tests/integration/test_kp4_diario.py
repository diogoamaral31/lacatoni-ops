"""PE-118: o KP4 (decisões sem autor humano) verifica-se uma vez por dia e avisa a administração."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import psycopg
import pytest

from lacatoni_ops.comercial import cancelar_proposta, criar_proposta, emitir_evento
from lacatoni_ops.comunicacao import CanalPorPreferencia, ler_inbox
from lacatoni_ops.kpi import kp4_transicoes_sem_autor, painel, verificar_kp4
from lacatoni_ops.operacao import alertas_da_operacao
from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.worker.ciclo import ciclo
from tests.helpers import novo_cliente, novo_utilizador
from tests.integration.test_lote3 import armazem as armazem_local

pytestmark = pytest.mark.db
DIA = date(2026, 12, 17)


def _decisao_sem_autor(conn: psycopg.Connection, chave: str = "x") -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    pid = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=ana).id
    emitir_evento(conn, tipo="proposta_cancelada", chave=chave, proposta_id=pid)


def test_human_decisions_and_system_events_do_not_count(conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    pid = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=ana).id
    cancelar_proposta(conn, proposta_id=pid, motivo="x", autor=ana)
    emitir_evento(conn, tipo="skus_gerados", chave="s", proposta_id=pid)        # do sistema: não tem autor
    assert kp4_transicoes_sem_autor(conn) == 0


def test_runs_once_a_day(conn: psycopg.Connection) -> None:
    assert verificar_kp4(conn, DIA) == 0
    _decisao_sem_autor(conn)
    assert verificar_kp4(conn, DIA) is None                                    # hoje já correu
    assert verificar_kp4(conn, DIA + timedelta(days=1)) == 1
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE kpi_verificacao SET valor = 0")


def test_the_worker_checks_and_warns_the_administration(conn: psycopg.Connection, tmp_path: Path) -> None:
    admin = novo_utilizador(conn, Papel.ADMINISTRACAO)
    _decisao_sem_autor(conn)
    assert alertas_da_operacao(conn, expiram={}) == []                         # ainda não se verificou
    for _ in range(2):
        r = ciclo(conn, canal=CanalPorPreferencia(conn), armazem=armazem_local(tmp_path))
        assert r is not None and r.erros == []
    [aviso] = ler_inbox(conn, admin.id)
    assert aviso.assunto.startswith("Alerta crítico") and "1 decisão" in aviso.corpo and "KP4" in aviso.corpo


def test_the_panel_shows_the_last_check(conn: psycopg.Connection) -> None:
    agora = datetime(2026, 12, 17, 12, tzinfo=UTC)
    kp4 = next(x for x in painel(conn, agora) if x.id == "KP4")
    assert kp4.medida.n == 0 and not kp4.amostra_suficiente and kp4.meta.startswith("0")
    _decisao_sem_autor(conn)
    verificar_kp4(conn, DIA)
    kp4 = next(x for x in painel(conn, agora) if x.id == "KP4")
    assert kp4.medida.n == 1 and kp4.medida.extra == {"valor": 1.0} and kp4.amostra_suficiente
