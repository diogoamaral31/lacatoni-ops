"""PE-110: tarefas de Design e maquetes (C10)."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import psycopg
import pytest

from lacatoni_ops.comercial import (
    Conflito,
    EstadoProposta,
    adicionar_linha,
    criar_proposta,
    criar_versao,
)
from lacatoni_ops.design import (
    Anexo,
    MaquetePendente,
    atribuir_responsavel,
    criar_tarefa,
    entregar_maquete,
    enviar_versao_com_maquetes,
    estado_proposta,
    maquete_vigente,
    maquetes_da_versao,
    pedir_alteracao_maquete,
    tempo_em_design,
)
from lacatoni_ops.platform.authz import Papel, Recusado
from tests.helpers import novo_cliente, novo_pedido_artigo, novo_utilizador

pytestmark = pytest.mark.db
H1, H2 = "a" * 64, "b" * 64


class D:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn
        self.ana = novo_utilizador(conn, Papel.COMERCIAL)
        self.des = novo_utilizador(conn, Papel.DESIGN)
        self.pid = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=self.ana).id
        self.pedido = novo_pedido_artigo(conn)
        self.v1 = criar_versao(conn, proposta_id=self.pid, autor=self.ana)
        adicionar_linha(conn, versao_id=self.v1, linha_key="k1", cor="AZBR", tamanho="TM", qtd=5,
                        preco_unit=Decimal("9"), pedido_artigo_id=self.pedido)

    def tarefa(self) -> int:
        return criar_tarefa(self.conn, proposta_id=self.pid, pedido_artigo_id=self.pedido,
                            briefing="polo azul, emblema ao peito", autor=self.ana,
                            anexos=[Anexo(H1, "logo.png")])


@pytest.fixture
def d(conn: psycopg.Connection) -> D:
    return D(conn)


def test_task_has_briefing_attachments_deadline_and_owner(d: D) -> None:
    prazo = datetime(2026, 6, 1, tzinfo=UTC)
    tid = criar_tarefa(d.conn, proposta_id=d.pid, pedido_artigo_id=d.pedido, briefing="x", autor=d.ana,
                       prazo=prazo, responsavel_id=d.des.id, anexos=[Anexo(H1, "a.png")])
    assert d.conn.execute("SELECT prazo, responsavel_id FROM design_tarefa WHERE id=%s", (tid,)
                          ).fetchone() == (prazo, d.des.id)
    assert d.conn.execute("SELECT count(*) FROM design_anexo").fetchone() == (1,)
    assert d.conn.execute("SELECT count(*) FROM evento WHERE tipo='maquete_pedida'").fetchone() == (1,)
    atribuir_responsavel(d.conn, tarefa_id=tid, responsavel_id=d.des.id, autor=d.des)
    with pytest.raises(Recusado):
        atribuir_responsavel(d.conn, tarefa_id=tid, responsavel_id=d.des.id, autor=d.ana)


def test_task_validation_and_permissions(d: D) -> None:
    with pytest.raises(ValueError):
        criar_tarefa(d.conn, proposta_id=d.pid, pedido_artigo_id=d.pedido, briefing=" ", autor=d.ana)
    with pytest.raises(ValueError):
        criar_tarefa(d.conn, proposta_id=d.pid, pedido_artigo_id=d.pedido, briefing="x", autor=d.ana,
                     anexos=[Anexo("zz", "a")])
    with pytest.raises(ValueError):
        criar_tarefa(d.conn, proposta_id=d.pid, pedido_artigo_id=novo_pedido_artigo(d.conn),
                     briefing="x", autor=d.ana)
    with pytest.raises(Recusado):
        criar_tarefa(d.conn, proposta_id=d.pid, pedido_artigo_id=d.pedido, briefing="x", autor=d.des)
    d.tarefa()
    with pytest.raises(psycopg.errors.UniqueViolation):   # uma tarefa viva por artigo
        d.tarefa()


def test_awaits_design_until_mockup_delivered_and_version_cannot_be_sent_without_it(d: D) -> None:
    assert estado_proposta(d.conn, d.pid) == EstadoProposta.AGUARDA_DESIGN
    with pytest.raises(MaquetePendente):
        enviar_versao_com_maquetes(d.conn, versao_id=d.v1, autor=d.ana, email_envio_id="<a>")
    tid = d.tarefa()
    with pytest.raises(MaquetePendente):                 # pedida mas não entregue
        enviar_versao_com_maquetes(d.conn, versao_id=d.v1, autor=d.ana, email_envio_id="<a>")
    assert d.conn.execute("SELECT estado FROM proposta_versao WHERE id=%s", (d.v1,)).fetchone() == ("rascunho",)
    mid = entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H1, nome="m1.pdf", autor=d.des)
    assert estado_proposta(d.conn, d.pid) == EstadoProposta.EM_PREPARACAO
    enviar_versao_com_maquetes(d.conn, versao_id=d.v1, autor=d.ana, email_envio_id="<a>")
    assert maquetes_da_versao(d.conn, d.v1) == {d.pedido: mid}
    assert estado_proposta(d.conn, d.pid) == EstadoProposta.AGUARDA_CLIENTE


def test_c10_change_request_creates_new_mockup_and_sent_version_keeps_the_old_one(d: D) -> None:
    tid = d.tarefa()
    m1 = entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H1, nome="m1.pdf", autor=d.des)
    enviar_versao_com_maquetes(d.conn, versao_id=d.v1, autor=d.ana, email_envio_id="<a>")
    pedir_alteracao_maquete(d.conn, tarefa_id=tid, motivo="cor do emblema", autor=d.ana)
    assert maquete_vigente(d.conn, d.pid, d.pedido) is None   # à espera da nova
    m2 = entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H2, nome="m2.pdf", autor=d.des)
    assert m2 != m1 and maquete_vigente(d.conn, d.pid, d.pedido) == m2
    assert maquetes_da_versao(d.conn, d.v1) == {d.pedido: m1}   # a enviada não mudou
    with pytest.raises(psycopg.errors.RaiseException):         # maquetes e fixações são imutáveis
        d.conn.execute("UPDATE maquete SET hash=%s WHERE id=%s", (H2, m1))
    with pytest.raises(psycopg.errors.RaiseException):
        d.conn.execute("DELETE FROM versao_maquete")


def test_state_rules_on_deliver_and_change(d: D) -> None:
    tid = d.tarefa()
    with pytest.raises(Recusado):
        entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H1, nome="m", autor=d.ana)
    with pytest.raises(ValueError):
        entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash="x", nome="m", autor=d.des)
    with pytest.raises(Conflito):                         # nada entregue para alterar
        pedir_alteracao_maquete(d.conn, tarefa_id=tid, motivo="m", autor=d.ana)
    entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H1, nome="m", autor=d.des)
    with pytest.raises(Conflito):                         # já entregue
        entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H2, nome="m", autor=d.des)
    with pytest.raises(ValueError):
        pedir_alteracao_maquete(d.conn, tarefa_id=tid, motivo=" ", autor=d.ana)
    with pytest.raises(Recusado):
        pedir_alteracao_maquete(d.conn, tarefa_id=tid, motivo="m", autor=novo_utilizador(d.conn, Papel.COMERCIAL))
    with pytest.raises(LookupError):
        entregar_maquete(d.conn, tarefa_id=999999, ficheiro_hash=H1, nome="m", autor=d.des)


def test_time_in_design_is_measured_per_task_in_working_hours(d: D) -> None:
    tid = d.tarefa()
    # segunda 09:00 -> terça 11:00 (Lisboa, verão: UTC+1) = 9 + 2 = 11 h úteis
    d.conn.execute("UPDATE design_tarefa SET criada_em='2026-06-01 08:00+00' WHERE id=%s", (tid,))
    with pytest.raises(ValueError):
        tempo_em_design(d.conn, tid)
    ate = datetime(2026, 6, 2, 10, 0, tzinfo=UTC)
    assert tempo_em_design(d.conn, tid, ate) == 11.0
    d.conn.execute("INSERT INTO maquete (tarefa_id, n, hash, nome, entregue_por, entregue_em)"
                   " VALUES (%s, 1, %s, 'm', %s, '2026-06-01 10:00+00')", (tid, H1, d.des.id))
    assert tempo_em_design(d.conn, tid) == 2.0           # 09:00-11:00 Lisboa
    d.conn.execute("INSERT INTO maquete_alteracao (tarefa_id, apos_n, motivo, pedida_por, pedida_em)"
                   " VALUES (%s, 1, 'x', %s, '2026-06-02 08:00+00')", (tid, d.ana.id))
    assert tempo_em_design(d.conn, tid, datetime(2026, 6, 2, 9, 0, tzinfo=UTC)) == 3.0  # +1 h
    with pytest.raises(LookupError):
        tempo_em_design(d.conn, 999999)
