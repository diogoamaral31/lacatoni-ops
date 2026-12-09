"""PE-114/115: do pedido de artigo novo ao SKU validado, passando pela aprovação da versão."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import psycopg
import pytest

from lacatoni_ops.catalogo import (
    AcaoValidacao,
    adicionar_valor,
    criar_pedido_artigo,
    desligar_guardrail,
    validar_skus,
)
from lacatoni_ops.comercial import (
    Conflito,
    Decisao,
    ErrosGeracao,
    EstadoProposta,
    VerificacaoPendente,
    adicionar_linha,
    criar_proposta,
    criar_versao,
    decidir_versao,
    enviar_versao,
    estado_proposta_db,
    gerar_skus_da_versao,
)
from lacatoni_ops.platform.authz import Papel
from tests.helpers import novo_cliente, novo_utilizador

pytestmark = pytest.mark.db
EP = EstadoProposta


class Fluxo:
    def __init__(self, conn: psycopg.Connection, com_prefixo: bool = True, malha: str | None = "MA") -> None:
        self.conn = conn
        if conn.execute("SELECT 1 FROM prefixo WHERE codigo='AB'").fetchone() is None:
            adicionar_valor(conn, "prefixo", "AB", "Clube")
            for c in ("AZ", "BR"):
                adicionar_valor(conn, "cor", c, c)
            adicionar_valor(conn, "malha", "MA", "Piqué")
            adicionar_valor(conn, "tamanho", "TM", "M", ordem=1)
            adicionar_valor(conn, "tamanho", "TL", "L", ordem=2)
        self.ana = novo_utilizador(conn, Papel.COMERCIAL)
        cli = novo_cliente(conn)
        if com_prefixo:
            conn.execute("INSERT INTO cliente_prefixo (cliente_id, prefixo_id)"
                         " SELECT %s, id FROM prefixo WHERE codigo='AB'", (cli,))
        self.pid = criar_proposta(conn, cliente_id=cli, comercial=self.ana).id
        pesq = conn.execute("INSERT INTO pesquisa_artigo (criterios, candidatos, executada_por)"
                            " VALUES ('{}', 0, %s) RETURNING id", (self.ana.id,)).fetchone()
        assert pesq
        self.pedido = criar_pedido_artigo(conn, pesquisa_id=pesq[0], descricao="Polo novo",
                                          criado_por=self.ana.id, malha=malha)
        self.vid = criar_versao(conn, proposta_id=self.pid, autor=self.ana)
        for k, t in (("k1", "TM"), ("k2", "TL")):
            adicionar_linha(conn, versao_id=self.vid, linha_key=k, cor="AZBR", tamanho=t, qtd=5,
                            preco_unit=Decimal("9"), pedido_artigo_id=self.pedido)
        enviar_versao(conn, versao_id=self.vid, autor=self.ana, email_envio_id="<x@y>")

    def aprovar(self, quando: datetime | None = None) -> None:
        decidir_versao(self.conn, versao_id=self.vid, decisao=Decisao.APROVAR, autor=self.ana,
                       evidencia="email", agora=quando)


def test_aa_is_stored_at_approval_in_lisbon_time(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    f.aprovar(datetime(2026, 12, 31, 23, 30, tzinfo=UTC))
    assert conn.execute("SELECT aa FROM proposta_versao WHERE id=%s", (f.vid,)).fetchone() == ("26",)
    h = Fluxo(conn)
    h.aprovar(datetime(2027, 1, 1, 0, 30, tzinfo=UTC))
    assert conn.execute("SELECT aa FROM proposta_versao WHERE id=%s", (h.vid,)).fetchone() == ("27",)


def test_full_flow_to_validated_skus(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    f.aprovar(datetime(2026, 5, 1, tzinfo=UTC))
    assert estado_proposta_db(conn, f.pid) == EP.A_CODIFICAR
    ids = gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    assert set(ids) == {"k1", "k2"}
    assert gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True) == ids  # idempotente
    codigos = {r[0] for r in conn.execute("SELECT codigo FROM sku WHERE id = ANY(%s)", (list(ids.values()),))}
    assert codigos == {"26AB001MAAZBRTM", "26AB001MAAZBRTL"}                 # molde novo 001
    assert estado_proposta_db(conn, f.pid) == EP.AGUARDA_VALIDACAO_SKU
    val = novo_utilizador(conn, Papel.VALIDADOR_SKU)
    validar_skus(conn, sku_ids=list(ids.values()), acao=AcaoValidacao.APROVAR, validador=val,
                 aprovador_da_versao_id=f.ana.id)
    assert estado_proposta_db(conn, f.pid) == EP.A_REGISTAR_SAGE
    assert conn.execute("SELECT count(*) FROM evento WHERE tipo='skus_gerados'").fetchone() == (1,)


def test_rejected_skus_send_the_proposal_back_to_coding(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    f.aprovar()
    ids = gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    val = novo_utilizador(conn, Papel.VALIDADOR_SKU)
    validar_skus(conn, sku_ids=list(ids.values()), acao=AcaoValidacao.REJEITAR, validador=val,
                 aprovador_da_versao_id=None, motivo="malha errada", tipo_erro="malha")
    assert estado_proposta_db(conn, f.pid) == EP.A_CODIFICAR


def test_guardrail_off_skips_human_validation(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    f.aprovar()
    desligar_guardrail(conn, autores=[novo_utilizador(conn, Papel.ADMINISTRACAO),
                                      novo_utilizador(conn, Papel.ADMINISTRACAO)])
    gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    assert estado_proposta_db(conn, f.pid) == EP.A_REGISTAR_SAGE


def test_sage_unverified_generates_nothing(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    f.aprovar()
    with pytest.raises(VerificacaoPendente):
        gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=False)
    assert conn.execute("SELECT count(*) FROM sku").fetchone() == (0,)


def test_only_approved_versions_generate(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    with pytest.raises(Conflito):
        gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)


def test_missing_malha_or_prefix_is_an_error_and_creates_nothing(conn: psycopg.Connection) -> None:
    f = Fluxo(conn, malha=None)
    f.aprovar()
    with pytest.raises(ErrosGeracao):
        gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    g = Fluxo(conn, com_prefixo=False)
    g.aprovar()
    with pytest.raises(ErrosGeracao):
        gerar_skus_da_versao(conn, versao_id=g.vid, verificacao_sage_ok=True)
    assert conn.execute("SELECT count(*) FROM sku").fetchone() == (0,)


def test_collision_with_other_components_aborts_whole_batch(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    f.aprovar()
    conn.execute("INSERT INTO artigo_sage (codigo, categoria) VALUES ('26AB001', 'x')")
    with pytest.raises(ErrosGeracao) as exc:
        gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    assert exc.value.erros[0].tipo == "sem_registo"
    assert conn.execute("SELECT count(*) FROM sku").fetchone() == (0,)
