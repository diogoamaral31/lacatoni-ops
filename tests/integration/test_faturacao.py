"""ADR-0006, opção A: na faturação a fila só leva os artigos novos; a fatura cria-a uma pessoa no Sage e regista-a
na app (ou a leitura do Sage encontra-a pela referência). Com a flag `sage.documento_pela_api`, a encomenda também
vai pela fila (opção B)."""
from __future__ import annotations

import psycopg
import pytest

from lacatoni_ops import producao, sage
from lacatoni_ops.comercial import EstadoProposta, estado_proposta_db, registar_fatura
from lacatoni_ops.platform.authz import Papel, Recusado
from lacatoni_ops.platform.flags import set_flag
from tests.helpers import novo_utilizador
from tests.integration.test_producao import aprovada, ops
from tests.sage_falso import ligar_escrita

pytestmark = pytest.mark.db


def produzida(conn: psycopg.Connection) -> tuple[int, str]:
    """Proposta com a produção toda feita: pronta a faturar. Devolve (proposta, referência externa)."""
    f = aprovada(conn, processo="merchandise")
    conn.execute("UPDATE cliente SET codigo_sage = 'C9' WHERE id = (SELECT cliente_id FROM proposta WHERE id = %s)",
                 (f.pid,))
    oid = producao.lancar(conn, f.pid)
    assert oid
    rui = novo_utilizador(conn, Papel.PRODUCAO)
    for o in ops(conn, oid).values():
        producao.concluir(conn, operacao_id=o, qtd=5, autor=rui)
    numero = conn.execute("SELECT numero FROM proposta WHERE id = %s", (f.pid,)).fetchone()
    assert numero
    return f.pid, f"{numero[0]}/1"


def tipos(conn: psycopg.Connection, pid: int) -> list[str]:
    return [t for (t,) in conn.execute("SELECT tipo FROM sage_comando WHERE proposta_id = %s ORDER BY seq", (pid,))]


def test_nothing_goes_to_the_sage_while_in_production(conn: psycopg.Connection,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    f = aprovada(conn)
    assert sage.sincronizar_comandos(conn, f.pid).criados == 0


def test_at_invoicing_only_the_new_articles_are_queued(conn: psycopg.Connection,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    pid, _ = produzida(conn)
    assert estado_proposta_db(conn, pid) == EstadoProposta.A_REGISTAR_SAGE
    assert sage.sincronizar_comandos(conn, pid).criados == 5
    assert tipos(conn, pid) == ["CRIAR_ARTIGO"] * 5
    assert sage.sincronizar_comandos(conn, pid).criados == 0                    # repetir não duplica
    assert sage.sincronizar_pendentes(conn) == 0


def test_with_option_b_the_order_also_goes_through_the_queue(conn: psycopg.Connection,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    ligar_escrita(conn, monkeypatch)
    set_flag(conn, "sage.documento_pela_api", True, autor="teste")
    pid, _ = produzida(conn)
    assert sage.sincronizar_comandos(conn, pid).criados == 6
    assert tipos(conn, pid)[-1] == "CRIAR_ENCOMENDA"


def test_a_person_registers_the_invoice_made_in_the_sage(conn: psycopg.Connection) -> None:
    f = aprovada(conn)
    carina = novo_utilizador(conn, Papel.PLANEAMENTO)
    with pytest.raises(ValueError, match="pronta a faturar"):
        registar_fatura(conn, proposta_id=f.pid, ref_sage="FA 2026/1", autor=carina)
    pid, ref = produzida(conn)
    with pytest.raises(Recusado):
        registar_fatura(conn, proposta_id=pid, ref_sage="FA 2026/1", autor=novo_utilizador(conn, Papel.COMERCIAL))
    with pytest.raises(ValueError):
        registar_fatura(conn, proposta_id=pid, ref_sage="  ", autor=carina)
    registar_fatura(conn, proposta_id=pid, ref_sage=" FA 2026/1 ", autor=carina)
    assert estado_proposta_db(conn, pid) == EstadoProposta.REGISTADA
    row = conn.execute("SELECT ref_externa, ref_sage FROM proposta_sage_doc WHERE proposta_id = %s", (pid,)).fetchone()
    assert row == (ref, "FA 2026/1")
    assert conn.execute("SELECT autor FROM evento WHERE tipo = 'proposta_registada' AND proposta_id = %s",
                        (pid,)).fetchone() == (carina.id,)


def test_the_sage_reading_finds_the_invoice_by_its_reference(conn: psycopg.Connection) -> None:
    pid, ref = produzida(conn)
    adm = novo_utilizador(conn, Papel.ADMINISTRACAO)
    token = sage.criar_dispositivo(conn, nome="escritor", autor=adm)
    did = sage.autenticar_dispositivo(conn, token)
    assert did
    assert sage.registar_leitura(conn, dispositivo_id=did, tipo="encomendas",
                                 itens=[sage.ItemLido(ref, "FA 2026/7"), sage.ItemLido("LAC-P-2026-9999/1", "X")]) == 1
    assert estado_proposta_db(conn, pid) == EstadoProposta.REGISTADA
