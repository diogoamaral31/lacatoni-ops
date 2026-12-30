"""PE-215: as páginas com listas fazem sempre o mesmo número de consultas, sejam 3 linhas ou 3 000. O teste de carga
(`scripts/carga.py`) mostrou os KPIs a passar de 0,4 s para 6 s com dez pessoas, por uma consulta por proposta."""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest

from lacatoni_ops import ingestao as ing
from lacatoni_ops import kpi
from lacatoni_ops.comercial import adicionar_contacto
from lacatoni_ops.design import tempo_em_design, tempos_em_design
from lacatoni_ops.platform.authz import Papel, Utilizador
from lacatoni_ops.web.correio import triagem
from tests.helpers import novo_cliente, novo_pedido_artigo, novo_utilizador
from tests.integration.test_lote3 import armazem as armazem_local

pytestmark = pytest.mark.db


def consultas(conn: psycopg.Connection, f: Callable[[], Any]) -> int:
    n = 0

    class Contador(psycopg.Cursor[Any]):
        def execute(self, *a: Any, **k: Any) -> Any:
            nonlocal n
            n += 1
            return super().execute(*a, **k)
    antes, conn.cursor_factory = conn.cursor_factory, Contador
    try:
        f()
    finally:
        conn.cursor_factory = antes
    return n


def _aprovadas(conn: psycopg.Connection, dono: Utilizador, quantas: int, desde: int) -> None:
    cli = novo_cliente(conn)
    for g in range(desde, desde + quantas):
        row = conn.execute("INSERT INTO proposta (numero, cliente_id, comercial_id, criada_em) VALUES (%s, %s, %s,"
                           " now() - interval '9 days') RETURNING id", (f"LAC-P-2020-{g:04d}", cli, dono.id)).fetchone()
        assert row
        conn.execute("INSERT INTO proposta_versao (proposta_id, n, estado, aa, enviada_por, enviada_em, decidida_por,"
                     " decidida_em, evidencia) VALUES (%s, 1, 'aprovada', '26', %s, now() - interval '5 days', %s,"
                     " now() - interval '1 day', 'ok')", (row[0], dono.id, dono.id))
        conn.execute("INSERT INTO design_tarefa (proposta_id, pedido_artigo_id, criada_por, briefing, criada_em)"
                     " VALUES (%s, %s, %s, 'x', now() - interval '8 days')", (row[0], novo_pedido_artigo(conn), dono.id))


def test_the_kpi_page_does_not_query_per_proposal(conn: psycopg.Connection) -> None:
    ana, agora = novo_utilizador(conn, Papel.COMERCIAL), datetime.now(UTC)
    _aprovadas(conn, ana, 1, 1)
    poucas = consultas(conn, lambda: kpi.painel(conn, agora))
    _aprovadas(conn, ana, 12, 100)
    assert consultas(conn, lambda: kpi.painel(conn, agora)) == poucas
    [kn7] = [x for x in kpi.painel(conn, agora) if x.id == "KN7"]
    assert kn7.medida.n == 13 and kn7.medida.extra and (kn7.medida.extra["cliente_p50"] or 0) > 0


def test_design_time_in_bulk_is_the_same_as_one_by_one(conn: psycopg.Connection) -> None:
    ana, agora = novo_utilizador(conn, Papel.COMERCIAL), datetime.now(UTC)
    _aprovadas(conn, ana, 3, 1)
    conn.execute("UPDATE design_tarefa SET cancelada_em = now() - interval '6 days', estado = 'cancelada',"
                 " motivo_cancelamento = 'x' WHERE id = 2")
    ate = {int(p): agora - timedelta(days=int(p)) for (p,) in conn.execute("SELECT id FROM proposta")}
    um_a_um = {p: sum(tempo_em_design(conn, t, a) for (t,) in conn.execute(
        "SELECT id FROM design_tarefa WHERE proposta_id = %s", (p,)).fetchall()) for p, a in ate.items()}
    assert tempos_em_design(conn, ate) == um_a_um and len(set(um_a_um.values())) > 1


def test_the_triage_page_does_not_query_per_message(conn: psycopg.Connection, tmp_path: Path) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    caixa = "geral@lacatoni.pt"
    ing.adicionar_caixa(conn, endereco=caixa, tipo="PARTILHADA", pastas=("INBOX",))
    fonte, armazem = ing.FonteFalsa(), armazem_local(tmp_path)

    def chegam(ids: range) -> None:
        for i in ids:
            cli = novo_cliente(conn)
            adicionar_contacto(conn, cliente_id=cli, nome="Carla", email=f"carla@clube{i}.pt")
            conn.execute("INSERT INTO proposta (numero, cliente_id, comercial_id) VALUES (%s, %s, %s)",
                         (f"LAC-P-2020-{i:04d}", cli, ana.id))
            fonte.entregar(caixa, "INBOX", ing.email_falso(mid=f"<{i}@x>", de=f"carla@clube{i}.pt",
                                                           anexos=[(f"{i}.csv", "text/csv", b"a;b\n1;2\n")]))
        assert ing.ingerir_todas(conn, fonte=fonte, armazem=armazem).falhas == {}
    chegam(range(1, 2))
    poucas = consultas(conn, lambda: triagem(conn, ana))
    chegam(range(2, 12))
    assert consultas(conn, lambda: triagem(conn, ana)) == poucas
    itens = triagem(conn, ana)
    assert len(itens) == 11
    for x in itens:
        i = int(x["anexos"][0]["nome"].split(".")[0])
        assert x["remetente"] == f"carla@clube{i}.pt" and len(x["clientes_sugeridos"]) == 1
        assert [p["numero"] for p in x["propostas_sugeridas"]] == [f"LAC-P-2020-{i:04d}"]
