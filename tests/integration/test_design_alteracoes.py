"""PE-105 / PE-110: a maquete na comparação entre versões; cancelar uma tarefa de Design e trocar o artigo."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import design as des
from lacatoni_ops.comercial import (
    Conflito,
    ConflitoEdicao,
    pedir_alteracao,
    remover_linha,
    revisao_da_versao,
)
from lacatoni_ops.comunicacao import projetar_notificacoes
from lacatoni_ops.platform.authz import Papel, Recusado
from tests.helpers import novo_pedido_artigo, novo_utilizador
from tests.integration.test_design import H1, H2, D
from tests.integration.test_web_api import api, h

pytestmark = pytest.mark.db
__all__ = ["api"]


@pytest.fixture
def d(conn: psycopg.Connection) -> D:
    return D(conn)


def _v2_depois_de_enviar(d: D) -> tuple[int, int, int]:
    """v1 enviada com a maquete m1; devolve (tarefa, m1, id da v2 em rascunho)."""
    tid = d.tarefa()
    m1 = des.entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H1, nome="m1.pdf", autor=d.des)
    des.enviar_versao_com_maquetes(d.conn, versao_id=d.v1, autor=d.ana, email_envio_id="<a>")
    v2 = pedir_alteracao(d.conn, versao_id=d.v1, autor=d.ana, evidencia="outro emblema")
    assert v2 is not None
    return tid, m1, v2


# ------------------------------------------------------------------ comparação entre versões
def test_diff_shows_the_new_mockup_of_a_line(d: D) -> None:
    tid, m1, v2 = _v2_depois_de_enviar(d)
    sem_mudancas = des.diff_para_decisao(d.conn, v2)
    assert sem_mudancas is not None and sem_mudancas.vazio
    des.pedir_alteracao_maquete(d.conn, tarefa_id=tid, motivo="emblema", autor=d.ana)
    a_espera = des.diff_para_decisao(d.conn, v2)
    assert a_espera is not None and a_espera.alteradas[0].campos == {"maquete_versao_id": (m1, None)}
    m2 = des.entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H2, nome="m2.pdf", autor=d.des)
    nova = des.diff_para_decisao(d.conn, v2)
    assert nova is not None and nova.alteradas[0].campos == {"maquete_versao_id": (m1, m2)}


def test_diff_of_a_sent_version_uses_the_mockups_fixed_at_sending(d: D) -> None:
    tid, m1, v2 = _v2_depois_de_enviar(d)
    des.pedir_alteracao_maquete(d.conn, tarefa_id=tid, motivo="emblema", autor=d.ana)
    m2 = des.entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H2, nome="m2.pdf", autor=d.des)
    des.enviar_versao_com_maquetes(d.conn, versao_id=v2, autor=d.ana, email_envio_id="<b>")
    des.pedir_alteracao_maquete(d.conn, tarefa_id=tid, motivo="outra vez", autor=d.ana)
    enviado = des.diff_para_decisao(d.conn, v2)
    assert enviado is not None and enviado.alteradas[0].campos == {"maquete_versao_id": (m1, m2)}
    assert des.diff_para_decisao(d.conn, d.v1) is None      # a v1 não tem anterior


# ------------------------------------------------------------------ cancelar
def test_cancelling_a_task_records_why_and_allows_a_new_one(d: D) -> None:
    tid = d.tarefa()
    des.cancelar_tarefa(d.conn, tarefa_id=tid, motivo="o cliente mudou de ideias", autor=d.ana)
    assert d.conn.execute("SELECT estado, cancelada_por, motivo_cancelamento, cancelada_em IS NOT NULL"
                          " FROM design_tarefa WHERE id = %s", (tid,)).fetchone() == (
        "cancelada", d.ana.id, "o cliente mudou de ideias", True)
    assert d.conn.execute("SELECT count(*) FROM evento WHERE tipo = 'maquete_cancelada'").fetchone() == (1,)
    with pytest.raises(Conflito):
        des.entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H1, nome="m.pdf", autor=d.des)
    with pytest.raises(Conflito):
        des.cancelar_tarefa(d.conn, tarefa_id=tid, motivo="outra vez", autor=d.ana)
    assert d.tarefa() != tid


def test_only_the_owner_cancels_and_a_reason_is_required(d: D) -> None:
    tid = d.tarefa()
    with pytest.raises(ValueError):
        des.cancelar_tarefa(d.conn, tarefa_id=tid, motivo="  ", autor=d.ana)
    with pytest.raises(Recusado):
        des.cancelar_tarefa(d.conn, tarefa_id=tid, motivo="x", autor=d.des)
    with pytest.raises(Recusado):
        des.cancelar_tarefa(d.conn, tarefa_id=tid, motivo="x",
                            autor=novo_utilizador(d.conn, Papel.COMERCIAL))


def test_time_in_design_stops_at_the_cancellation(d: D) -> None:
    tid = d.tarefa()
    des.cancelar_tarefa(d.conn, tarefa_id=tid, motivo="x", autor=d.ana)
    daqui_a_um_mes = datetime.now(UTC) + timedelta(days=30)
    assert des.tempo_em_design(d.conn, tid, daqui_a_um_mes) < 1
    assert des.tempo_em_design(d.conn, tid) < 1


# ------------------------------------------------------------------ trocar o artigo
def test_swapping_the_article_moves_draft_lines_and_opens_a_new_task(d: D) -> None:
    tid = d.tarefa()
    outro = novo_pedido_artigo(d.conn)
    nova = des.trocar_artigo(d.conn, tarefa_id=tid, pedido_artigo_id=outro,
                             revisao=revisao_da_versao(d.conn, d.v1), autor=d.ana)
    assert d.conn.execute("SELECT pedido_artigo_id FROM proposta_linha WHERE versao_id = %s",
                          (d.v1,)).fetchone() == (outro,)
    assert d.conn.execute("SELECT estado FROM design_tarefa WHERE id = %s", (tid,)).fetchone() == ("cancelada",)
    assert d.conn.execute("SELECT pedido_artigo_id, estado, briefing FROM design_tarefa WHERE id = %s",
                          (nova,)).fetchone() == (outro, "pedida", "polo azul, emblema ao peito")
    assert d.conn.execute("SELECT hash, nome FROM design_anexo WHERE tarefa_id = %s",
                          (nova,)).fetchall() == [(H1, "logo.png")]


def test_swapping_the_article_is_all_or_nothing(d: D) -> None:
    tid = d.tarefa()
    outro = novo_pedido_artigo(d.conn)
    with pytest.raises(ConflitoEdicao):
        des.trocar_artigo(d.conn, tarefa_id=tid, pedido_artigo_id=outro, revisao="velha", autor=d.ana)
    with pytest.raises(LookupError):
        des.trocar_artigo(d.conn, tarefa_id=tid, pedido_artigo_id=999999,
                          revisao=revisao_da_versao(d.conn, d.v1), autor=d.ana)
    with pytest.raises(ValueError):
        des.trocar_artigo(d.conn, tarefa_id=tid, pedido_artigo_id=d.pedido,
                          revisao=revisao_da_versao(d.conn, d.v1), autor=d.ana)
    with pytest.raises(Recusado):
        des.trocar_artigo(d.conn, tarefa_id=tid, pedido_artigo_id=outro,
                          revisao=revisao_da_versao(d.conn, d.v1),
                          autor=novo_utilizador(d.conn, Papel.COMERCIAL))
    assert d.conn.execute("SELECT estado FROM design_tarefa WHERE id = %s", (tid,)).fetchone() == ("pedida",)


def test_swapping_needs_a_draft_that_uses_the_article(d: D) -> None:
    tid = d.tarefa()
    linha = d.conn.execute("SELECT id FROM proposta_linha WHERE versao_id = %s", (d.v1,)).fetchone()
    assert linha is not None
    remover_linha(d.conn, linha_id=linha[0], autor=d.ana, revisao=revisao_da_versao(d.conn, d.v1))
    with pytest.raises(Conflito):
        des.trocar_artigo(d.conn, tarefa_id=tid, pedido_artigo_id=novo_pedido_artigo(d.conn),
                          revisao=revisao_da_versao(d.conn, d.v1), autor=d.ana)


# ------------------------------------------------------------------ por HTTP
def test_cancel_swap_and_mockup_diff_over_http(api: TestClient, d: D, tmp_path: Path) -> None:
    tid, _, v2 = _v2_depois_de_enviar(d)
    des.pedir_alteracao_maquete(d.conn, tarefa_id=tid, motivo="emblema", autor=d.ana)
    des.entregar_maquete(d.conn, tarefa_id=tid, ficheiro_hash=H2, nome="m2.pdf", autor=d.des)
    det = api.get(f"/api/propostas/{d.pid}", headers=h(d.ana.id)).json()
    assert det["diff"]["alteradas"][0]["campos"] == {"maquete": ["n.º 1 · m1.pdf", "n.º 2 · m2.pdf"]}

    outro = novo_pedido_artigo(d.conn)
    r = api.post(f"/api/design/tarefas/{tid}/trocar-artigo", headers=h(d.ana.id),
                 json={"pedido_artigo_id": outro, "revisao": det["revisao"]})
    assert r.status_code == 200, r.text
    nova = r.json()["tarefa_id"]
    det = api.get(f"/api/propostas/{d.pid}", headers=h(d.ana.id)).json()
    assert det["revisao"] == r.json()["revisao"]
    assert list(det["diff"]["alteradas"][0]["campos"]) == ["artigo", "maquete"]

    assert api.post(f"/api/design/tarefas/{nova}/cancelar", headers=h(d.des.id),
                    json={"motivo": "x"}).status_code == 403
    r = api.post(f"/api/design/tarefas/{nova}/cancelar", headers=h(d.ana.id), json={"motivo": "desistiu"})
    assert r.status_code == 200
    assert api.get(f"/api/propostas/{d.pid}", headers=h(d.ana.id)).json()["tarefas"] == []
    assert v2 == det["versao"]


# ------------------------------------------------------------------ cancelar a proposta
def test_cancelling_the_proposal_cancels_its_design_requests_and_tells_design(d: D) -> None:
    tid = d.tarefa()
    des.cancelar_proposta(d.conn, proposta_id=d.pid, motivo="o clube desistiu", autor=d.ana)
    assert d.conn.execute("SELECT estado, motivo_cancelamento FROM design_tarefa WHERE id = %s", (tid,)
                          ).fetchone() == ("cancelada", "proposta cancelada: o clube desistiu")
    projetar_notificacoes(d.conn)
    assert d.conn.execute("SELECT destinatario_papel, assunto LIKE 'Pedido de maquete cancelado%%'"
                          " FROM notificacao WHERE tipo = 'maquete_cancelada'").fetchall() == [("design", True)]
    with pytest.raises(Conflito):
        d.tarefa()                                       # não se pedem maquetes para uma proposta morta


def test_cancelling_one_request_also_tells_design(d: D) -> None:
    des.cancelar_tarefa(d.conn, tarefa_id=d.tarefa(), motivo="x", autor=d.ana)
    projetar_notificacoes(d.conn)
    assert d.conn.execute("SELECT count(*) FROM notificacao WHERE tipo = 'maquete_cancelada'").fetchone() == (1,)


def test_cancelling_the_proposal_over_http_empties_the_design_queue(api: TestClient, d: D) -> None:
    d.tarefa()
    r = api.post(f"/api/propostas/{d.pid}/cancelar", headers=h(d.ana.id), json={"motivo": "desistiram"})
    assert r.status_code == 200 and r.json()["estado"] == "cancelada"
    assert api.get("/api/design/tarefas", headers=h(d.des.id)).json() == []
