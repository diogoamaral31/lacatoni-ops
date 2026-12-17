"""PE-124: as propostas em curso entram como v1 ou ficam de fora com motivo, e o uso da app mede-se por semana."""
from __future__ import annotations

import base64
from datetime import date
from decimal import Decimal

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops import adocao
from lacatoni_ops.catalogo import ArtigoSage, adicionar_valor, importar_artigos
from lacatoni_ops.comercial import Conflito, carregar_snapshot, criar_proposta, estado_proposta_db
from lacatoni_ops.operacao import alertas_da_operacao
from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from tests.helpers import novo_cliente, novo_utilizador
from tests.integration.test_web_api import api, h

pytestmark = pytest.mark.db
__all__ = ["api"]
CAB = "referencia;cliente;comercial;artigo;descricao;cor;tamanho;quantidade;preco;fora\n"


@pytest.fixture
def base(conn: psycopg.Connection) -> tuple[Utilizador, Utilizador]:
    adm, ana = novo_utilizador(conn, Papel.ADMINISTRACAO), novo_utilizador(conn, Papel.COMERCIAL)
    conn.execute("UPDATE utilizador SET email = 'ana@x.pt' WHERE id = %s", (ana.id,))
    conn.execute("INSERT INTO cliente (nome, codigo_sage) VALUES ('Clube Ágil', 'C01'), ('Repetido', 'C02'), ('REPETIDO', 'C03')")
    for c in ("AZ", "BR"):
        adicionar_valor(conn, "cor", c, c)
    adicionar_valor(conn, "tamanho", "XL", "XL", ordem=1)
    adicionar_valor(conn, "tamanho", "MM", "M", ordem=0)
    importar_artigos(conn, [ArtigoSage("26LC012COAZBRXL", "PACAB")])
    return adm, ana


def csv(*linhas: str) -> bytes:
    return (CAB + "\n".join(linhas) + "\n").encode()


def test_each_proposal_becomes_a_draft_of_its_owner(conn: psycopg.Connection, base: tuple[Utilizador, Utilizador]) -> None:
    adm, ana = base
    r = adocao.importar(conn, csv(
        "P1;clube ágil;ANA@x.pt;26LC012COAZBRXL;;;;10;12,50;",
        "P1;C01;ana@x.pt;;Camisola de treino;AZBR;M;5;1.234,50;",
        "P1;C01;ana@x.pt;;camisola de treino;BRAZ;XL;6;9;",
        "P2;Clube Antigo;;;;;;;;já está em produção"), autor=adm)
    assert (r.criadas, r.fora, r.erros) == (1, 1, ())
    p1, p2 = adocao.tratadas(conn, autor=adm)
    assert (p1.referencia, p1.motivo) == ("P1", None) and (p1.comercial or "").startswith("U")
    assert (p2.proposta_id, p2.motivo) == (None, "já está em produção")
    assert p1.proposta_id and estado_proposta_db(conn, p1.proposta_id) == "em_preparacao"
    row = conn.execute("SELECT p.comercial_id, v.id, v.n, v.estado FROM proposta p JOIN proposta_versao v"
                       " ON v.proposta_id = p.id").fetchall()
    assert len(row) == 1 and (row[0][0], row[0][2], row[0][3]) == (ana.id, 1, "rascunho")
    linhas = list(carregar_snapshot(conn, row[0][1]).values())
    assert [(x.cor, x.tamanho, x.qtd, x.preco_unit) for x in linhas] == [
        ("AZBR", "XL", 10, Decimal("12.5")), ("AZBR", "MM", 5, Decimal("1234.5")), ("BRAZ", "XL", 6, Decimal(9))]
    assert linhas[1].pedido_artigo_id == linhas[2].pedido_artigo_id is not None      # a mesma peça, um só pedido
    assert conn.execute("SELECT autor FROM evento WHERE tipo = 'proposta_importada'").fetchall() == [(adm.id,)]


def test_the_preview_writes_nothing_and_points_to_the_line(conn: psycopg.Connection,
                                                           base: tuple[Utilizador, Utilizador]) -> None:
    adm, _ = base
    dados = csv(
        "A;Ninguém;ana@x.pt;26LC012COAZBRXL;;;;1;1;", "B;C01;rui@x.pt;26LC012COAZBRXL;;;;1;1;",
        "C;C01;ana@x.pt;26LC012COAZBRMM;;;;1;1;", "D;C01;ana@x.pt;;;AZBR;M;1;1;",
        "E;C01;ana@x.pt;;Polo;ZZBR;M;1;1;", "F;C01;ana@x.pt;;Polo;AZBR;XXL;1;1;",
        "G;C01;ana@x.pt;26LC012COAZBRXL;;;;0;1;", "H;C01;ana@x.pt;26LC012COAZBRXL;;;;1;1.234;",
        "I;repetido;ana@x.pt;26LC012COAZBRXL;;;;1;1;", "J;C01;ana@x.pt;26LC012COAZBRXL;;BRAZ;;1;1;",
        "K;C01;ana@x.pt;26LC012COAZBRXL;;;;1;1;", "K;C02;ana@x.pt;26LC012COAZBRXL;;;;1;1;",
        ";C01;ana@x.pt;26LC012COAZBRXL;;;;1;1;", "L;C01;ana@x.pt;26LC012COAZBRXL;;;;1;1;")
    pv = adocao.pre_visualizar(conn, dados, autor=adm)
    assert {e.linha for e in pv.erros} == {2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14}
    textos = {e.linha: e.motivo for e in pv.erros}
    assert "cliente" in textos[2] and "comercial" in textos[3] and "não existe" in textos[4]
    assert "mais do que um" in textos[10] and "1.234" in textos[9] and "outro cliente" in textos[13]
    assert [p.referencia for p in pv.propostas] == ["L"] and pv.propostas[0].total == Decimal(1)
    assert conn.execute("SELECT count(*) FROM proposta").fetchone() == (0,)
    r = adocao.importar(conn, dados, autor=adm)                                   # as boas entram, as outras esperam correção
    assert r.criadas == 1 and len(r.por_tratar) == 11 and "K" in r.por_tratar


def test_importing_again_does_not_duplicate_and_an_exclusion_can_be_undone(
        conn: psycopg.Connection, base: tuple[Utilizador, Utilizador]) -> None:
    adm, _ = base
    um = "P1;C01;ana@x.pt;26LC012COAZBRXL;;;;1;1;"
    assert adocao.importar(conn, csv(um, "P2;x;;;;;;;;fica fora"), autor=adm).criadas == 1
    r = adocao.importar(conn, csv(um, um.replace("P1", "P2")), autor=adm)
    assert (r.criadas, r.ja_tratadas) == (1, 1)
    assert all(t.proposta_id for t in adocao.tratadas(conn, autor=adm))
    assert adocao.importar(conn, csv("P1;x;;;;;;;;afinal não"), autor=adm).ja_tratadas == 1   # já há proposta: cancela-se na app
    assert conn.execute("SELECT count(*) FROM proposta").fetchone() == (2,)


def test_bad_files(conn: psycopg.Connection, base: tuple[Utilizador, Utilizador]) -> None:
    adm, ana = base
    for dados, texto in ((b"", "vazio"), (b"referencia;cliente\nA;B\n", "colunas em falta"), (b"\x00\x01", "texto"),
                         (CAB.encode(), "sem linhas")):
        with pytest.raises(ValueError, match=texto):
            adocao.pre_visualizar(conn, dados, autor=adm)
    excel = (CAB + "P1;Clube Ágil;ana@x.pt;26LC012COAZBRXL;;;;1;1;\n").encode("cp1252")        # o CSV do Excel português
    assert adocao.pre_visualizar(conn, excel, autor=adm).erros == ()
    for f in (adocao.pre_visualizar, adocao.importar):
        with pytest.raises(Recusado):
            f(conn, csv("P1;C01;ana@x.pt;26LC012COAZBRXL;;;;1;1;"), autor=ana)


def test_weekly_use_leaves_the_imported_ones_out(conn: psycopg.Connection, base: tuple[Utilizador, Utilizador]) -> None:
    adm, ana = base
    adocao.importar(conn, csv("P1;C01;ana@x.pt;26LC012COAZBRXL;;;;1;1;"), autor=adm)
    p = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=ana)
    # domingo às 23:30 em Lisboa (verão) ainda é a semana de 1 de junho
    conn.execute("UPDATE proposta SET criada_em = '2026-06-07 22:30+00' WHERE id = %s", (p.id,))
    adocao.registar_pedidos(conn, semana=date(2026, 6, 3), pedidos=4, autor=adm)               # qualquer dia da semana serve
    atual, junho = adocao.uso_semanal(conn, date(2026, 6, 10), semanas=2, autor=adm)
    assert (atual.semana, atual.criadas, atual.pedidos, atual.taxa) == (date(2026, 6, 8), 0, None, None)
    assert (junho.semana, junho.criadas, junho.pedidos, junho.taxa) == (date(2026, 6, 1), 1, 4, 0.25)
    assert list(junho.por_comercial.values()) == [1]
    adocao.registar_pedidos(conn, semana=date(2026, 6, 1), pedidos=2, autor=adm)               # corrigir
    assert adocao.uso_semanal(conn, date(2026, 6, 10), semanas=2, autor=adm)[1].taxa == 0.5
    with pytest.raises(ValueError):
        adocao.registar_pedidos(conn, semana=date(2026, 6, 1), pedidos=-1, autor=adm)
    with pytest.raises(Conflito):
        adocao.registar_pedidos(conn, semana=date(2999, 1, 1), pedidos=1, autor=adm)


def test_a_week_without_numbers_is_remembered_once_the_pilot_started(
        conn: psycopg.Connection, base: tuple[Utilizador, Utilizador]) -> None:
    adm, _ = base
    assert alertas_da_operacao(conn, expiram={}) == []                            # o piloto ainda não começou
    adocao.registar_pedidos(conn, semana=date(2026, 6, 1), pedidos=4, autor=adm)
    assert adocao.semana_por_registar(conn, date(2026, 6, 14)) is None
    assert adocao.semana_por_registar(conn, date(2026, 6, 15)) == date(2026, 6, 8)
    assert [a.codigo for a in alertas_da_operacao(conn, expiram={})] == ["uso_por_registar"]


def test_over_http(api: TestClient, conn: psycopg.Connection, base: tuple[Utilizador, Utilizador],
                   monkeypatch: pytest.MonkeyPatch) -> None:
    adm, ana = base
    corpo = {"conteudo_base64": base64.b64encode(csv("P1;C01;ana@x.pt;26LC012COAZBRXL;;;;2;3;", "P2;C9;;;;;;;;")).decode()}
    for caminho in ("pre-visualizar", "importar"):
        assert api.post(f"/api/adocao/{caminho}", headers=h(ana.id), json=corpo).status_code == 403
    pv = api.post("/api/adocao/pre-visualizar", headers=h(adm.id), json=corpo).json()
    assert pv["propostas"][0]["total"] == "6" and pv["erros"][0]["linha"] == 3
    r = api.post("/api/adocao/importar", headers=h(adm.id), json=corpo).json()
    assert r["criadas"] == 1 and r["por_tratar"] == ["P2"]
    assert api.post("/api/adocao/importar", headers=h(adm.id), json={"conteudo_base64": "%%"}).status_code == 422
    assert api.put("/api/adocao/pedidos", headers=h(adm.id), json={"semana": "2026-06-01", "pedidos": 3}).status_code == 204
    d = api.get("/api/adocao", headers=h(adm.id)).json()
    assert d["tratadas"][0]["referencia"] == "P1" and len(d["uso"]) == 8
    assert api.get("/api/adocao", headers=h(ana.id)).status_code == 403
    monkeypatch.setenv("LACATONI_SUPORTE", "Grupo de WhatsApp")
    assert api.get("/api/ajuda", headers=h(ana.id)).json() == {"suporte": "Grupo de WhatsApp"}
