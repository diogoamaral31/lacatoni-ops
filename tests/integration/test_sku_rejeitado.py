"""PE-115: um SKU rejeitado fica anulado; corrige-se o pedido de artigo e gera-se um novo."""
from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.catalogo import AcaoValidacao, adicionar_valor, validar_skus
from lacatoni_ops.comercial import (
    Conflito,
    ErrosGeracao,
    EstadoProposta,
    cancelar_proposta,
    corrigir_artigo,
    criar_versao,
    estado_proposta_db,
    gerar_skus_da_versao,
)
from lacatoni_ops.comunicacao import projetar_notificacoes
from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from tests.helpers import novo_utilizador
from tests.integration.test_geracao_skus import Fluxo
from tests.integration.test_web_api import api, h

pytestmark = pytest.mark.db
EP = EstadoProposta
__all__ = ["api"]


def _validar(f: Fluxo, ids: list[int], acao: AcaoValidacao, val: Utilizador | None = None) -> None:
    validar_skus(f.conn, sku_ids=ids, acao=acao, validador=val or novo_utilizador(f.conn, Papel.VALIDADOR_SKU),
                 aprovador_da_versao_id=None, motivo="prefixo errado", tipo_erro="prefixo")


def _rejeitado(conn: psycopg.Connection) -> tuple[Fluxo, dict[str, int]]:
    """Versão aprovada cujos dois SKUs (prefixo AB) foram rejeitados."""
    f = Fluxo(conn)
    adicionar_valor(conn, "prefixo", "CD", "Outro clube")
    f.aprovar()
    ids = gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    _validar(f, list(ids.values()), AcaoValidacao.REJEITAR)
    return f, ids


def _codigos(conn: psycopg.Connection, vid: int) -> list[tuple[str, str]]:
    return [(r[0], r[1]) for r in conn.execute(
        "SELECT s.codigo, s.validacao FROM linha_sku ls JOIN sku s ON s.id = ls.sku_id"
        " JOIN proposta_linha l ON l.id = ls.linha_id WHERE l.versao_id = %s ORDER BY s.codigo", (vid,))]


def _corrigir(f: Fluxo, **campos: str) -> int:
    return corrigir_artigo(f.conn, versao_id=f.vid, pedido_artigo_id=f.pedido, autor=f.ana, **campos)


def test_generating_again_does_not_hand_back_the_rejected_code(conn: psycopg.Connection) -> None:
    f, _ = _rejeitado(conn)
    with pytest.raises(ErrosGeracao, match="rejeitado"):
        gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)


def test_a_correction_must_change_something(conn: psycopg.Connection) -> None:
    f, _ = _rejeitado(conn)
    with pytest.raises(Conflito, match="igual ao rejeitado"):
        _corrigir(f)
    with pytest.raises(Conflito, match="igual ao rejeitado"):
        _corrigir(f, malha="MA")                                       # o valor que já tinha
    assert len(_codigos(conn, f.vid)) == 2


def test_correcting_the_request_voids_the_old_skus_and_makes_new_ones(conn: psycopg.Connection) -> None:
    f, velhos = _rejeitado(conn)
    antes = [c for c, _ in _codigos(conn, f.vid)]
    projetar_notificacoes(conn)
    assert _corrigir(f, prefixo="CD") == 2
    assert _codigos(conn, f.vid) == [] and estado_proposta_db(conn, f.pid) == EP.A_CODIFICAR
    novos = gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    depois = _codigos(conn, f.vid)
    assert [c[2:4] for c, _ in depois] == ["CD", "CD"] and {v for _, v in depois} == {"pendente"}
    assert set(novos.values()).isdisjoint(velhos.values())
    assert estado_proposta_db(conn, f.pid) == EP.AGUARDA_VALIDACAO_SKU
    anulados = conn.execute("SELECT codigo FROM sku WHERE validacao = 'rejeitado' ORDER BY codigo").fetchall()
    assert [r[0] for r in anulados] == antes                           # ficam, anulados, e não voltam
    assert projetar_notificacoes(conn) == 1                             # quem valida volta a ser avisado
    assert conn.execute("SELECT count(*) FROM evento WHERE tipo = 'artigo_corrigido' AND autor = %s",
                        (f.ana.id,)).fetchone() == (1,)


def test_sizes_already_approved_are_redone_with_the_article(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    adicionar_valor(conn, "prefixo", "CD", "Outro clube")
    f.aprovar()
    ids = gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    _validar(f, [ids["k1"]], AcaoValidacao.APROVAR)
    _validar(f, [ids["k2"]], AcaoValidacao.REJEITAR)
    assert _corrigir(f, prefixo="CD") == 2
    gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    assert [c[2:4] for c, _ in _codigos(conn, f.vid)] == ["CD", "CD"]


def test_a_rejected_code_is_refused_to_other_proposals_too(conn: psycopg.Connection) -> None:
    _rejeitado(conn)
    outra = Fluxo(conn)                                                 # mesmos prefixo, malha, cor e tamanhos
    outra.aprovar()
    conn.execute("UPDATE pedido_artigo SET molde_id = (SELECT min(molde_id) FROM pedido_artigo)"
                 " WHERE id = %s", (outra.pedido,))
    with pytest.raises(ErrosGeracao, match="rejeitado"):
        gerar_skus_da_versao(conn, versao_id=outra.vid, verificacao_sage_ok=True)
    assert _codigos(conn, outra.vid) == []


def test_a_missing_prefix_can_be_filled_in_before_the_first_generation(conn: psycopg.Connection) -> None:
    f = Fluxo(conn, com_prefixo=False)
    f.aprovar()
    with pytest.raises(ErrosGeracao, match="prefixo"):
        gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    assert _corrigir(f, prefixo="AB") == 0
    assert len(gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)) == 2


def test_only_rejected_or_missing_skus_can_be_redone(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    adicionar_valor(conn, "prefixo", "CD", "Outro clube")
    f.aprovar()
    gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    with pytest.raises(Conflito, match="não foram rejeitados"):
        _corrigir(f, prefixo="CD")


def test_correction_is_for_the_owner_on_the_current_approved_version(conn: psycopg.Connection) -> None:
    f, _ = _rejeitado(conn)
    with pytest.raises(Recusado):
        corrigir_artigo(conn, versao_id=f.vid, pedido_artigo_id=f.pedido, prefixo="CD",
                        autor=novo_utilizador(conn, Papel.COMERCIAL))
    with pytest.raises(ValueError, match="inexistente"):
        _corrigir(f, prefixo="ZZ")
    criar_versao(conn, proposta_id=f.pid, autor=f.ana)
    with pytest.raises(Conflito, match="alteração em curso"):
        _corrigir(f, prefixo="CD")


def test_correction_is_refused_outside_a_live_approved_version(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    with pytest.raises(Conflito, match="só se corrigem artigos da versão aprovada"):
        _corrigir(f, prefixo="AB")
    f.aprovar()
    with pytest.raises(LookupError, match="não está na versão"):
        corrigir_artigo(conn, versao_id=f.vid, pedido_artigo_id=f.pedido + 999, autor=f.ana)
    cancelar_proposta(conn, proposta_id=f.pid, motivo="desistiu", autor=f.ana)
    with pytest.raises(Conflito, match="cancelada"):
        _corrigir(f, prefixo="AB")


def test_the_database_only_unlinks_skus_from_a_version_with_rejections(conn: psycopg.Connection) -> None:
    f = Fluxo(conn)
    f.aprovar()
    ids = gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    for sql in ("DELETE FROM linha_sku", "UPDATE linha_sku SET sku_id = sku_id"):
        with pytest.raises(psycopg.errors.RaiseException, match="só de acréscimo"):
            conn.execute(sql)  # type: ignore[arg-type]
    _validar(f, [ids["k1"]], AcaoValidacao.REJEITAR)
    with pytest.raises(psycopg.errors.RaiseException, match="só de acréscimo"):
        conn.execute("UPDATE linha_sku SET sku_id = sku_id")


def test_correcting_over_http(api: TestClient, conn: psycopg.Connection, tmp_path: Path) -> None:
    f, _ = _rejeitado(conn)
    linhas = api.get(f"/api/propostas/{f.pid}", headers=h(f.ana.id)).json()["linhas"]
    assert {x["sku_validacao"] for x in linhas} == {"rejeitado"}
    assert linhas[0]["sku_motivo"] == "prefixo errado" and linhas[0]["pedido"]["malha"] == "MA"
    url = f"/api/versoes/{f.vid}/artigos/{f.pedido}/corrigir"
    assert api.post(url, headers=h(f.ana.id), json={}).status_code == 409
    r = api.post(url, headers=h(f.ana.id), json={"prefixo": "CD"})
    assert r.status_code == 200 and r.json() == {"estado": "a_codificar", "desligados": 2}
    assert api.post(f"/api/versoes/{f.vid}/gerar-skus", headers=h(f.ana.id)).status_code == 200
    linhas = api.get(f"/api/propostas/{f.pid}", headers=h(f.ana.id)).json()["linhas"]
    assert {x["sku_validacao"] for x in linhas} == {"pendente"} and linhas[0]["pedido"]["prefixo"] == "CD"
