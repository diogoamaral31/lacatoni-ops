"""PE-106 / PE-109 / PE-116 (base de dados)."""
from __future__ import annotations

import time
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from lacatoni_ops.catalogo import (
    ArtigoSage,
    MotivoEmFalta,
    adicionar_valor,
    criar_pedido_artigo,
    importar_artigos,
    pesquisar_artigos,
    pesquisar_e_registar,
)
from lacatoni_ops.comercial import (
    Conflito,
    ImportacaoInvalida,
    Personalizacao,
    PrecoRequerAprovacao,
    adicionar_linha,
    aplicar_preco_de_tabela,
    criar_proposta,
    criar_versao,
    definir_preco_linha,
    enviar_versao,
    importar_precos,
    preco_para,
)
from lacatoni_ops.platform.authz import Papel, Recusado
from tests.helpers import novo_cliente, novo_sku, novo_utilizador

pytestmark = pytest.mark.db
CAB = "tipo;chave;escalao_qtd;valor;inicio;fim\n"
HOJE = date(2026, 6, 1)


@pytest.fixture
def admin(conn: psycopg.Connection):  # type: ignore[no-untyped-def]
    return novo_utilizador(conn, Papel.ADMINISTRACAO)


# ------------------------------------------------------------------ PE-106
def test_import_and_tiered_suggestion(conn: psycopg.Connection, admin) -> None:  # type: ignore[no-untyped-def]
    importar_precos(conn, CAB + "pai;26LC012;1;12,50;2026-01-01;2026-12-31\n"
                    "pai;26LC012;50;10,00;2026-01-01;2026-12-31\nfamilia;012;1;11,00;2026-01-01;\n",
                    nome="2026", autor=admin)
    assert preco_para(conn, artigo_pai="26LC012", familia="012", qtd=10, em=HOJE).valor == Decimal("12.5")  # type: ignore[union-attr]
    assert preco_para(conn, artigo_pai="26LC012", familia="012", qtd=50, em=HOJE).valor == Decimal("10")  # type: ignore[union-attr]
    assert preco_para(conn, artigo_pai="26LC999", familia="012", qtd=1, em=HOJE).valor == Decimal("11")  # type: ignore[union-attr]  # cai na família
    assert preco_para(conn, artigo_pai="26LC012", familia=None, qtd=1, em=date(2027, 1, 1)) is None  # fora da vigência
    assert preco_para(conn, artigo_pai=None, familia=None, qtd=1, em=HOJE) is None


def test_import_is_all_or_nothing_and_overlap_with_existing_is_refused(conn: psycopg.Connection, admin) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ImportacaoInvalida) as e:
        importar_precos(conn, CAB + "pai;A;1;1;2026-01-01;\npai;B;1;xx;2026-01-01;\n", nome="x", autor=admin)
    assert e.value.erros[0][0] == 3
    assert conn.execute("SELECT count(*) FROM tabela_preco").fetchone() == (0,)
    importar_precos(conn, CAB + "pai;A;1;1;2026-01-01;2026-06-30\n", nome="a", autor=admin)
    with pytest.raises(ImportacaoInvalida, match="sobreposta"):
        importar_precos(conn, CAB + "pai;Z;1;1;2026-01-01;\npai;A;1;2;2026-06-30;\n", nome="b", autor=admin)
    assert conn.execute("SELECT count(*) FROM tabela_preco").fetchone() == (1,)   # nem a linha Z entrou
    assert conn.execute("SELECT count(*) FROM preco").fetchone() == (1,)
    importar_precos(conn, CAB + "pai;A;1;2;2026-07-01;\n", nome="c", autor=admin)   # vigência seguinte: ok


def test_only_pricing_role_can_import(conn: psycopg.Connection) -> None:
    with pytest.raises(Recusado):
        importar_precos(conn, CAB + "pai;A;1;1;2026-01-01;\n", nome="x", autor=novo_utilizador(conn, Papel.COMERCIAL))


def test_database_rejects_overlapping_validity_directly(conn: psycopg.Connection, admin) -> None:  # type: ignore[no-untyped-def]
    importar_precos(conn, CAB + "pai;A;1;1;2026-01-01;2026-12-31\n", nome="a", autor=admin)
    tid = conn.execute("SELECT id FROM tabela_preco").fetchone()[0]  # type: ignore[index]
    with pytest.raises(psycopg.errors.ExclusionViolation):
        conn.execute("INSERT INTO preco (tabela_id, artigo_pai, escalao_qtd, valor, vigencia) VALUES"
                     " (%s, 'A', 1, 5, daterange('2026-06-01', '2027-01-01'))", (tid,))
    with pytest.raises(psycopg.errors.CheckViolation):  # pai E família
        conn.execute("INSERT INTO preco (tabela_id, artigo_pai, familia, escalao_qtd, valor, vigencia)"
                     " VALUES (%s, 'B', 'F', 1, 5, daterange('2030-01-01', NULL))", (tid,))


class Cenario:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn
        self.ana = novo_utilizador(conn, Papel.COMERCIAL)
        self.admin = novo_utilizador(conn, Papel.ADMINISTRACAO)
        self.admin2 = novo_utilizador(conn, Papel.ADMINISTRACAO)
        self.pid = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=self.ana).id
        self.vid = criar_versao(conn, proposta_id=self.pid, autor=self.ana)
        sku = conn.execute("INSERT INTO sku (codigo) VALUES ('26LC012COAZBRXL') RETURNING id").fetchone()
        assert sku
        self.linha = adicionar_linha(conn, versao_id=self.vid, linha_key="k", cor="AZ", tamanho="XL", qtd=10,
                                     preco_unit=Decimal("1"), sku_id=int(sku[0]))
        importar_precos(conn, CAB + "pai;26LC012;1;10,00;2026-01-01;2026-12-31\n", nome="t", autor=self.admin)


def _linha(conn: psycopg.Connection, lid: int) -> tuple:  # type: ignore[type-arg]
    return conn.execute("SELECT preco_unit, preco_tabela_valor, preco_editado_por, preco_aprovado_por"
                        " FROM proposta_linha WHERE id = %s", (lid,)).fetchone()  # type: ignore[return-value]


def test_apply_table_price_then_manual_edit_within_cap(conn: psycopg.Connection) -> None:
    c = Cenario(conn)
    s = aplicar_preco_de_tabela(conn, linha_id=c.linha, autor=c.ana, em=HOJE)
    assert s is not None and s.valor == Decimal("10")
    assert _linha(conn, c.linha) == (Decimal("10"), Decimal("10"), None, None)
    definir_preco_linha(conn, linha_id=c.linha, preco=Decimal("10.80"), autor=c.ana)   # +8 %
    assert _linha(conn, c.linha) == (Decimal("10.80"), Decimal("10"), c.ana.id, None)   # guarda o original e o autor


def test_price_above_cap_needs_another_persons_approval(conn: psycopg.Connection) -> None:
    c = Cenario(conn)
    aplicar_preco_de_tabela(conn, linha_id=c.linha, autor=c.ana, em=HOJE)
    with pytest.raises(PrecoRequerAprovacao):
        definir_preco_linha(conn, linha_id=c.linha, preco=Decimal("12"), autor=c.ana)
    with pytest.raises(PrecoRequerAprovacao):   # o próprio não se aprova; comercial não aprova
        definir_preco_linha(conn, linha_id=c.linha, preco=Decimal("12"), autor=c.ana, aprovador=c.ana)
    definir_preco_linha(conn, linha_id=c.linha, preco=Decimal("12"), autor=c.ana, aprovador=c.admin)
    assert _linha(conn, c.linha) == (Decimal("12"), Decimal("10"), c.ana.id, c.admin.id)
    with pytest.raises(ValueError):
        definir_preco_linha(conn, linha_id=c.linha, preco=Decimal("-1"), autor=c.ana)


def test_manual_price_without_table_price_needs_approval_and_other_commercial_is_refused(conn: psycopg.Connection) -> None:
    c = Cenario(conn)   # linha sem preço de tabela aplicado
    with pytest.raises(PrecoRequerAprovacao):
        definir_preco_linha(conn, linha_id=c.linha, preco=Decimal("5"), autor=c.ana)
    rui = novo_utilizador(conn, Papel.COMERCIAL)
    with pytest.raises(Recusado):
        definir_preco_linha(conn, linha_id=c.linha, preco=Decimal("5"), autor=rui, aprovador=c.admin)
    with pytest.raises(Recusado):
        aplicar_preco_de_tabela(conn, linha_id=c.linha, autor=rui, em=HOJE)
    with pytest.raises(LookupError):
        aplicar_preco_de_tabela(conn, linha_id=999999, autor=c.ana, em=HOJE)


def test_changing_the_table_does_not_change_sent_versions(conn: psycopg.Connection) -> None:
    c = Cenario(conn)
    aplicar_preco_de_tabela(conn, linha_id=c.linha, autor=c.ana, em=HOJE)
    enviar_versao(conn, versao_id=c.vid, autor=c.ana, email_envio_id="<v1@x>")
    importar_precos(conn, CAB + "pai;26LC012;1;99,00;2027-01-01;\n", nome="2027", autor=c.admin)
    assert _linha(conn, c.linha)[0] == Decimal("10")
    with pytest.raises(psycopg.errors.RaiseException, match="imutáve"):   # e já não se edita
        definir_preco_linha(conn, linha_id=c.linha, preco=Decimal("10.50"), autor=c.ana)
    assert _linha(conn, c.linha)[0] == Decimal("10")


def test_new_version_copies_price_provenance(conn: psycopg.Connection) -> None:
    from lacatoni_ops.comercial import Decisao, decidir_versao

    c = Cenario(conn)
    aplicar_preco_de_tabela(conn, linha_id=c.linha, autor=c.ana, em=HOJE)
    definir_preco_linha(conn, linha_id=c.linha, preco=Decimal("10.50"), autor=c.ana)
    enviar_versao(conn, versao_id=c.vid, autor=c.ana, email_envio_id="<v1@x>")
    decidir_versao(conn, versao_id=c.vid, decisao=Decisao.APROVAR, autor=c.ana, evidencia="ok")
    v2 = criar_versao(conn, proposta_id=c.pid, autor=c.ana)
    row = conn.execute("SELECT preco_unit, preco_tabela_valor, preco_editado_por FROM proposta_linha"
                       " WHERE versao_id = %s", (v2,)).fetchone()
    assert row == (Decimal("10.5"), Decimal("10"), c.ana.id)


# ------------------------------------------------------------------ PE-116 (integração com o envio)
def test_divergent_personalizations_can_be_saved_but_not_sent(conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    pid = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=ana).id
    vid = criar_versao(conn, proposta_id=pid, autor=ana)
    lid = adicionar_linha(conn, versao_id=vid, linha_key="k", cor="AZ", tamanho="M", qtd=3, preco_unit=Decimal("1"),
                          sku_id=novo_sku(conn),
                          personalizacoes=(Personalizacao("NOME", "A"), Personalizacao("NUMC", "1")))
    with pytest.raises(Conflito, match="C09"):
        enviar_versao(conn, versao_id=vid, autor=ana, email_envio_id="<x>")
    # corrige: mais duas peças com nome e número
    for i, (nome, num) in enumerate([("B", "2"), ("C", "3")], start=2):
        conn.execute("INSERT INTO personalizacao (linha_id, ordem, codigo, valor) VALUES (%s,%s,'NOME',%s)",
                     (lid, 2 * i - 1, nome))
        conn.execute("INSERT INTO personalizacao (linha_id, ordem, codigo, valor) VALUES (%s,%s,'NUMC',%s)",
                     (lid, 2 * i, num))
    enviar_versao(conn, versao_id=vid, autor=ana, email_envio_id="<x>")


# ------------------------------------------------------------------ PE-109
def _artigos(conn: psycopg.Connection) -> None:
    importar_artigos(conn, [ArtigoSage("26LC012COAZBRXL", "PACAB"), ArtigoSage("26LC012COAZBRM0", "PACAB"),
                            ArtigoSage("26MT126EOVMBR00", "PACAB"), ArtigoSage("MERC0000000001", "MERC"),
                            ArtigoSage("25LC012COBRAZXL", "PACAB")])


def test_search_by_segments_and_text(conn: psycopg.Connection) -> None:
    _artigos(conn)
    novo_sku(conn)   # SKU só da app (ainda não visto no Sage)
    assert pesquisar_artigos(conn, molde="012")[0] == 4   # 3 do Sage + 1 SKU só da app
    assert pesquisar_artigos(conn, molde="012", malha="CO", cor="AZ")[0] == 4
    assert pesquisar_artigos(conn, cor="BR")[0] == 4                 # BR em qualquer das duas metades
    assert pesquisar_artigos(conn, prefixos=["MT"])[1][0].codigo == "26MT126EOVMBR00"
    assert pesquisar_artigos(conn, prefixos=[])[0] == 0
    assert [c.codigo for c in pesquisar_artigos(conn, texto="m0")[1]] == ["26LC012COAZBRM0"]
    assert pesquisar_artigos(conn, texto="%")[0] == 0                 # curingas escapados
    total, primeiros = pesquisar_artigos(conn, limite=2)
    assert total >= 5 and len(primeiros) == 2
    assert {c.origem for c in pesquisar_artigos(conn, limite=200)[1]} == {"sage", "app"}
    assert pesquisar_artigos(conn, molde="999") == (0, [])
    importar_artigos(conn, [ArtigoSage("26LC012COAZBRXL", "PACAB")])    # os restantes ficam inativos
    assert pesquisar_artigos(conn, molde="012")[0] == 2   # o do Sage + o SKU da app


def test_search_p95_under_500ms_with_30k_articles(conn: psycopg.Connection) -> None:
    conn.execute("INSERT INTO artigo_sage (codigo, categoria) SELECT lpad(g::text, 15, '0'), 'PACAB'"
                 " FROM generate_series(1, 30000) g")
    tempos = []
    for crit in [{"molde": "012"}, {"malha": "00"}, {"cor": "00"}, {"texto": "0000"}, {"prefixos": ["00"]}] * 4:
        t = time.perf_counter()
        pesquisar_artigos(conn, **crit)  # type: ignore[arg-type]
        tempos.append(time.perf_counter() - t)
    assert sorted(tempos)[int(len(tempos) * 0.95) - 1] < 0.5


def test_new_article_request_needs_a_registered_search_and_a_reason_when_there_are_candidates(
        conn: psycopg.Connection) -> None:
    _artigos(conn)
    u = novo_utilizador(conn, Papel.COMERCIAL)
    adicionar_valor(conn, "molde", "012", "Camisola")
    adicionar_valor(conn, "malha", "CO", "Corte")
    adicionar_valor(conn, "cor", "AZ", "Azul")
    with pytest.raises(LookupError, match="pesquise"):
        criar_pedido_artigo(conn, pesquisa_id=999, descricao="x", criado_por=u.id)
    com_candidatos = pesquisar_e_registar(conn, utilizador_id=u.id, molde="012")
    assert com_candidatos.candidatos == 3 and len(com_candidatos.resultados) == 3
    with pytest.raises(MotivoEmFalta):
        criar_pedido_artigo(conn, pesquisa_id=com_candidatos.id, descricao="Camisola nova", criado_por=u.id)
    with pytest.raises(MotivoEmFalta):
        criar_pedido_artigo(conn, pesquisa_id=com_candidatos.id, descricao="x", criado_por=u.id,
                            motivo_nao_reutilizar="  ")
    pid = criar_pedido_artigo(conn, pesquisa_id=com_candidatos.id, descricao="Camisola nova", criado_por=u.id,
                              molde="012", malha="CO", cores=["AZ"], motivo_nao_reutilizar="cliente quer nova cor")
    assert conn.execute("SELECT estado, cores FROM pedido_artigo WHERE id = %s", (pid,)).fetchone() == ("rascunho", ["AZ"])
    assert conn.execute("SELECT count(*) FROM linha_sku").fetchone() == (0,)     # rascunho sem SKU
    sem_resultados = pesquisar_e_registar(conn, utilizador_id=u.id, molde="777")
    assert sem_resultados.candidatos == 0
    criar_pedido_artigo(conn, pesquisa_id=sem_resultados.id, descricao="Totalmente novo", criado_por=u.id)
    assert conn.execute("SELECT criterios FROM pesquisa_artigo WHERE id = %s", (com_candidatos.id,)).fetchone() \
        == ({"molde": "012"},)


def test_new_article_request_validates_catalog_values_and_description(conn: psycopg.Connection) -> None:
    u = novo_utilizador(conn, Papel.COMERCIAL)
    p = pesquisar_e_registar(conn, utilizador_id=u.id, molde="777")
    for kw in [{"molde": "999"}, {"malha": "ZZ"}, {"cores": ["ZZ"]}, {"descricao": " "}]:
        args = {"pesquisa_id": p.id, "descricao": "x", "criado_por": u.id} | kw
        with pytest.raises(ValueError):
            criar_pedido_artigo(conn, **args)  # type: ignore[arg-type]
