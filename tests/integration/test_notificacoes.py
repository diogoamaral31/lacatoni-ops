"""PE-117: uma notificação por evento, sem duplicados após retry; falha do canal não bloqueia."""
from __future__ import annotations

import psycopg
import pytest

from lacatoni_ops.comercial import criar_proposta, emitir_evento
from lacatoni_ops.comunicacao import (
    CanalInternoFake,
    enviar_pendentes,
    projetar_notificacoes,
)
from lacatoni_ops.platform.authz import Papel
from tests.helpers import novo_cliente, novo_utilizador

pytestmark = pytest.mark.db


def _proposta(conn: psycopg.Connection) -> int:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    return criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=ana).id


def _ev(conn: psycopg.Connection, pid: int, tipo: str, chave: str = "1") -> None:
    emitir_evento(conn, tipo=tipo, chave=chave, proposta_id=pid)


def test_one_notification_per_event_even_if_projected_twice(conn: psycopg.Connection) -> None:
    pid = _proposta(conn)
    for t in ("maquete_pedida", "maquete_entregue", "skus_gerados", "excecao_sage", "versao_criada"):
        _ev(conn, pid, t)
    assert projetar_notificacoes(conn) == 4          # versao_criada não notifica
    assert projetar_notificacoes(conn) == 0
    papeis = {r[0] for r in conn.execute("SELECT destinatario_papel FROM notificacao")}
    assert papeis == {"design", "comercial", "validador_sku"}
    dono = conn.execute("SELECT destinatario_id FROM notificacao WHERE tipo='maquete_entregue'").fetchone()
    assert dono and dono[0] is not None


def test_sku_notification_skipped_when_guardrail_is_off(conn: psycopg.Connection) -> None:
    pid = _proposta(conn)
    conn.execute("UPDATE feature_flag SET ativa = false WHERE nome = 'sku.aprovacao_humana'")
    _ev(conn, pid, "skus_gerados")
    assert projetar_notificacoes(conn) == 0


def test_channel_failure_does_not_lose_or_duplicate(conn: psycopg.Connection) -> None:
    pid = _proposta(conn)
    _ev(conn, pid, "maquete_pedida")
    projetar_notificacoes(conn)
    canal = CanalInternoFake()
    canal.disponivel = False
    assert enviar_pendentes(conn, canal) == (0, 1)
    assert conn.execute("SELECT estado, tentativas FROM notificacao").fetchone() == ("falhada", 1)
    canal.disponivel = True
    assert enviar_pendentes(conn, canal) == (1, 0)
    assert enviar_pendentes(conn, canal) == (0, 0)   # retry não reenvia o que já foi
    assert len(canal.recebidas) == 1
    assert conn.execute("SELECT estado, erro FROM notificacao").fetchone() == ("enviada", None)


def test_gives_up_after_max_attempts(conn: psycopg.Connection) -> None:
    pid = _proposta(conn)
    _ev(conn, pid, "excecao_sage")
    projetar_notificacoes(conn)
    canal = CanalInternoFake()
    canal.disponivel = False
    for _ in range(7):
        enviar_pendentes(conn, canal)
    assert conn.execute("SELECT tentativas FROM notificacao").fetchone() == (5,)


def test_state_transition_is_not_blocked_by_a_dead_channel(conn: psycopg.Connection) -> None:
    """O facto e o evento gravam-se sem tocar no canal; a notificação é projetada depois."""
    pid = _proposta(conn)
    _ev(conn, pid, "maquete_pedida")                 # nenhum canal envolvido até aqui
    assert conn.execute("SELECT count(*) FROM evento WHERE tipo='maquete_pedida'").fetchone() == (1,)
