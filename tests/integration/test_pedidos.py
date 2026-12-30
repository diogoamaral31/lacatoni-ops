"""PE-608: o comercial revê e confirma o rascunho do agente. A confirmação cria, numa só transação e em seu nome, a
proposta, as linhas, os pedidos de artigo e as tarefas de Design (ADR-0007). Sobre os dados de demonstração e os
emails simulados (PE-615)."""
from __future__ import annotations

import base64
import importlib.util
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import agente, comunicacao, design
from lacatoni_ops import comercial as com
from lacatoni_ops.agente.simulador import InterpretadorSimulado, injetar_simulados
from lacatoni_ops.ingestao import adicionar_caixa
from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from lacatoni_ops.platform.calendario import LISBOA
from lacatoni_ops.platform.consumidor import processar_um
from lacatoni_ops.platform.flags import set_flag
from lacatoni_ops.platform.storage import armazem_do_ambiente
from lacatoni_ops.web import criar_app
from tests.conftest import TEST_URL
from tests.helpers import novo_pedido_artigo

pytestmark = pytest.mark.db
APP = {"X-Requested-With": "lacatoni"}


def _seed() -> None:
    spec = importlib.util.spec_from_file_location("seed_demo", Path(__file__).parents[2] / "scripts" / "seed_demo.py")
    assert spec and spec.loader
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    modulo.main()


def _correr_agente(conn: psycopg.Connection) -> None:
    agente.semear(conn, so_sinteticas=True)
    passo = agente.passo_extrair(InterpretadorSimulado())
    while processar_um(conn, agente.FILA_EXTRAIR, passo) or processar_um(conn, agente.FILA_RESOLVER,
                                                                          agente.passo_resolver):
        pass


class Fluxo:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn
        self.api = TestClient(criar_app())
        self.id = {r[1]: int(r[0]) for r in conn.execute("SELECT id, nome FROM utilizador")}

    def h(self, nome: str) -> dict[str, str]:
        return {**APP, "X-Utilizador": str(self.id[nome])}

    def pedido(self, assunto: str) -> tuple[int, str, int]:
        """(id, nome do comercial, revisão)"""
        row = self.conn.execute(
            "SELECT p.id, u.nome, p.revisao FROM pedido_agente p JOIN mensagem m ON m.id = p.mensagem_id"
            " JOIN utilizador u ON u.id = p.comercial_id WHERE m.assunto = %s", (assunto,)).fetchone()
        assert row is not None
        return int(row[0]), str(row[1]), int(row[2])

    def outro(self, nome: str) -> str:
        return "Rui Comercial" if nome == "Ana Comercial" else "Ana Comercial"

    def put(self, pid: int, dono: str, corpo: dict[str, Any]) -> Any:
        return self.api.put(f"/api/pedidos/{pid}/rascunho", json=corpo, headers=self.h(dono))

    def confirmar(self, pid: int, dono: str, revisao: int) -> Any:
        return self.api.post(f"/api/pedidos/{pid}/confirmar", json={"revisao": revisao}, headers=self.h(dono))

    def propostas(self) -> int:
        return int(self.conn.execute("SELECT count(*) FROM proposta").fetchone()[0])  # type: ignore[index]


@pytest.fixture
def f(conn: psycopg.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fluxo:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_DEV_LOGIN", "1")
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    _seed()
    set_flag(conn, "agente.pedidos", True, autor="teste")
    injetar_simulados(conn, armazem_do_ambiente())
    _correr_agente(conn)
    return Fluxo(conn)


def test_the_commercial_confirms_and_design_gets_the_task(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("T-shirts de treino")             # artigo novo, sem preço na tabela
    antes = f.propostas()
    r = f.confirmar(pid, dono, rev)
    assert r.status_code == 422 and "escreve o preço" in r.json()["erro"]
    assert f.propostas() == antes

    r = f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 1, "preco_unit": "9.90"}]})
    assert r.status_code == 200 and r.json()["revisao"] == rev + 1
    r = f.confirmar(pid, dono, rev + 1)
    assert r.status_code == 200, r.text
    proposta = r.json()["proposta_id"]

    c = f.conn
    assert c.execute("SELECT cl.nome, u.nome FROM proposta p JOIN cliente cl ON cl.id = p.cliente_id"
                     " JOIN utilizador u ON u.id = p.comercial_id WHERE p.id = %s", (proposta,)).fetchone() == (
        "Atlético do Vale", dono)
    linhas = c.execute(
        "SELECT l.cor, l.tamanho, l.qtd, l.preco_unit, m.codigo, ma.codigo, pa.cores FROM proposta_linha l"
        " JOIN proposta_versao v ON v.id = l.versao_id JOIN pedido_artigo pa ON pa.id = l.pedido_artigo_id"
        " LEFT JOIN molde m ON m.id = pa.molde_id LEFT JOIN malha ma ON ma.id = pa.malha_id"
        " WHERE v.proposta_id = %s ORDER BY l.tamanho", (proposta,)).fetchall()
    assert linhas == [("BRBR", "LL", 20, Decimal("9.9000"), "126", "EO", ["BR"]),
                      ("BRBR", "MM", 30, Decimal("9.9000"), "126", "EO", ["BR"])]
    tarefa = c.execute("SELECT briefing, criada_por FROM design_tarefa WHERE proposta_id = %s", (proposta,)).fetchall()
    assert len(tarefa) == 1 and tarefa[0][1] == f.id[dono]
    assert "emblema do clube no peito" in tarefa[0][0] and "T-shirt" in tarefa[0][0]
    assert c.execute("SELECT p.estado, p.proposta_id, p.confirmado_por, m.proposta_id FROM pedido_agente p"
                     " JOIN mensagem m ON m.id = p.mensagem_id WHERE p.id = %s", (pid,)).fetchone() == (
        "confirmado", proposta, f.id[dono], proposta)

    assert f.confirmar(pid, dono, rev + 1).status_code == 409                 # outra vez: nada se duplica
    assert f.confirmar(pid, dono, rev + 2).status_code == 409
    assert f.propostas() == antes + 1


def test_existing_articles_get_their_skus_and_the_table_price_of_the_whole_quantity(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("Repetição dos polos")             # 26LC012COAZBR, tabela: 12,50 (1+) e 11,20 (50+)
    r = f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 1, "quantidades": [
        {"codigo": "MM", "quantidade": 30}, {"codigo": "LL", "quantidade": 30}]}]})
    assert r.status_code == 200, r.text
    detalhe = f.api.get(f"/api/pedidos/{pid}", headers=f.h(dono)).json()
    assert detalhe["linhas"][0]["preco_unit"] == "11.20"         # 60 no total: o escalão de 50
    r = f.confirmar(pid, dono, r.json()["revisao"])
    assert r.status_code == 200, r.text
    assert f.conn.execute(
        "SELECT s.codigo, l.qtd, l.preco_unit, l.preco_tabela_valor FROM proposta_linha l JOIN sku s ON s.id = l.sku_id"
        " JOIN proposta_versao v ON v.id = l.versao_id WHERE v.proposta_id = %s ORDER BY s.codigo",
        (r.json()["proposta_id"],)).fetchall() == [
        ("26LC012COAZBRLL", 30, Decimal("11.2000"), Decimal("11.2000")),
        ("26LC012COAZBRMM", 30, Decimal("11.2000"), Decimal("11.2000"))]
    assert f.conn.execute("SELECT count(*) FROM design_tarefa WHERE proposta_id = %s",
                          (r.json()["proposta_id"],)).fetchone() == (0,)


def test_a_stale_revision_is_a_conflict_and_changes_nothing(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("Polos para a equipa B")
    assert f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 1, "preco_unit": "13"}]}).status_code == 200
    r = f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 1, "preco_unit": "1"}]})
    assert r.status_code == 409
    assert f.confirmar(pid, dono, rev).status_code == 409
    assert f.conn.execute("SELECT preco_unit, preco_origem FROM pedido_agente_linha WHERE pedido_id = %s",
                          (pid,)).fetchone() == (Decimal("13.00"), "humano")


def test_a_draft_with_open_questions_does_not_confirm(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("Pedido de orçamento")             # sem cliente, linha por decidir, sem tamanhos
    antes = f.propostas()
    r = f.confirmar(pid, dono, rev)
    assert r.status_code == 422
    for parte in ("escolhe o cliente", "linha 1"):
        assert parte in r.json()["erro"]
    detalhe = f.api.get(f"/api/pedidos/{pid}", headers=f.h(dono)).json()
    assert detalhe["bloqueios"] and detalhe["pode_confirmar"] is False
    assert f.propostas() == antes


def test_a_new_article_with_similar_ones_needs_a_reason(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("Polos para a equipa B")           # existe: passar a novo pede o motivo
    r = f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 1, "decisao": "novo", "briefing": "Polo com gola nova."}]})
    assert r.status_code == 200, r.text
    r = f.confirmar(pid, dono, rev + 1)
    assert r.status_code == 422 and "motivo" in r.json()["erro"]
    r = f.put(pid, dono, {"revisao": rev + 1, "linhas": [{"ordem": 1, "motivo_nao_reutilizar": "gola diferente"}]})
    assert r.status_code == 200
    r = f.confirmar(pid, dono, rev + 2)
    assert r.status_code == 200, r.text
    assert f.conn.execute("SELECT pa.motivo_nao_reutilizar FROM pedido_artigo pa JOIN proposta_linha l"
                          " ON l.pedido_artigo_id = pa.id JOIN proposta_versao v ON v.id = l.versao_id"
                          " WHERE v.proposta_id = %s LIMIT 1", (r.json()["proposta_id"],)).fetchone() == ("gola diferente",)


def test_a_failure_midway_leaves_no_proposal(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("Repetição dos polos")             # XS não existe neste artigo
    r = f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 1, "quantidades": [
        {"codigo": "MM", "quantidade": 5}, {"codigo": "XS", "quantidade": 5}]}]})
    assert r.status_code == 200, r.text
    antes = f.propostas()
    r = f.confirmar(pid, dono, rev + 1)
    assert r.status_code == 422 and "XS" in r.json()["erro"]
    assert f.propostas() == antes
    assert f.api.get(f"/api/pedidos/{pid}/estado", headers=f.h(dono)).json()["estado"] == "rascunho_pronto"


def test_only_the_owner_confirms_and_others_do_not_see_it(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("Polos com nomes")
    for papel in ("Marta Design", "Paulo Validador"):
        assert f.api.get("/api/pedidos", headers=f.h(papel)).status_code == 403
    outro = f.outro(dono)
    assert f.api.get(f"/api/pedidos/{pid}", headers=f.h(outro)).status_code == 404
    assert f.confirmar(pid, outro, rev).status_code == 404
    proprios = [p["id"] for p in f.api.get("/api/pedidos", headers=f.h(dono)).json()]
    donos = {r[0] for r in f.conn.execute("SELECT comercial_id FROM pedido_agente WHERE id = ANY(%s)", (proprios,))}
    assert pid in proprios and donos == {f.id[dono]}                                   # só os seus
    assert len(f.api.get("/api/pedidos", headers=f.h("Admin Lacatoni")).json()) == 8   # vê todos
    assert f.confirmar(pid, "Admin Lacatoni", rev).status_code == 403                 # mas não confirma


def test_a_personal_mailbox_of_someone_else_is_404_even_for_the_administration(f: Fluxo) -> None:
    adicionar_caixa(f.conn, endereco="ana.sim@lacatoni.local", tipo="PESSOAL", dono_id=f.id["Ana Comercial"],
                    sintetica=True)
    injetar_simulados(f.conn, armazem_do_ambiente(), caixa="ana.sim@lacatoni.local", ids=["nao-pedido"])
    _correr_agente(f.conn)
    pid = int(f.conn.execute("SELECT max(id) FROM pedido_agente").fetchone()[0])  # type: ignore[index]
    assert f.api.get(f"/api/pedidos/{pid}", headers=f.h("Ana Comercial")).status_code == 200
    assert f.api.get(f"/api/pedidos/{pid}", headers=f.h("Admin Lacatoni")).status_code == 404


def test_the_state_is_never_cached(f: Fluxo) -> None:
    pid, dono, _ = f.pedido("Polos com nomes")
    r = f.api.get(f"/api/pedidos/{pid}/estado", headers=f.h(dono))
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.json()["estado"] == "rascunho_pronto"


def test_discarding_leaves_the_email_in_triage(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("Equipamentos para a próxima época")
    r = f.api.post(f"/api/pedidos/{pid}/descartar", json={"revisao": rev, "motivo": "pede só catálogos"},
                   headers=f.h(dono))
    assert r.status_code == 200, r.text
    assert f.conn.execute("SELECT p.estado, p.motivo, m.estado FROM pedido_agente p JOIN mensagem m"
                          " ON m.id = p.mensagem_id WHERE p.id = %s", (pid,)).fetchone() == (
        "descartado", "pede só catálogos", "por_triar")


def test_with_the_agent_off_the_routes_do_not_exist(f: Fluxo) -> None:
    pid, dono, _ = f.pedido("Polos com nomes")
    assert f.api.get("/api/me", headers=f.h(dono)).json()["pedidos"] is True
    set_flag(f.conn, "agente.pedidos", False, autor="teste")
    assert f.api.get("/api/pedidos", headers=f.h(dono)).status_code == 404
    assert f.api.get(f"/api/pedidos/{pid}", headers=f.h(dono)).status_code == 404
    assert f.api.get("/api/me", headers=f.h(dono)).json()["pedidos"] is False


def test_picking_an_article_on_a_new_line_makes_it_existing(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("Encomenda para o torneio")       # linha 2: polos piqué brancos, novo
    r = f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 2, "sku_codigo": "26LC012COAZBR"}]})
    assert r.status_code == 200, r.text
    linha = f.api.get(f"/api/pedidos/{pid}", headers=f.h(dono)).json()["linhas"][1]
    assert (linha["decisao"], linha["sku_codigo"], linha["cor"], linha["preco_origem"]) == (
        "existente", "26LC012COAZBR", "AZBR", "tabela")
    r = f.put(pid, dono, {"revisao": rev + 1, "linhas": [{"ordem": 2, "decisao": "novo", "sku_codigo": "26LC012COAZBR"}]})
    assert r.status_code == 422
    r = f.put(pid, dono, {"revisao": rev + 1, "linhas": [{"ordem": 2, "sku_codigo": "26LC012COXXXX"}]})
    assert r.status_code == 422 and "não existe" in r.json()["erro"]


# --- PE-614: preços praticados -----------------------------------------------------------------------------------------

def _praticados(c: psycopg.Connection) -> list[tuple[Any, ...]]:
    return c.execute(
        "SELECT pp.molde, pp.malha, pp.cor, cl.nome, pp.preco, u.nome, pp.proposta_id, pp.criado_em::date = current_date"
        " FROM preco_praticado pp JOIN cliente cl ON cl.id = pp.cliente_id JOIN utilizador u ON u.id = pp.utilizador_id"
        " ORDER BY pp.id").fetchall()


def _ultimo(f: Fluxo, assunto: str) -> tuple[int, str, int]:
    row = f.conn.execute(
        "SELECT p.id, u.nome, p.revisao FROM pedido_agente p JOIN mensagem m ON m.id = p.mensagem_id"
        " JOIN utilizador u ON u.id = p.comercial_id WHERE m.assunto = %s ORDER BY p.id DESC LIMIT 1",
        (assunto,)).fetchone()
    assert row is not None
    return int(row[0]), str(row[1]), int(row[2])


def _de_novo(f: Fluxo, caso: str, *, so_para: str) -> None:
    """O mesmo email volta a chegar, e só `so_para` está ativo para o receber."""
    outro = f.id[f.outro(so_para)]
    f.conn.execute("UPDATE utilizador SET ativo = false WHERE id = %s", (outro,))
    try:
        assert injetar_simulados(f.conn, armazem_do_ambiente(), ids=[caso]) == 1
        _correr_agente(f.conn)
    finally:
        f.conn.execute("UPDATE utilizador SET ativo = true WHERE id = %s", (outro,))


def _preco(f: Fluxo, pid: int) -> tuple[Any, ...]:
    row = f.conn.execute("SELECT preco_unit, preco_origem FROM pedido_agente_linha WHERE pedido_id = %s AND ordem = 1",
                         (pid,)).fetchone()
    assert row is not None
    return tuple(row)


def _quem(f: Fluxo, nome: str) -> Utilizador:
    papeis = frozenset(Papel(r[0]) for r in f.conn.execute(
        "SELECT papel FROM utilizador_papel WHERE utilizador_id = %s", (f.id[nome],)))
    return Utilizador(f.id[nome], papeis)


def test_a_typed_price_without_a_table_price_is_kept_and_suggested_next_time(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("T-shirts de treino")             # artigo novo, sem preço na tabela
    assert f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 1, "preco_unit": "9.90"}]}).status_code == 200
    proposta = f.confirmar(pid, dono, rev + 1).json()["proposta_id"]
    assert _praticados(f.conn) == [("126", "EO", "BRBR", "Atlético do Vale", Decimal("9.90"), dono, proposta, True)]

    # um preço mais recente do mesmo artigo, mas para outro cliente: o do próprio cliente ganha
    clientes = {r[1]: int(r[0]) for r in f.conn.execute("SELECT id, nome FROM cliente")}
    leoes = com.criar_proposta(f.conn, cliente_id=clientes["Leões do Clube, S.A."], comercial=_quem(f, dono)).id
    com.registar_preco_praticado(f.conn, proposta_id=leoes, molde="126", malha="EO", cor="BRBR",
                                 preco=Decimal("8.00"), autor=_quem(f, dono))

    _de_novo(f, "artigo-novo", so_para=dono)
    novo, quem, rev2 = _ultimo(f, "T-shirts de treino")
    assert novo != pid and quem == dono
    assert _preco(f, novo) == (Decimal("9.90"), "praticado")
    d = f.api.get(f"/api/pedidos/{novo}", headers=f.h(dono)).json()
    assert (d["linhas"][0]["preco_unit"], d["linhas"][0]["preco_origem"]) == ("9.90", "praticado")
    assert d["bloqueios"] == []

    # outra cor: não há preço praticado; a mesma cor outra vez: volta a sugestão
    assert f.put(novo, dono, {"revisao": rev2, "linhas": [{"ordem": 1, "cor": "AZBR"}]}).status_code == 200
    assert _preco(f, novo) == (None, None)
    assert f.put(novo, dono, {"revisao": rev2 + 1, "linhas": [{"ordem": 1, "cor": "BRBR"}]}).status_code == 200
    assert _preco(f, novo) == (Decimal("9.90"), "praticado")
    # outro cliente: a sugestão passa a ser a desse cliente
    r = f.put(novo, dono, {"revisao": rev2 + 2, "cliente_id": clientes["Leões do Clube, S.A."]})
    assert r.status_code == 200, r.text
    assert _preco(f, novo) == (Decimal("8.00"), "praticado")

    # aceitar a sugestão também é praticar o preço: fica registado de novo, com esta proposta
    r = f.confirmar(novo, dono, rev2 + 3)
    assert r.status_code == 200, r.text
    assert _praticados(f.conn)[-1] == ("126", "EO", "BRBR", "Leões do Clube, S.A.", Decimal("8.00"), dono,
                                       r.json()["proposta_id"], True)


def test_the_suggestion_only_uses_prices_the_commercial_could_already_see(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("T-shirts de treino")
    assert f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 1, "preco_unit": "9.90"}]}).status_code == 200
    assert f.confirmar(pid, dono, rev + 1).status_code == 200

    outro = f.outro(dono)
    _de_novo(f, "artigo-novo", so_para=outro)
    novo, quem, _ = _ultimo(f, "T-shirts de treino")
    assert quem == outro
    assert _preco(f, novo) == (None, None)                       # a proposta do colega não é dele
    d = f.api.get(f"/api/pedidos/{novo}", headers=f.h(outro)).json()
    assert "linha 1: sem preço na tabela: escreve o preço" in d["bloqueios"]


def test_a_price_over_a_table_price_is_not_kept(f: Fluxo) -> None:
    pid, dono, rev = f.pedido("Repetição dos polos")             # existente, com preço da tabela
    assert _preco(f, pid)[1] == "tabela"
    assert f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 1, "preco_unit": "13.00"}]}).status_code == 200
    assert f.confirmar(pid, dono, rev + 1).status_code == 200
    assert _praticados(f.conn) == []


def test_the_client_price_comes_first_then_the_most_recent_visible_one(f: Fluxo) -> None:
    c = f.conn
    ana, rui, admin = _quem(f, "Ana Comercial"), _quem(f, "Rui Comercial"), _quem(f, "Admin Lacatoni")
    cl = {r[1]: int(r[0]) for r in c.execute("SELECT id, nome FROM cliente")}
    leoes, vale, novo = cl["Leões do Clube, S.A."], cl["Atlético do Vale"], cl["Cliente Novo, Lda."]
    art = {"molde": "126", "malha": "EO", "cor": "BRBR"}

    def praticar(quem: Utilizador, cliente: int, preco: str) -> None:
        p = com.criar_proposta(c, cliente_id=cliente, comercial=quem).id
        com.registar_preco_praticado(c, proposta_id=p, preco=Decimal(preco), autor=quem, **art)

    praticar(ana, leoes, "10.00")
    praticar(ana, vale, "11.00")
    praticar(rui, leoes, "12.00")

    def sugere(quem: Utilizador, cliente: int | None, **outro: str) -> Any:
        return com.preco_praticado(c, para=quem, cliente_id=cliente, **{**art, **outro})

    assert sugere(ana, leoes) == Decimal("10.00")               # o do cliente, mesmo sendo mais antigo
    assert sugere(ana, novo) == Decimal("11.00")                # senão o mais recente que ela pode ver
    assert sugere(ana, None) == Decimal("11.00")
    assert sugere(rui, vale) == Decimal("12.00")                # o da Ana para o Vale não é dele
    assert sugere(admin, novo) == Decimal("12.00")              # quem vê todas as propostas vê todos os preços
    assert sugere(ana, leoes, cor="AZBR") is None
    assert sugere(_quem(f, "Nuno Produção"), leoes) is None     # não vê propostas

    p = com.criar_proposta(c, cliente_id=leoes, comercial=ana).id
    with pytest.raises(Recusado):                               # só o dono da proposta regista
        com.registar_preco_praticado(c, proposta_id=p, preco=Decimal("9.00"), autor=rui, **art)
    with pytest.raises(ValueError):
        com.registar_preco_praticado(c, proposta_id=p, preco=Decimal("0"), autor=ana, **art)


# --- PE-609: o pedido à Design, a fase da proposta e o aviso ----------------------------------------------------------

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"1" * 40).decode()


def _proximo(mes: int, dia: int) -> date:
    hoje = date.today()
    return date(hoje.year if (hoje.month, hoje.day) <= (mes, dia) else hoje.year + 1, mes, dia)


def _confirmar_tshirts(f: Fluxo) -> tuple[int, str, int]:
    """(pedido, dono, proposta)"""
    pid, dono, rev = f.pedido("T-shirts de treino")
    assert f.put(pid, dono, {"revisao": rev, "linhas": [{"ordem": 1, "preco_unit": "9.90"}]}).status_code == 200
    r = f.confirmar(pid, dono, rev + 1)
    assert r.status_code == 200, r.text
    return pid, dono, int(r.json()["proposta_id"])


def _entregar(f: Fluxo, tarefa: int) -> None:
    r = f.api.post(f"/api/design/tarefas/{tarefa}/maquete", json={"nome": "maquete.png", "tipo": "image/png",
                                                                   "conteudo_base64": PNG}, headers=f.h("Marta Design"))
    assert r.status_code == 201, r.text


def _avisos(f: Fluxo, proposta: int) -> list[tuple[str, int | None]]:
    comunicacao.projetar_notificacoes(f.conn)
    return [(str(r[0]), r[1]) for r in f.conn.execute(
        "SELECT tipo, destinatario_id FROM notificacao WHERE proposta_id = %s AND tipo IN"
        " ('maquete_entregue', 'pronta_a_enviar') ORDER BY id", (proposta,))]


def test_the_design_request_carries_the_article_the_briefing_and_the_deadline(f: Fluxo) -> None:
    pid, dono, _ = f.pedido("T-shirts de treino")                # "até 15 de março"
    d = f.api.get(f"/api/pedidos/{pid}", headers=f.h(dono)).json()
    assert d["prazo"] == _proximo(3, 15).isoformat()
    assert f.api.get(f"/api/pedidos/{f.pedido('Polos com nomes')[0]}",
                     headers=f.h(f.pedido("Polos com nomes")[1])).json()["prazo"] is None

    _, _, proposta = _confirmar_tshirts(f)
    tarefas = f.api.get("/api/design/tarefas", headers=f.h("Marta Design")).json()
    t = next(t for t in tarefas if t["proposta_id"] == proposta)
    assert datetime.fromisoformat(t["prazo"]) == datetime.combine(_proximo(3, 15), time(18, 0), tzinfo=LISBOA)
    assert "t-shirt" in t["artigo"].lower()
    assert "emblema do clube no peito" in t["briefing"] and "Prazo pedido pelo cliente: até 15 de março" in t["briefing"]


def test_the_phase_follows_the_mockups_and_the_sending(f: Fluxo) -> None:
    pid, dono, proposta = _confirmar_tshirts(f)

    def fase() -> Any:
        um = f.api.get(f"/api/pedidos/{pid}", headers=f.h(dono)).json()["fase"]
        lista = f.api.get("/api/pedidos", headers=f.h(dono)).json()
        assert next(i for i in lista if i["id"] == pid)["fase"] == um
        return um

    assert fase() == {"fase": "aguarda_maquete", "maquetes": 1, "entregues": 0}
    assert next(i for i in f.api.get("/api/pedidos", headers=f.h(dono)).json()
                if i["estado"] == "rascunho_pronto")["fase"] is None          # só os confirmados têm fase
    tarefa = int(f.conn.execute("SELECT id FROM design_tarefa WHERE proposta_id = %s", (proposta,)).fetchone()[0])  # type: ignore[index]
    _entregar(f, tarefa)
    assert fase() == {"fase": "pronta_a_enviar", "maquetes": 1, "entregues": 1}

    vid = int(f.conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s", (proposta,)).fetchone()[0])  # type: ignore[index]
    r = f.api.post(f"/api/versoes/{vid}/envio", json={"para": "sonia@atletico.pt"}, headers=f.h(dono))
    assert r.status_code == 201, r.text
    assert fase()["fase"] == "pronta_a_enviar"                   # pré-visualizar não é enviar
    r = f.api.post(f"/api/envios/{r.json()['envio_id']}/confirmar", headers=f.h(dono))
    assert r.status_code == 200, r.text
    assert fase() == {"fase": "enviada", "maquetes": 1, "entregues": 1}


def test_the_last_mockup_tells_the_commercial_once(f: Fluxo) -> None:
    pid, dono, proposta = _confirmar_tshirts(f)
    eu = _quem(f, dono)
    vid = int(f.conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s", (proposta,)).fetchone()[0])  # type: ignore[index]
    outro = novo_pedido_artigo(f.conn)
    com.adicionar_grelha(f.conn, versao_id=vid, autor=eu, revisao=com.revisao_da_versao(f.conn, vid), cor="AZAZ",
                         preco_unit=Decimal("7.00"), quantidades={"MM": 5}, pedido_artigo_id=outro)
    design.criar_tarefa(f.conn, proposta_id=proposta, pedido_artigo_id=outro, briefing="calções azuis", autor=eu)
    t1, t2 = (int(r[0]) for r in f.conn.execute(
        "SELECT id FROM design_tarefa WHERE proposta_id = %s ORDER BY id", (proposta,)))

    _entregar(f, t1)
    assert _avisos(f, proposta) == [("maquete_entregue", f.id[dono])]
    _entregar(f, t2)                                             # a última: pronta a enviar
    assert _avisos(f, proposta) == [("maquete_entregue", f.id[dono]), ("pronta_a_enviar", f.id[dono])]
    assert _avisos(f, proposta) == [("maquete_entregue", f.id[dono]), ("pronta_a_enviar", f.id[dono])]
    corpo = f.conn.execute("SELECT assunto, corpo FROM notificacao WHERE tipo = 'pronta_a_enviar'").fetchone()
    assert corpo is not None and corpo[0].startswith("Pronta a enviar") and "última maquete" in corpo[1]


# --- PE-612: a triagem liga ao pedido; a Design vê maquetes e atrasos --------------------------------------------------

def _triagem(f: Fluxo, quem: str) -> dict[str, Any]:
    r = f.api.get("/api/triagem", headers=f.h(quem))
    assert r.status_code == 200, r.text
    return {i["assunto"]: i for i in r.json()}


def test_the_triage_shows_the_agent_class_and_links_to_the_pedido(f: Fluxo) -> None:
    pid, dono, _ = f.pedido("T-shirts de treino")
    nao, dono_nao, _ = f.pedido("Comprovativo de pagamento")
    meus = _triagem(f, dono)
    assert meus["T-shirts de treino"]["pedido"] == {"id": pid, "classe": "pedido", "estado": "rascunho_pronto"}
    if dono_nao == dono:
        assert meus["Comprovativo de pagamento"]["pedido"] == {"id": nao, "classe": "nao_pedido", "estado": "nao_pedido"}
    assert _triagem(f, f.outro(dono))["T-shirts de treino"]["pedido"] is None      # o pedido não é dele
    set_flag(f.conn, "agente.pedidos", False, autor="teste")
    assert _triagem(f, dono)["T-shirts de treino"]["pedido"] is None


def test_the_design_list_has_the_mockups_and_says_when_it_is_late(f: Fluxo) -> None:
    _, _, proposta = _confirmar_tshirts(f)

    def tarefa() -> dict[str, Any]:
        ts = f.api.get("/api/design/tarefas", headers=f.h("Marta Design")).json()
        return next(t for t in ts if t["proposta_id"] == proposta)

    t = tarefa()
    assert (t["maquetes"], t["atrasada"]) == ([], False)
    f.conn.execute("UPDATE design_tarefa SET prazo = now() - interval '1 day' WHERE id = %s", (t["id"],))
    assert tarefa()["atrasada"] is True
    _entregar(f, t["id"])
    t = tarefa()
    assert t["atrasada"] is False                                 # entregue já não está atrasada
    assert [(m["n"], m["nome"]) for m in t["maquetes"]] == [(1, "maquete.png")] and len(t["maquetes"][0]["hash"]) == 64
    r = f.api.get(f"/api/ficheiros/{t['maquetes'][0]['hash']}", headers=f.h("Marta Design"))
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
