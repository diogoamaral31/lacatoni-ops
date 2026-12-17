"""PE-115: quem tem de corrigir um SKU rejeitado é avisado, com o motivo."""
from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.catalogo import AcaoValidacao, ConflitoCatalogo
from lacatoni_ops.comercial import cancelar_proposta, gerar_skus_da_versao, validar_skus_das_versoes
from lacatoni_ops.comunicacao import CanalPorPreferencia, enviar_pendentes, ler_inbox, projetar_notificacoes
from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from tests.helpers import novo_utilizador
from tests.integration.test_geracao_skus import Fluxo
from tests.integration.test_web_api import api, h

pytestmark = pytest.mark.db
__all__ = ["api"]


def _gerado(conn: psycopg.Connection) -> tuple[Fluxo, list[int], Utilizador]:
    f = Fluxo(conn)
    f.aprovar()
    ids = gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    projetar_notificacoes(conn)
    return f, list(ids.values()), novo_utilizador(conn, Papel.VALIDADOR_SKU)


def test_the_owner_is_told_which_skus_and_why(conn: psycopg.Connection) -> None:
    f, ids, val = _gerado(conn)
    outro = novo_utilizador(conn, Papel.COMERCIAL)
    assert validar_skus_das_versoes(conn, sku_ids=ids, acao=AcaoValidacao.REJEITAR, validador=val,
                                    motivo="é do outro clube", tipo_erro="prefixo") == 2
    assert projetar_notificacoes(conn) == 1                                # um aviso por lote, não por SKU
    enviar_pendentes(conn, CanalPorPreferencia(conn))
    [aviso] = [i for i in ler_inbox(conn, f.ana.id) if i.assunto.startswith("SKUs rejeitados")]
    assert "MAAZBRTM" in aviso.corpo and "MAAZBRTL" in aviso.corpo and "prefixo: é do outro clube" in aviso.corpo
    assert ler_inbox(conn, outro.id) == []
    ev = conn.execute("SELECT de, para, autor FROM evento WHERE tipo = 'skus_rejeitados'").fetchall()
    assert ev == [("aguarda_validacao_sku", "a_codificar", val.id)]


def test_approving_tells_nobody_and_a_failed_batch_leaves_no_trace(conn: psycopg.Connection) -> None:
    f, ids, val = _gerado(conn)
    validar_skus_das_versoes(conn, sku_ids=ids[:1], acao=AcaoValidacao.APROVAR, validador=val)
    with pytest.raises(ConflitoCatalogo):                                  # o primeiro já não está pendente
        validar_skus_das_versoes(conn, sku_ids=ids, acao=AcaoValidacao.REJEITAR, validador=val,
                                 motivo="x", tipo_erro="cor")
    assert projetar_notificacoes(conn) == 0


def test_the_approver_of_the_version_cannot_validate(conn: psycopg.Connection) -> None:
    f, ids, _ = _gerado(conn)
    ana = Utilizador(f.ana.id, frozenset({Papel.COMERCIAL, Papel.VALIDADOR_SKU}))
    with pytest.raises(Recusado):
        validar_skus_das_versoes(conn, sku_ids=ids, acao=AcaoValidacao.APROVAR, validador=ana)


def test_a_cancelled_proposal_warns_nobody(conn: psycopg.Connection) -> None:
    f, ids, val = _gerado(conn)
    cancelar_proposta(conn, proposta_id=f.pid, motivo="x", autor=f.ana)
    validar_skus_das_versoes(conn, sku_ids=ids, acao=AcaoValidacao.REJEITAR, validador=val, motivo="x", tipo_erro="cor")
    assert projetar_notificacoes(conn) == 0


def test_over_http(api: TestClient, conn: psycopg.Connection, tmp_path: Path) -> None:
    _, ids, val = _gerado(conn)
    r = api.post("/api/skus/validar", headers=h(val.id),
                 json={"ids": ids, "acao": "rejeitado", "motivo": "m", "tipo_erro": "malha"})
    assert r.status_code == 200 and r.json() == {"validados": 2}
    assert projetar_notificacoes(conn) == 1
