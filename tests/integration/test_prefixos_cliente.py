"""PE-114: a administração define os prefixos XX de cada cliente, que a geração de SKUs usa."""
from __future__ import annotations

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.catalogo import adicionar_valor, mudar_ativo
from lacatoni_ops.comercial import (
    ErrosGeracao,
    definir_prefixos_do_cliente,
    gerar_skus_da_versao,
    prefixos_dos_clientes,
)
from lacatoni_ops.platform.authz import Papel, Recusado
from tests.helpers import novo_cliente, novo_utilizador
from tests.integration.test_geracao_skus import Fluxo
from tests.integration.test_web_api import api, h

pytestmark = pytest.mark.db
__all__ = ["api"]


def _prefixos(conn: psycopg.Connection, *codigos: str) -> None:
    for c in codigos:
        adicionar_valor(conn, "prefixo", c, c)


def _do(conn: psycopg.Connection, cliente: int) -> tuple[str, ...]:
    return next(c.prefixos for c in prefixos_dos_clientes(conn) if c.id == cliente)


def test_the_list_replaces_the_previous_one_and_is_audited(conn: psycopg.Connection) -> None:
    _prefixos(conn, "AB", "CD")
    adm, cli = novo_utilizador(conn, Papel.ADMINISTRACAO), novo_cliente(conn)
    assert _do(conn, cli) == ()
    assert definir_prefixos_do_cliente(conn, cliente_id=cli, prefixos=["cd", "AB", "AB"], autor=adm) == ("AB", "CD")
    assert definir_prefixos_do_cliente(conn, cliente_id=cli, prefixos=["CD"], autor=adm) == ("CD",)
    definir_prefixos_do_cliente(conn, cliente_id=cli, prefixos=["CD"], autor=adm)            # igual: não audita
    assert _do(conn, cli) == ("CD",)
    rows = conn.execute("SELECT dados FROM auditoria WHERE acao = 'cliente.prefixos' ORDER BY id").fetchall()
    assert [r[0] for r in rows] == [{"de": [], "para": ["AB", "CD"]}, {"de": ["AB", "CD"], "para": ["CD"]}]


def test_invalid_changes_are_refused_and_change_nothing(conn: psycopg.Connection) -> None:
    _prefixos(conn, "AB", "CD")
    adm, cli = novo_utilizador(conn, Papel.ADMINISTRACAO), novo_cliente(conn)
    definir_prefixos_do_cliente(conn, cliente_id=cli, prefixos=["AB"], autor=adm)
    mudar_ativo(conn, autor=adm, catalogo="prefixo", codigo="CD", ativo=False)
    for mau in ("ZZ", "CD"):
        with pytest.raises(ValueError, match=mau):
            definir_prefixos_do_cliente(conn, cliente_id=cli, prefixos=["AB", mau], autor=adm)
    with pytest.raises(LookupError):
        definir_prefixos_do_cliente(conn, cliente_id=999, prefixos=["AB"], autor=adm)
    with pytest.raises(Recusado):
        definir_prefixos_do_cliente(conn, cliente_id=cli, prefixos=[], autor=novo_utilizador(conn, Papel.COMERCIAL))
    assert _do(conn, cli) == ("AB",)


def test_a_prefix_deactivated_later_can_stay_while_others_change(conn: psycopg.Connection) -> None:
    _prefixos(conn, "AB", "CD")
    adm, cli = novo_utilizador(conn, Papel.ADMINISTRACAO), novo_cliente(conn)
    definir_prefixos_do_cliente(conn, cliente_id=cli, prefixos=["AB"], autor=adm)
    mudar_ativo(conn, autor=adm, catalogo="prefixo", codigo="AB", ativo=False)
    assert definir_prefixos_do_cliente(conn, cliente_id=cli, prefixos=["AB", "CD"], autor=adm) == ("AB", "CD")


def test_search_by_name(conn: psycopg.Connection) -> None:
    conn.execute("INSERT INTO cliente (nome, codigo_sage) VALUES ('Leões 100%', 'C1'), ('Águias', 'C2')")
    assert [c.nome for c in prefixos_dos_clientes(conn, texto="leões")] == ["Leões 100%"]
    assert [c.nome for c in prefixos_dos_clientes(conn, texto="%")] == ["Leões 100%"]
    assert [c.nome for c in prefixos_dos_clientes(conn, texto="c2")] == ["Águias"]


def test_generation_explains_what_is_missing_and_then_uses_the_prefix(conn: psycopg.Connection) -> None:
    f = Fluxo(conn, com_prefixo=False)
    _prefixos(conn, "CD")
    f.aprovar()
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    row = conn.execute("SELECT cliente_id FROM proposta WHERE id = %s", (f.pid,)).fetchone()
    assert row
    with pytest.raises(ErrosGeracao, match="não tem prefixo"):
        gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    definir_prefixos_do_cliente(conn, cliente_id=row[0], prefixos=["AB", "CD"], autor=adm)
    with pytest.raises(ErrosGeracao, match="vários prefixos .AB, CD."):
        gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    definir_prefixos_do_cliente(conn, cliente_id=row[0], prefixos=["CD"], autor=adm)
    ids = gerar_skus_da_versao(conn, versao_id=f.vid, verificacao_sage_ok=True)
    codigos = {r[0][2:4] for r in conn.execute("SELECT codigo FROM sku WHERE id = ANY(%s)", (list(ids.values()),))}
    assert codigos == {"CD"}


def test_over_http(api: TestClient, conn: psycopg.Connection) -> None:
    _prefixos(conn, "QX")
    adm, ana = novo_utilizador(conn, Papel.ADMINISTRACAO), novo_utilizador(conn, Papel.COMERCIAL)
    cli = novo_cliente(conn)
    url = f"/api/clientes/{cli}/prefixos"
    assert api.put(url, headers=h(ana.id), json={"prefixos": ["QX"]}).status_code == 403
    assert api.get("/api/clientes/prefixos", headers=h(ana.id)).status_code == 403
    r = api.put(url, headers=h(adm.id), json={"prefixos": ["QX"]})
    assert r.status_code == 200 and r.json() == {"prefixos": ["QX"]}
    linhas = api.get("/api/clientes/prefixos?q=clube", headers=h(adm.id)).json()
    assert {"id": cli, "nome": "Clube Teste", "codigo_sage": None, "prefixos": ["QX"]} in linhas
