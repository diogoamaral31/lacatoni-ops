"""PE-305: o mapeamento de colunas de cada cliente fica guardado após a primeira confirmação."""
from __future__ import annotations

import psycopg
import pytest

from lacatoni_ops.ingestao import Mapeamento, extrair_csv_do_cliente, guardar_mapeamento
from lacatoni_ops.platform.authz import Papel, Recusado
from tests.helpers import novo_cliente, novo_utilizador

pytestmark = pytest.mark.db
DADOS = b"Talla;Cuantos\nM;3\n"
MAP = Mapeamento({"tamanho": "Talla", "quantidade": "Cuantos"})


def test_first_confirmation_is_reused_for_that_client_only(conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    clube, outro = novo_cliente(conn), novo_cliente(conn)
    assert not extrair_csv_do_cliente(conn, clube, DADOS).reconhecido
    guardar_mapeamento(conn, cliente_id=clube, cabecalho=("Talla", "Cuantos"), mapeamento=MAP, autor=ana)
    r = extrair_csv_do_cliente(conn, clube, b"talla ;CUANTOS\nL;2\n")           # mesma forma, outra grafia
    assert r.reconhecido and [(x.tamanho, x.quantidade) for x in r.linhas] == [("L", 2)]
    assert not extrair_csv_do_cliente(conn, outro, DADOS).reconhecido
    assert not extrair_csv_do_cliente(conn, clube, b"Talla;Otra\nM;3\n").reconhecido
    assert conn.execute("SELECT count(*) FROM auditoria WHERE objeto_tipo = 'mapeamento_csv'").fetchone() == (1,)


def test_confirming_again_replaces_and_invalid_or_unauthorised_is_refused(conn: psycopg.Connection) -> None:
    ana, des = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.DESIGN)
    clube = novo_cliente(conn)
    cab = ("Talla", "Cuantos", "Extra")
    guardar_mapeamento(conn, cliente_id=clube, cabecalho=cab, mapeamento=MAP, autor=ana)
    guardar_mapeamento(conn, cliente_id=clube, cabecalho=cab, autor=ana,
                       mapeamento=Mapeamento({"tamanho": "Talla", "quantidade": "Extra"}))
    r = extrair_csv_do_cliente(conn, clube, b"Talla;Cuantos;Extra\nM;3;9\n")
    assert [x.quantidade for x in r.linhas] == [9]
    with pytest.raises(Recusado):
        guardar_mapeamento(conn, cliente_id=clube, cabecalho=cab, mapeamento=MAP, autor=des)
    with pytest.raises(ValueError):
        guardar_mapeamento(conn, cliente_id=clube, cabecalho=cab, autor=ana, mapeamento=Mapeamento({"tamanho": "Talla"}))
