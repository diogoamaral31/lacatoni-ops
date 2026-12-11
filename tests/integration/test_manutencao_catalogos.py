"""PE-123: manutenção de catálogos por quem tem o papel certo, auditada, sem apagar nem mudar códigos."""
from __future__ import annotations

import psycopg
import pytest

from lacatoni_ops.catalogo import (
    atualizar_valor,
    criar_valor,
    listar_valores,
    mudar_ativo,
)
from lacatoni_ops.platform.authz import Papel, Recusado
from tests.helpers import novo_sku, novo_utilizador

pytestmark = pytest.mark.db


def auditoria(conn: psycopg.Connection, tipo: str) -> list[tuple[str, str]]:
    return [(r[0], r[1]) for r in conn.execute(
        "SELECT acao, objeto_id FROM auditoria WHERE objeto_tipo = %s ORDER BY id", (tipo,))]


def test_only_administration_maintains_catalogs(conn: psycopg.Connection) -> None:
    com = novo_utilizador(conn, Papel.COMERCIAL)
    with pytest.raises(Recusado):
        criar_valor(conn, autor=com, catalogo="cor", codigo="ZZ", nome="Zebra")
    with pytest.raises(Recusado):
        mudar_ativo(conn, autor=com, catalogo="cor", codigo="ZZ", ativo=False)


@pytest.mark.parametrize(("catalogo", "extra"), [
    ("molde", {}), ("malha", {"processo_padrao": "sublimado"}), ("cor", {}),
    ("tamanho", {"ordem": 90}), ("prefixo", {}),
])
def test_create_edit_deactivate_each_catalog(conn: psycopg.Connection, catalogo: str, extra: dict[str, object]) -> None:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    codigo = "777" if catalogo == "molde" else "Q9"
    criar_valor(conn, autor=adm, catalogo=catalogo, codigo=codigo, nome="Nome A", **extra)  # type: ignore[arg-type]
    atualizar_valor(conn, autor=adm, catalogo=catalogo, codigo=codigo, nome="Nome B")
    mudar_ativo(conn, autor=adm, catalogo=catalogo, codigo=codigo, ativo=False)
    v = next(x for x in listar_valores(conn, catalogo) if x["codigo"] == codigo)
    assert v["nome"] == "Nome B" and v["ativo"] is False
    assert [a for a, _ in auditoria(conn, f"catalogo_{catalogo}")] == ["criar", "atualizar", "desativar"]


def test_malha_process_can_change_and_is_validated(conn: psycopg.Connection) -> None:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    criar_valor(conn, autor=adm, catalogo="malha", codigo="M7", nome="Malha 7", processo_padrao="corte")
    atualizar_valor(conn, autor=adm, catalogo="malha", codigo="M7", processo_padrao="transfer")
    assert next(x for x in listar_valores(conn, "malha") if x["codigo"] == "M7")["processo_padrao"] == "transfer"
    with pytest.raises(ValueError):
        atualizar_valor(conn, autor=adm, catalogo="malha", codigo="M7", processo_padrao="inventado")


def test_code_never_changes_and_existing_skus_are_untouched(conn: psycopg.Connection) -> None:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    sku = novo_sku(conn)
    antes = conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone()
    criar_valor(conn, autor=adm, catalogo="cor", codigo="Q8", nome="Nova")
    mudar_ativo(conn, autor=adm, catalogo="cor", codigo="Q8", ativo=False)
    assert conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone() == antes
    with pytest.raises(TypeError):
        atualizar_valor(conn, autor=adm, catalogo="cor", codigo="Q8", novo_codigo="Q7")  # type: ignore[call-arg]


def test_duplicates_and_unknown_values_are_refused(conn: psycopg.Connection) -> None:
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    criar_valor(conn, autor=adm, catalogo="cor", codigo="Q6", nome="A")
    with pytest.raises(psycopg.errors.UniqueViolation):
        criar_valor(conn, autor=adm, catalogo="cor", codigo="Q6", nome="B")
    with pytest.raises(LookupError):
        mudar_ativo(conn, autor=adm, catalogo="cor", codigo="NAO", ativo=False)
    with pytest.raises(ValueError):
        criar_valor(conn, autor=adm, catalogo="cor", codigo="Q5", nome="   ")
