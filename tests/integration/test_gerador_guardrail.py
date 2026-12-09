from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest

from lacatoni_ops.catalogo import (
    AcaoValidacao,
    ConflitoCatalogo,
    EntradaSku,
    adicionar_valor,
    carregar_catalogos,
    carregar_existentes,
    codigos_dos_niveis,
    criterio_guardrail,
    desligar_guardrail,
    gerar,
    kn4,
    ligar_guardrail,
    materializar,
    proximo_molde,
    validar_skus,
)
from lacatoni_ops.platform.authz import Papel, Recusado
from lacatoni_ops.platform.flags import is_enabled
from tests.helpers import novo_utilizador


def _cat(conn: psycopg.Connection) -> None:
    adicionar_valor(conn, "prefixo", "AB", "Clube AB")
    adicionar_valor(conn, "molde", "012", "Polo")
    adicionar_valor(conn, "malha", "MA", "Piqué")
    for c in ("AZ", "BR"):
        adicionar_valor(conn, "cor", c, c)
    for i, t in enumerate(("TS", "TM")):
        adicionar_valor(conn, "tamanho", t, t, ordem=i)


def _gera(conn: psycopg.Connection, guardrail: bool = True, tam: str = "TS", cor: str = "AZBR") -> dict[str, int]:
    es = [EntradaSku("1", "AB", "012", "MA", cor, tam)]
    ex = carregar_existentes(conn, codigos_dos_niveis(es, "26"))
    r = gerar(es, aa="26", catalogos=carregar_catalogos(conn), existentes=ex)
    assert r.ok, r.erros
    return materializar(conn, r, guardrail_ativa=guardrail)


def test_materialize_creates_hierarchy_and_is_idempotent(conn: psycopg.Connection) -> None:
    _cat(conn)
    a = _gera(conn)
    assert _gera(conn) == a                                       # repetir não duplica
    assert conn.execute("SELECT count(*) FROM artigo_pai").fetchone() == (1,)
    b = _gera(conn, tam="TM")                                      # partilha pai/malha/cor
    assert b != a and conn.execute("SELECT count(*) FROM artigo_cor").fetchone() == (1,)
    row = conn.execute("SELECT validacao, validacao_automatica FROM sku WHERE id=%s",
                       (a["1"],)).fetchone()
    assert row == ("pendente", False)


def test_existing_registry_gives_reuse_not_collision(conn: psycopg.Connection) -> None:
    _cat(conn)
    _gera(conn)
    ex = carregar_existentes(conn, ["26AB012", "26AB012MA", "26AB012MAAZBR", "26AB012MAAZBRTS"])
    assert {k: v.componentes for k, v in ex.items()}["26AB012MAAZBRTS"] == (
        "26", "AB", "012", "MA", "AZBR", "TS")
    conn.execute("INSERT INTO artigo_sage (codigo, categoria) VALUES ('26AB013', 'x')")
    assert carregar_existentes(conn, ["26AB013"])["26AB013"].componentes is None


def test_guardrail_off_auto_approves(conn: psycopg.Connection) -> None:
    _cat(conn)
    sid = _gera(conn, guardrail=False)["1"]
    assert conn.execute("SELECT validacao, validacao_automatica FROM sku WHERE id=%s",
                        (sid,)).fetchone() == ("aprovado", True)


def test_molde_numbers_are_sequential(conn: psycopg.Connection) -> None:
    assert proximo_molde(conn, "Polo") == "001" and proximo_molde(conn, "") == "002"
    adicionar_valor(conn, "molde", "010", "x")
    assert proximo_molde(conn, "y") == "011"


def test_validation_flow_and_segregation(conn: psycopg.Connection) -> None:
    _cat(conn)
    ids = list(_gera(conn).values()) + list(_gera(conn, tam="TM").values())
    val = novo_utilizador(conn, Papel.VALIDADOR_SKU)
    aprovador = novo_utilizador(conn, Papel.VALIDADOR_SKU)
    with pytest.raises(Recusado):                                 # quem aprovou a versão não valida
        validar_skus(conn, sku_ids=ids, acao=AcaoValidacao.APROVAR, validador=aprovador,
                     aprovador_da_versao_id=aprovador.id)
    with pytest.raises(ValueError):
        validar_skus(conn, sku_ids=ids, acao=AcaoValidacao.REJEITAR, validador=val,
                     aprovador_da_versao_id=None)
    with pytest.raises(ValueError):
        validar_skus(conn, sku_ids=[], acao=AcaoValidacao.APROVAR, validador=val,
                     aprovador_da_versao_id=None)
    assert validar_skus(conn, sku_ids=ids[:1], acao=AcaoValidacao.APROVAR, validador=val,
                        aprovador_da_versao_id=None) == 1
    assert validar_skus(conn, sku_ids=ids[1:], acao=AcaoValidacao.CORRIGIR, validador=val,
                        aprovador_da_versao_id=None, motivo="cor errada", tipo_erro="cor") == 1
    with pytest.raises(ConflitoCatalogo):                         # já não está pendente
        validar_skus(conn, sku_ids=ids, acao=AcaoValidacao.APROVAR, validador=val,
                     aprovador_da_versao_id=None)
    k = kn4(conn, datetime.now(UTC) - timedelta(days=1), datetime.now(UTC) + timedelta(days=1))
    assert (k.gerados, k.corrigidos, k.taxa) == (2, 1, 0.5)
    assert kn4(conn, datetime(2000, 1, 1, tzinfo=UTC), datetime(2000, 1, 2, tzinfo=UTC)).taxa is None


def test_guardrail_criterion_needs_volume_and_time_and_resets_on_correction(
        conn: psycopg.Connection) -> None:
    _cat(conn)
    val = novo_utilizador(conn, Papel.VALIDADOR_SKU)
    hoje = date.today()
    assert not criterio_guardrail(conn, hoje, min_unidades=1).cumpre
    sid = _gera(conn)["1"]
    validar_skus(conn, sku_ids=[sid], acao=AcaoValidacao.APROVAR, validador=val,
                 aprovador_da_versao_id=None)
    c = criterio_guardrail(conn, hoje, min_unidades=1, dias=28)
    assert c.unidades == 1 and not c.cumpre                       # falta tempo
    assert criterio_guardrail(conn, hoje + timedelta(days=29), min_unidades=1).cumpre
    assert not criterio_guardrail(conn, hoje + timedelta(days=29), min_unidades=2).cumpre
    sid2 = _gera(conn, tam="TM")["1"]
    validar_skus(conn, sku_ids=[sid2], acao=AcaoValidacao.CORRIGIR, validador=val,
                 aprovador_da_versao_id=None, motivo="m", tipo_erro="t")
    assert criterio_guardrail(conn, hoje + timedelta(days=29), min_unidades=1).unidades == 0


def test_turning_guardrail_off_needs_two_people_and_is_audited(conn: psycopg.Connection) -> None:
    a = novo_utilizador(conn, Papel.ADMINISTRACAO)
    b = novo_utilizador(conn, Papel.ADMINISTRACAO)
    with pytest.raises(Recusado):
        desligar_guardrail(conn, autores=[a, a])
    assert is_enabled(conn, "sku.aprovacao_humana")
    desligar_guardrail(conn, autores=[a, b])
    assert not is_enabled(conn, "sku.aprovacao_humana")
    assert conn.execute("SELECT count(*) FROM auditoria WHERE acao='flag.desligada'").fetchone() == (1,)
    ligar_guardrail(conn, autor=a)
    assert is_enabled(conn, "sku.aprovacao_humana")
    with pytest.raises(Recusado):
        ligar_guardrail(conn, autor=novo_utilizador(conn, Papel.COMERCIAL))
