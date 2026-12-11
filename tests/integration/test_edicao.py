"""PE-107: edição de linhas do rascunho, grelha cor × tamanho e edição simultânea (revisão otimista)."""
from __future__ import annotations

from decimal import Decimal

import psycopg
import pytest

from lacatoni_ops.comercial import (
    Conflito,
    ConflitoEdicao,
    Personalizacao,
    adicionar_grelha,
    adicionar_linha,
    criar_proposta,
    criar_versao,
    editar_linha,
    enviar_versao,
    remover_linha,
    revisao_da_versao,
)
from lacatoni_ops.platform.authz import Papel, Recusado
from tests.helpers import novo_cliente, novo_sku, novo_utilizador

pytestmark = pytest.mark.db


class Ctx:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn
        self.ana = novo_utilizador(conn, Papel.COMERCIAL)
        self.ref = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=self.ana)
        self.vid = criar_versao(conn, proposta_id=self.ref.id, autor=self.ana)
        self.sku = novo_sku(conn)

    def linha(self, key: str = "k1", qtd: int = 10) -> int:
        return adicionar_linha(self.conn, versao_id=self.vid, linha_key=key, cor="AZBR", tamanho="M",
                               qtd=qtd, preco_unit=Decimal("9.50"), sku_id=self.sku)

    def linhas(self) -> list[tuple[str, str, int]]:
        return [(r[0], r[1], r[2]) for r in self.conn.execute(
            "SELECT cor, tamanho, qtd FROM proposta_linha WHERE versao_id = %s ORDER BY ordem, id", (self.vid,))]


def test_revision_changes_with_content_and_is_stable_otherwise(conn: psycopg.Connection) -> None:
    c = Ctx(conn)
    vazia = revisao_da_versao(conn, c.vid)
    assert revisao_da_versao(conn, c.vid) == vazia
    lid = c.linha()
    r1 = revisao_da_versao(conn, c.vid)
    assert r1 != vazia
    editar_linha(conn, linha_id=lid, autor=c.ana, revisao=r1, qtd=11)
    assert revisao_da_versao(conn, c.vid) != r1


def test_edit_line_changes_only_the_given_fields(conn: psycopg.Connection) -> None:
    c = Ctx(conn)
    lid = c.linha()
    nova = editar_linha(conn, linha_id=lid, autor=c.ana, revisao=revisao_da_versao(conn, c.vid),
                        qtd=25, tamanho="L")
    assert c.linhas() == [("AZBR", "L", 25)]
    assert nova == revisao_da_versao(conn, c.vid)


def test_edit_replaces_personalizations(conn: psycopg.Connection) -> None:
    c = Ctx(conn)
    lid = c.linha()
    editar_linha(conn, linha_id=lid, autor=c.ana, revisao=revisao_da_versao(conn, c.vid),
                 personalizacoes=(Personalizacao("NOME", "Rui"), Personalizacao("NUMC", "7")))
    editar_linha(conn, linha_id=lid, autor=c.ana, revisao=revisao_da_versao(conn, c.vid),
                 personalizacoes=(Personalizacao("NOME", "Rui"),))
    assert conn.execute("SELECT codigo, valor FROM personalizacao WHERE linha_id = %s ORDER BY ordem",
                        (lid,)).fetchall() == [("NOME", "Rui")]


def test_stale_revision_is_refused_and_nothing_is_lost(conn: psycopg.Connection) -> None:
    c = Ctx(conn)
    lid = c.linha()
    rev = revisao_da_versao(conn, c.vid)
    editar_linha(conn, linha_id=lid, autor=c.ana, revisao=rev, qtd=20)      # a outra pessoa grava primeiro
    with pytest.raises(ConflitoEdicao):
        editar_linha(conn, linha_id=lid, autor=c.ana, revisao=rev, qtd=30)  # revisão antiga
    with pytest.raises(ConflitoEdicao):
        remover_linha(conn, linha_id=lid, autor=c.ana, revisao=rev)
    with pytest.raises(ConflitoEdicao):
        adicionar_grelha(conn, versao_id=c.vid, autor=c.ana, revisao=rev, sku_id=c.sku, cor="AZBR",
                         preco_unit=Decimal(5), quantidades={"M": 1})
    assert c.linhas() == [("AZBR", "M", 20)]


def test_remove_line(conn: psycopg.Connection) -> None:
    c = Ctx(conn)
    a, _ = c.linha("k1"), c.linha("k2", qtd=5)
    remover_linha(conn, linha_id=a, autor=c.ana, revisao=revisao_da_versao(conn, c.vid))
    assert c.linhas() == [("AZBR", "M", 5)]


def test_grid_creates_one_line_per_size_with_quantity(conn: psycopg.Connection) -> None:
    c = Ctx(conn)
    ids, rev = adicionar_grelha(conn, versao_id=c.vid, autor=c.ana, revisao=revisao_da_versao(conn, c.vid),
                                sku_id=c.sku, cor="AZBR", preco_unit=Decimal("12.5"),
                                quantidades={"S": 5, "M": 0, "L": 10, "XL": 2})
    assert len(ids) == 3 and rev == revisao_da_versao(conn, c.vid)
    assert c.linhas() == [("AZBR", "S", 5), ("AZBR", "L", 10), ("AZBR", "XL", 2)]


def test_grid_is_all_or_nothing(conn: psycopg.Connection) -> None:
    c = Ctx(conn)
    c.linha("k0")
    with pytest.raises(ValueError):
        adicionar_grelha(conn, versao_id=c.vid, autor=c.ana, revisao=revisao_da_versao(conn, c.vid),
                         sku_id=c.sku, cor="AZBR", preco_unit=Decimal(1), quantidades={"S": 3, "M": -1})
    with pytest.raises(ValueError):
        adicionar_grelha(conn, versao_id=c.vid, autor=c.ana, revisao=revisao_da_versao(conn, c.vid),
                         sku_id=c.sku, cor="AZBR", preco_unit=Decimal(1), quantidades={"S": 0})
    assert c.linhas() == [("AZBR", "M", 10)]


def test_only_the_owner_edits_and_only_drafts(conn: psycopg.Connection) -> None:
    c = Ctx(conn)
    lid = c.linha()
    rui = novo_utilizador(conn, Papel.COMERCIAL)
    rev = revisao_da_versao(conn, c.vid)
    with pytest.raises(Recusado):
        editar_linha(conn, linha_id=lid, autor=rui, revisao=rev, qtd=1)
    with pytest.raises(Recusado):
        remover_linha(conn, linha_id=lid, autor=rui, revisao=rev)
    enviar_versao(conn, versao_id=c.vid, autor=c.ana, email_envio_id="<m1@x>")
    with pytest.raises(Conflito, match="rascunhos"):     # só se editam rascunhos (e o trigger é a rede de segurança)
        editar_linha(conn, linha_id=lid, autor=c.ana, revisao=revisao_da_versao(conn, c.vid), qtd=1)
