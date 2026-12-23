"""PE-202: a API que a Bridge chama, testada com uma Bridge falsa."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest
import yaml
from fastapi.testclient import TestClient

from lacatoni_ops import sage
from lacatoni_ops.comercial import cancelar_proposta, criar_versao, estado_proposta_db
from lacatoni_ops.comunicacao import projetar_notificacoes
from lacatoni_ops.platform.authz import Papel, Recusado
from lacatoni_ops.platform.flags import set_flag
from tests.helpers import novo_utilizador
from tests.integration.test_geracao_skus import Fluxo
from tests.integration.test_sage_comandos import comandos, pronta
from tests.integration.test_web_api import api, h
from tests.sage_falso import VERSAO, BridgeFalsa, ligar_escrita

pytestmark = pytest.mark.db
__all__ = ["api"]


@pytest.fixture
def cena(api: TestClient, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> tuple[BridgeFalsa, Fluxo]:
    ligar_escrita(conn, monkeypatch)
    f = pronta(conn)
    sage.sincronizar_comandos(conn, f.pid)
    token = sage.criar_dispositivo(conn, nome="servidor-sage", autor=novo_utilizador(conn, Papel.ADMINISTRACAO))
    return BridgeFalsa(api, token), f


def _expirar(conn: psycopg.Connection) -> None:
    conn.execute("UPDATE sage_comando SET lease_ate = now() - interval '1 second' WHERE lease_ate IS NOT NULL")


def _ate_a_encomenda(b: BridgeFalsa) -> dict[str, object]:
    while cmd := b.lease():
        assert b.executando(cmd) == 204
        if cmd["tipo"] == "CRIAR_ENCOMENDA":
            return cmd
        b.confirmar(cmd, *b.escrever(cmd))
    raise AssertionError("sem encomenda")


def test_from_the_queue_to_a_registered_proposal(cena: tuple[BridgeFalsa, Fluxo], conn: psycopg.Connection) -> None:
    b, f = cena
    feitos = b.correr()
    assert [x.split(":")[0] for x in feitos] == ["CRIAR_ARTIGO"] * 5 + ["CRIAR_ENCOMENDA"]
    assert estado_proposta_db(conn, f.pid) == "a_registar_sage"                 # falta o Sage mostrá-la (2.ª confirmação)
    [(ref, doc)] = b.encomendas.items()
    for _ in range(2):
        r = b.post("/leituras/encomendas", {"itens": [{"referencia": ref, "ref_sage": doc}]})
        assert r.status_code == 204
    assert estado_proposta_db(conn, f.pid) == "registada"
    assert conn.execute("SELECT count(*) FROM evento WHERE tipo = 'proposta_registada'").fetchone() == (1,)


def test_a_reading_never_registers_what_the_app_did_not_ask(cena: tuple[BridgeFalsa, Fluxo],
                                                            conn: psycopg.Connection) -> None:
    b, f = cena
    b.correr()
    [(ref, doc)] = b.encomendas.items()
    for item in ({"referencia": ref, "ref_sage": "OUTRO"}, {"referencia": "LAC-P-2020-9999/1", "ref_sage": doc}):
        assert b.post("/leituras/encomendas", {"itens": [item]}).status_code == 204
    assert estado_proposta_db(conn, f.pid) == "a_registar_sage"
    assert [a.codigo for a in sage.alertas_da_bridge(conn)] == ["sage_divergencia"]
    assert b.post("/leituras/clientes", {"itens": [{"referencia": "C1"}]}).status_code == 204
    assert b.post("/leituras/stocks", {"itens": []}).status_code == 422


def test_authentication(cena: tuple[BridgeFalsa, Fluxo], api: TestClient, conn: psycopg.Connection) -> None:
    b, f = cena
    assert api.post("/bridge/v0/heartbeat").status_code == 401
    assert api.post("/bridge/v0/heartbeat", headers=h(f.ana.id)).status_code == 401      # um utilizador não serve
    assert api.get("/api/propostas", headers={"Authorization": f"Bearer {b.token}"}).status_code == 401   # nem o inverso
    assert conn.execute("SELECT count(*) FROM sage_dispositivo WHERE token_hash = %s", (b.token,)).fetchone() == (0,)
    assert b.post("/heartbeat").status_code == 200
    conn.execute("UPDATE sage_dispositivo SET expira_em = now() - interval '1 second'")
    assert b.post("/heartbeat").status_code == 401


def test_the_token_rotates_without_locking_the_bridge_out(cena: tuple[BridgeFalsa, Fluxo]) -> None:
    b, _ = cena
    antigo = b.token
    perdido = b.post("/token").json()["token"]                                 # a resposta perdeu-se pelo caminho
    novo = b.post("/token").json()["token"]
    b.token = novo
    assert b.post("/heartbeat").status_code == 200
    for t in (antigo, perdido):                                                # usado o novo, os outros morrem
        b.token = t
        assert b.post("/heartbeat").status_code == 401


def test_only_the_administration_manages_devices(api: TestClient, conn: psycopg.Connection) -> None:
    ana, adm = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.ADMINISTRACAO)
    with pytest.raises(Recusado):
        sage.criar_dispositivo(conn, nome="x", autor=ana)
    assert api.get("/api/bridge/dispositivos", headers=h(ana.id)).status_code == 403
    r = api.post("/api/bridge/dispositivos", headers=h(adm.id), json={"nome": "servidor"})
    assert r.status_code == 201
    b = BridgeFalsa(api, r.json()["token"])
    assert b.post("/heartbeat").status_code == 200
    assert api.post("/api/bridge/dispositivos", headers=h(adm.id), json={"nome": "outro"}).status_code == 409   # um escritor
    [d] = api.get("/api/bridge/dispositivos", headers=h(adm.id)).json()
    assert d["nome"] == "servidor" and "token" not in str(d)
    assert api.delete(f"/api/bridge/dispositivos/{d['id']}", headers=h(adm.id)).status_code == 204
    assert b.post("/heartbeat").status_code == 401
    acoes = [x[0] for x in conn.execute("SELECT acao FROM auditoria WHERE objeto_tipo = 'sage_dispositivo' ORDER BY id")]
    assert acoes == ["bridge.autorizada", "bridge.revogada"]


def test_two_leases_at_the_same_time_never_share_a_command(cena: tuple[BridgeFalsa, Fluxo]) -> None:
    b, _ = cena
    with ThreadPoolExecutor(4) as ex:
        obtidos = [c for c in ex.map(lambda _: b.lease(), range(4)) if c]
    assert len(obtidos) == 1
    assert b.lease() is None                                                   # um de cada vez (D22)


def test_contract_version_and_kill_switch(cena: tuple[BridgeFalsa, Fluxo], conn: psycopg.Connection) -> None:
    b, _ = cena
    assert b.post("/lease", {"contract_version": "9.9"}).status_code == 409
    set_flag(conn, "sage.escrita", False, autor="teste")
    assert b.post("/lease", {"contract_version": VERSAO}).status_code == 204


def test_an_expired_lease_goes_back_to_the_queue_with_a_higher_token(cena: tuple[BridgeFalsa, Fluxo],
                                                                     conn: psycopg.Connection) -> None:
    b, _ = cena
    c1 = b.lease()
    assert c1
    _expirar(conn)
    assert b.executando(c1) == 409                                             # tarde demais, e não chegou a executar
    c2 = b.lease()
    assert c2 and c2["id"] == c1["id"] and c2["lease_token"] > c1["lease_token"]
    assert b.executando(c1) == 409 and b.falhar(c1, "definitivo") == 409
    assert b.post(f"/comandos/{c2['id']}/renovar", {"lease_token": c2["lease_token"]}).status_code == 200
    assert b.post(f"/comandos/{c2['id']}/renovar", {"lease_token": c1["lease_token"]}).status_code == 409
    assert b.confirmar(c2, c2["payload"]["codigo"], "x") == 409                # sem EXECUTANDO não houve escrita
    assert b.post("/comandos/99999/executando", {"lease_token": 1}).status_code == 404


def test_an_unknown_outcome_only_moves_after_a_reading(cena: tuple[BridgeFalsa, Fluxo],
                                                       conn: psycopg.Connection) -> None:
    b, f = cena
    cmd = _ate_a_encomenda(b)
    _expirar(conn)                                                             # a Bridge caiu a meio
    assert b.lease() is None and comandos(conn, f.pid)[-1][2] == "INCERTO"
    ref = comandos(conn, f.pid)[-1][1]
    assert b.post("/heartbeat").json() == {"ler": [{"tipo": "encomendas", "referencia": ref}]}
    assert b.falhar(cmd, "definitivo") == 409                                  # falha tardia: rejeitada
    b.post("/leituras/encomendas", {"itens": [], "nao_encontrados": [ref]})
    c2 = b.lease()                                                             # não existia: pode repetir
    assert c2 and c2["id"] == cmd["id"] and b.executando(c2) == 204
    b.escrever(c2)
    assert b.falhar(c2, "resultado_desconhecido") == 204
    assert comandos(conn, f.pid)[-1][2] == "INCERTO"
    b.post("/leituras/encomendas", {"itens": [{"referencia": ref, "ref_sage": b.encomendas[ref]}]})
    assert comandos(conn, f.pid)[-1][2] == "CONFIRMADO" and estado_proposta_db(conn, f.pid) == "registada"
    assert len(b.encomendas) == 1


def test_an_order_with_another_total_is_an_exception(cena: tuple[BridgeFalsa, Fluxo],
                                                     conn: psycopg.Connection) -> None:
    b, f = cena
    _ate_a_encomenda(b)
    _expirar(conn)
    b.lease()
    ref = comandos(conn, f.pid)[-1][1]
    b.post("/leituras/encomendas", {"itens": [{"referencia": ref, "ref_sage": "BC1", "total": "1.00"}]})
    assert comandos(conn, f.pid)[-1][2] == "FALHADO" and estado_proposta_db(conn, f.pid) == "erro_sage"


def test_a_late_confirmation_with_the_right_reference_is_accepted(cena: tuple[BridgeFalsa, Fluxo],
                                                                  conn: psycopg.Connection) -> None:
    b, f = cena
    cmd = _ate_a_encomenda(b)
    _expirar(conn)
    ref, doc = b.escrever(cmd)
    assert b.confirmar(cmd, "LAC-P-2020-0001/1", doc) == 409
    assert b.confirmar(cmd, ref, doc) == 204
    assert b.confirmar(cmd, ref, doc) == 204                                   # repetir não faz mal
    assert b.confirmar(cmd, ref, "OUTRO") == 409
    assert comandos(conn, f.pid)[-1][2] == "CONFIRMADO"


def test_transient_errors_wait_and_then_give_up(cena: tuple[BridgeFalsa, Fluxo], conn: psycopg.Connection) -> None:
    b, f = cena
    for _ in range(sage.MAX_TENTATIVAS):
        conn.execute("UPDATE sage_comando SET disponivel_em = now()")
        cmd = b.lease()
        assert cmd and b.executando(cmd) == 204 and b.falhar(cmd, "transitorio", "sem rede") == 204
        assert b.lease() is None                                               # espera antes de repetir
    assert comandos(conn, f.pid)[0][2] == "FALHADO" and estado_proposta_db(conn, f.pid) == "erro_sage"


def test_a_definitive_error_stops_every_proposal_that_needs_it(cena: tuple[BridgeFalsa, Fluxo],
                                                               conn: psycopg.Connection) -> None:
    b, f = cena
    g = Fluxo(conn)                                                            # outra proposta à espera do mesmo artigo
    g.aprovar()
    pai, cmd = comandos(conn, f.pid)[0][1], b.lease()
    assert cmd
    conn.execute("INSERT INTO sage_comando (tipo, proposta_id, versao_id, referencia, payload, payload_hash, nonce,"
                 " assinatura, idempotency_key) VALUES ('CRIAR_ENCOMENDA', %s, %s, 'LAC-P-2026-0002/1', '{}', 'h', 'n',"
                 " 'a', 'k')", (g.pid, g.vid))
    conn.execute("INSERT INTO sage_comando_dependencia SELECT max(id), %s FROM sage_comando", (cmd["id"],))
    assert b.falhar(cmd, "definitivo", "código já usado <b>") == 204           # a Bridge pode recusar sem executar
    assert estado_proposta_db(conn, f.pid) == "erro_sage" and b.lease() is None
    assert conn.execute("SELECT count(*) FROM proposta_sage_erro WHERE proposta_id IN (%s, %s)",
                        (f.pid, g.pid)).fetchone() == (2,)
    assert projetar_notificacoes(conn) >= 2
    row = conn.execute("SELECT corpo FROM notificacao WHERE tipo = 'excecao_sage' AND proposta_id = %s",
                       (f.pid,)).fetchone()
    assert row and pai in row[0] and "código já usado" in row[0]
    assert pai in (sage.bloqueio_do_registo(conn, f.pid) or "")                # e vê-se na proposta
    assert "sage_comandos_falhados" in [a.codigo for a in sage.alertas_da_bridge(conn)]


def test_a_cancelled_order_is_never_handed_out(cena: tuple[BridgeFalsa, Fluxo], conn: psycopg.Connection) -> None:
    b, f = cena
    while (cmd := b.lease()) and cmd["tipo"] == "CRIAR_ARTIGO":
        b.executando(cmd)
        b.confirmar(cmd, *b.escrever(cmd))
    _expirar(conn)
    criar_versao(conn, proposta_id=f.pid, autor=f.ana)                          # pronta a faturar: só se cancela
    cancelar_proposta(conn, proposta_id=f.pid, motivo="x", autor=f.ana)        # depois de pedir alteração (C04);
    #                                                                             ninguém chegou a cancelar os comandos
    assert b.lease() is None
    assert b.encomendas == {}


def test_alerts_for_silence_and_orders_to_cancel_by_hand(cena: tuple[BridgeFalsa, Fluxo],
                                                         conn: psycopg.Connection) -> None:
    b, f = cena
    assert sage.alertas_da_bridge(conn) == []
    conn.execute("UPDATE sage_dispositivo SET criado_em = now() - interval '6 minutes'")
    assert [a.codigo for a in sage.alertas_da_bridge(conn)] == ["bridge_em_silencio"]
    b.post("/heartbeat")
    b.correr()
    assert sage.alertas_da_bridge(conn) == []
    criar_versao(conn, proposta_id=f.pid, autor=f.ana)
    cancelar_proposta(conn, proposta_id=f.pid, motivo="x", autor=f.ana)
    [a] = sage.alertas_da_bridge(conn)
    assert a.codigo == "sage_anular_a_mao" and "BC0001" in a.mensagem


def test_the_routes_are_the_ones_in_the_contract(api: TestClient) -> None:
    spec = yaml.safe_load((Path(__file__).parents[2] / "contracts" / "bridge.openapi.yaml").read_text(encoding="utf-8"))
    app = api.get("/api/openapi.json").json()["paths"]
    assert {p.removeprefix("/bridge/v0") for p in app if p.startswith("/bridge/")} == set(spec["paths"])
    assert spec["info"]["version"] == VERSAO == sage.CONTRATO
