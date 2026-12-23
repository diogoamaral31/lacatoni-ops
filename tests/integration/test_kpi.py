"""PE-118: cada KPI tem query versionada e teste com dados fixos de resultado conhecido."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from lacatoni_ops.comercial import emitir_evento
from lacatoni_ops.kpi import (
    DEFINICOES,
    POR_MEDIR,
    definir_baseline,
    kn2_tempo_de_codigos,
    kn4_correcao_humana,
    kn7_lead_time,
    kn8_resposta_a_alteracao,
    kn9_versoes_por_proposta,
    kp4_transicoes_sem_autor,
    ks3_tempo_ate_ao_registo,
    ks4_sucesso_sem_intervencao,
    ks5_disponibilidade_do_escritor,
    ks6_detecao_de_falha,
    ks7_divergencias,
    painel,
)
from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.sage import registar_heartbeat
from tests.helpers import novo_cliente, novo_pedido_artigo, novo_sku, novo_utilizador

pytestmark = pytest.mark.db
# 2026-06-01 é segunda-feira; em Lisboa (verão, UTC+1) 08:00 UTC = 09:00 locais
SEG9 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
JAN = (SEG9 - timedelta(days=1), SEG9 + timedelta(days=30))


def h(horas: float) -> datetime:
    return SEG9 + timedelta(hours=horas)


def proposta(conn: psycopg.Connection, n: int, criada: datetime) -> tuple[int, int]:
    u = novo_utilizador(conn, Papel.COMERCIAL)
    pid = conn.execute(
        "INSERT INTO proposta (numero, cliente_id, comercial_id, criada_em) VALUES (%s, %s, %s, %s)"
        " RETURNING id", (f"LAC-P-2026-{n:04d}", novo_cliente(conn), u.id, criada)).fetchone()
    assert pid
    return int(pid[0]), u.id


def versao(conn: psycopg.Connection, pid: int, uid: int, n: int, estado: str,
           enviada: datetime | None, decidida: datetime | None) -> int:
    aprov = estado in ("aprovada", "substituida")
    row = conn.execute(
        "INSERT INTO proposta_versao (proposta_id, n, estado, enviada_por, enviada_em, decidida_por,"
        " decidida_em, evidencia, aa) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (pid, n, estado, uid if enviada else None, enviada, uid if decidida else None, decidida,
         "e" if decidida else None, "26" if aprov else None)).fetchone()
    assert row
    return int(row[0])


def aprovar_depois(conn: psycopg.Connection, vid: int, uid: int, enviada: datetime, decidida: datetime) -> None:
    conn.execute("UPDATE proposta_versao SET estado='pendente', enviada_por=%s, enviada_em=%s WHERE id=%s",
                 (uid, enviada, vid))
    conn.execute("UPDATE proposta_versao SET estado='aprovada', decidida_por=%s, decidida_em=%s,"
                 " evidencia='e', aa='26' WHERE id=%s", (uid, decidida, vid))


def test_kn2_time_from_approval_to_validated_skus(conn: psycopg.Connection) -> None:
    pid, uid = proposta(conn, 1, h(-1))
    v = versao(conn, pid, uid, 1, "rascunho", None, None)
    val = novo_utilizador(conn, Papel.VALIDADOR_SKU)
    for i, quando in enumerate((h(2), h(3.5))):                       # validado 1 h e 2,5 h após aprovar
        lid = conn.execute(
            "INSERT INTO proposta_linha (versao_id, linha_key, ordem, pedido_artigo_id, cor, tamanho, qtd,"
            " preco_unit) VALUES (%s, %s, %s, %s, 'AZ', 'M', 1, 1) RETURNING id",
            (v, f"k{i}", i + 1, novo_pedido_artigo(conn))).fetchone()
        assert lid
        sid = novo_sku(conn)
        conn.execute("UPDATE sku SET validacao='aprovado', validado_por=%s, validado_em=%s WHERE id=%s",
                     (val.id, quando, sid))
        conn.execute("INSERT INTO linha_sku (linha_id, sku_id) VALUES (%s, %s)", (lid[0], sid))
    aprovar_depois(conn, v, uid, h(0), h(1))
    m = kn2_tempo_de_codigos(conn, *JAN)
    assert (m.n, m.p50) == (1, 2.5)                                    # espera pelo último SKU
    # versão com um SKU ainda pendente não conta
    pid2, uid2 = proposta(conn, 2, h(-1))
    v2 = versao(conn, pid2, uid2, 1, "rascunho", None, None)
    lid = conn.execute(
        "INSERT INTO proposta_linha (versao_id, linha_key, ordem, pedido_artigo_id, cor, tamanho, qtd,"
        " preco_unit) VALUES (%s, 'k', 1, %s, 'AZ', 'M', 1, 1) RETURNING id", (v2, novo_pedido_artigo(conn))).fetchone()
    assert lid
    sid = novo_sku(conn)
    conn.execute("UPDATE sku SET validacao='pendente' WHERE id=%s", (sid,))
    conn.execute("INSERT INTO linha_sku (linha_id, sku_id) VALUES (%s, %s)", (lid[0], sid))
    aprovar_depois(conn, v2, uid2, h(0), h(1))
    assert kn2_tempo_de_codigos(conn, *JAN).n == 1


def test_kn4_rate_with_wilson_interval_and_empty_window(conn: psycopg.Connection) -> None:
    assert kn4_correcao_humana(conn, *JAN).n == 0
    val = novo_utilizador(conn, Papel.VALIDADOR_SKU)
    for i in range(10):
        s = novo_sku(conn)
        if i < 2:
            conn.execute("UPDATE sku SET validacao='corrigido', validado_por=%s, validado_em=now(),"
                         " motivo_validacao='m', tipo_erro='t' WHERE id=%s", (val.id, s))
        else:
            conn.execute("UPDATE sku SET validacao='aprovado', validado_por=%s, validado_em=now() WHERE id=%s",
                         (val.id, s))
    m = kn4_correcao_humana(conn, datetime.now(UTC) - timedelta(days=1), datetime.now(UTC) + timedelta(days=1))
    assert m.n == 10 and m.extra
    assert m.extra["taxa"] == 0.2 and m.extra["ic_inferior"] < 0.2 < m.extra["ic_superior"]  # type: ignore[operator]


def test_kn7_excludes_customer_wait_and_decomposes(conn: psycopg.Connection) -> None:
    # criada seg 09:00; v1 enviada seg 11:00, não aprovada ter 09:00 (cliente: 11 h úteis...);
    # v2 enviada ter 10:00 e aprovada ter 11:00 (cliente: 1 h). Total = 18 h úteis (2 dias).
    pid, uid = proposta(conn, 1, h(0))
    versao(conn, pid, uid, 1, "nao_aprovada", h(2), h(24))
    versao(conn, pid, uid, 2, "aprovada", h(25), h(26))
    m = kn7_lead_time(conn, *JAN)
    assert m.n == 1 and m.extra
    total = m.p50
    assert total is not None and total + (m.extra["cliente_p50"] or 0) == pytest.approx(11.0)


def test_kn8_from_change_request_to_next_version_sent(conn: psycopg.Connection) -> None:
    pid, uid = proposta(conn, 1, h(0))
    v1 = versao(conn, pid, uid, 1, "nao_aprovada", h(1), h(2))
    versao(conn, pid, uid, 2, "pendente", h(5), None)                  # enviada 3 h úteis depois
    emitir_evento(conn, tipo="resposta_registada", chave="a", proposta_id=pid, versao_id=v1,
                  ocorrido_em=h(2), dados={"tipo": "alteracao"})
    emitir_evento(conn, tipo="resposta_registada", chave="b", proposta_id=pid, versao_id=v1,
                  ocorrido_em=h(2), dados={"tipo": "duvida"})          # dúvidas não contam
    m = kn8_resposta_a_alteracao(conn, *JAN)
    assert (m.n, m.p50) == (1, 3.0)


def test_kn9_and_kp4(conn: psycopg.Connection) -> None:
    for i, n in enumerate((1, 1, 3), start=1):
        pid, uid = proposta(conn, i, h(0))
        versao(conn, pid, uid, n, "aprovada", h(1), h(2))
    m = kn9_versoes_por_proposta(conn, *JAN)
    assert m.n == 3 and m.extra and m.extra["media"] == pytest.approx(5 / 3)
    assert kp4_transicoes_sem_autor(conn) == 0


def test_dashboard_shows_n_baseline_goal_window_and_flags_small_samples(conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.ADMINISTRACAO)
    definir_baseline(conn, kpi="KN7", valor=40.0, nota="PE-001, amostra 31", autor_id=ana.id)
    definir_baseline(conn, kpi="KN7", valor=None, nota="não mensurável", autor_id=ana.id)
    with pytest.raises(ValueError):
        definir_baseline(conn, kpi="KX", valor=1, nota="x", autor_id=ana.id)
    with pytest.raises(ValueError):
        definir_baseline(conn, kpi="KN7", valor=1, nota=" ", autor_id=ana.id)
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE kpi_baseline SET valor = 1")
    linhas = {linha.id: linha for linha in painel(conn, SEG9 + timedelta(days=2))}
    assert set(linhas) == {d.id for d in DEFINICOES}
    kn7 = linhas["KN7"]
    assert kn7.baseline is None and kn7.baseline_definida     # a última: não mensurável
    assert kn7.janela_dias == 90 and kn7.versao_query == 1 and kn7.meta
    assert not kn7.amostra_suficiente and kn7.medida.n == 0
    assert linhas["KN9"].baseline_definida is False


def comando(conn: psycopg.Connection, pid: int, vid: int, ref: str, estado: str, terminado: datetime) -> None:
    conn.execute(
        "INSERT INTO sage_comando (tipo, proposta_id, versao_id, referencia, payload, payload_hash, nonce, assinatura,"
        " idempotency_key, estado, ref_sage, criado_em, atualizado_em)"
        " VALUES ('CRIAR_ARTIGO', %s, %s, %s, '{}', 'h', %s, 'a', %s, %s, %s, %s, %s)",
        (pid, vid, ref, f"n-{ref}", f"k-{ref}", estado, ref if estado == "CONFIRMADO" else None,
         terminado - timedelta(minutes=5), terminado))


def test_ks3_clock_minutes_from_queued_to_registered(conn: psycopg.Connection) -> None:
    for i, minutos in enumerate((4, 12, 30), start=1):
        pid, uid = proposta(conn, i, h(0))
        vid = versao(conn, pid, uid, 1, "aprovada", h(1), h(2))
        emitir_evento(conn, tipo="versao_decidida", chave=f"d{i}", proposta_id=pid, versao_id=vid,
                      de="pendente", para="a_registar_sage", autor=uid, ocorrido_em=h(2))
        emitir_evento(conn, tipo="proposta_registada", chave=f"r{i}", proposta_id=pid, versao_id=vid,
                      de="a_registar_sage", para="registada", ocorrido_em=h(2) + timedelta(minutes=minutos))
    pid, uid = proposta(conn, 9, h(0))                 # ainda à espera: não entra
    vid = versao(conn, pid, uid, 1, "aprovada", h(1), h(2))
    emitir_evento(conn, tipo="versao_decidida", chave="d9", proposta_id=pid, versao_id=vid,
                  de="pendente", para="a_registar_sage", autor=uid, ocorrido_em=h(2))
    m = ks3_tempo_ate_ao_registo(conn, *JAN)
    assert m.n == 3 and m.p50 == pytest.approx(12) and m.extra and m.extra["p95"] == pytest.approx(28.2)
    assert ks3_tempo_ate_ao_registo(conn, h(300), h(400)).n == 0


def test_ks4_success_without_intervention_counts_only_finished_commands(conn: psycopg.Connection) -> None:
    pid, uid = proposta(conn, 1, h(0))
    vid = versao(conn, pid, uid, 1, "aprovada", h(1), h(2))
    for i in range(3):
        comando(conn, pid, vid, f"OK{i}", "CONFIRMADO", h(3))
    comando(conn, pid, vid, "MAU", "FALHADO", h(3))
    comando(conn, pid, vid, "ESPERA", "PENDENTE", h(3))
    comando(conn, pid, vid, "FORA", "CANCELADO", h(3))
    comando(conn, pid, vid, "ANTES", "FALHADO", SEG9 - timedelta(days=5))
    m = ks4_sucesso_sem_intervencao(conn, *JAN)
    assert m.n == 4 and m.extra and m.extra["taxa"] == pytest.approx(0.75)
    assert ks4_sucesso_sem_intervencao(conn, h(300), h(400)).n == 0


def test_ks7_reports_the_divergences_of_the_last_reading_of_orders(conn: psycopg.Connection) -> None:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    row = conn.execute("INSERT INTO sage_dispositivo (nome, token_hash, expira_em, criado_por)"
                       " VALUES ('b', 'x', now() + interval '1 day', %s) RETURNING id", (adm.id,)).fetchone()
    assert row
    for minutos, tipo, div in ((0, "encomendas", 2), (60, "artigos", 5), (120, "encomendas", 1)):
        conn.execute("INSERT INTO sage_leitura (dispositivo_id, tipo, itens, divergencias, recebida_em)"
                     " VALUES (%s, %s, 10, %s, %s)", (row[0], tipo, div, h(0) + timedelta(minutes=minutos)))
    m = ks7_divergencias(conn, *JAN)
    assert m.n == 2 and m.extra and m.extra["valor"] == 1
    assert ks7_divergencias(conn, h(300), h(400)).n == 0


def test_the_dashboard_has_the_sage_indicators_and_no_kpi_is_listed_twice(conn: psycopg.Connection) -> None:
    ids = {d.id for d in DEFINICOES}
    assert {"KS3", "KS4", "KS5", "KS6", "KS7"} <= ids
    assert not ids & {k for k, _, _ in POR_MEDIR}


def dispositivo(conn: psycopg.Connection) -> int:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    row = conn.execute("INSERT INTO sage_dispositivo (nome, token_hash, expira_em, criado_por)"
                       " VALUES ('b', %s, now() + interval '1 day', %s) RETURNING id", (f"x{adm.id}", adm.id)).fetchone()
    assert row
    return int(row[0])


def batidas(conn: psycopg.Connection, did: int, *quando: datetime) -> None:
    for q in quando:
        conn.execute("INSERT INTO sage_heartbeat (dispositivo_id, em) VALUES (%s, %s)", (did, q))


def test_every_heartbeat_is_kept(conn: psycopg.Connection) -> None:
    did = dispositivo(conn)
    registar_heartbeat(conn, did)
    registar_heartbeat(conn, did)
    assert conn.execute("SELECT count(*) FROM sage_heartbeat WHERE dispositivo_id = %s", (did,)).fetchone() == (2,)


def test_ks5_working_minutes_with_a_heartbeat(conn: psycopg.Connection) -> None:
    assert ks5_disponibilidade_do_escritor(conn, *JAN).n == 0                  # sem Bridge ainda não se mede
    did = dispositivo(conn)
    batidas(conn, did, h(-2))                                                  # 07:00: fora do horário, não conta
    batidas(conn, did, *(h(0) + timedelta(minutes=m, seconds=20) for m in range(120) if not 30 <= m < 40))
    batidas(conn, did, h(0) + timedelta(minutes=5, seconds=40))                # duas no mesmo minuto contam uma
    m = ks5_disponibilidade_do_escritor(conn, h(-3), h(2))                     # mede-se desde a primeira batida
    assert m.n == 120 and m.extra and m.extra["taxa"] == pytest.approx(110 / 120)


def test_ks6_from_the_last_heartbeat_to_the_delivered_alert(conn: psycopg.Connection) -> None:
    did = dispositivo(conn)
    batidas(conn, did, h(0), h(1), h(5))
    for dia, (criada, enviada) in enumerate(((h(1) + timedelta(minutes=5), h(1) + timedelta(minutes=6)),
                                              (h(5) + timedelta(minutes=5), h(5) + timedelta(minutes=8)),
                                              (h(9), None))):
        conn.execute("INSERT INTO notificacao (chave, tipo, destinatario_papel, assunto, corpo, estado, criada_em,"
                     " enviada_em) VALUES (%s, 'alerta', 'administracao', 'a', 'b', %s, %s, %s)",
                     (f"alerta:bridge_em_silencio::critico:2026-06-0{dia + 1}", "enviada" if enviada else "pendente",
                      criada, enviada))
    m = ks6_detecao_de_falha(conn, *JAN)
    assert m.n == 2 and m.extra and m.extra["max"] == pytest.approx(8)
    assert ks6_detecao_de_falha(conn, h(300), h(400)).n == 0
