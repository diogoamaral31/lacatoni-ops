"""PE-103: modelo de dados do módulo comercial (constraints e triggers de imutabilidade)."""
from __future__ import annotations

import threading
from itertools import product

import psycopg
import pytest

from lacatoni_ops.comercial import TRANSICOES_VERSAO, EstadoVersao, criar_proposta
from lacatoni_ops.platform.authz import Papel
from tests.conftest import TEST_URL
from tests.helpers import novo_cliente, novo_pedido_artigo, novo_sku, novo_utilizador

pytestmark = pytest.mark.db

SQL_PROPOSTA = ("INSERT INTO proposta (numero, cliente_id, comercial_id) "
                "VALUES (%s, %s, %s) RETURNING id")


def _proposta(conn: psycopg.Connection, numero: str = "LAC-P-2026-0001") -> tuple[int, int]:
    u = novo_utilizador(conn, Papel.COMERCIAL)
    row = conn.execute(SQL_PROPOSTA, (numero, novo_cliente(conn), u.id)).fetchone()
    assert row
    return int(row[0]), u.id


def _versao(conn: psycopg.Connection, pid: int, n: int = 1, estado: str = "rascunho",
            user: int | None = None) -> int:
    decidida = estado in ("aprovada", "nao_aprovada", "substituida")
    row = conn.execute(
        "INSERT INTO proposta_versao (proposta_id, n, estado, enviada_por, enviada_em,"
        " decidida_por, decidida_em, evidencia, aa, desistida_em) VALUES (%s,%s,%s,%s,"
        " CASE WHEN %s THEN now() END, %s, CASE WHEN %s THEN now() END, %s, %s,"
        " CASE WHEN %s THEN now() END) RETURNING id",
        (pid, n, estado, user if estado != "rascunho" else None, estado != "rascunho",
         user if decidida else None, decidida, "nota" if decidida else None,
         "26" if estado in ("aprovada", "substituida") else None, estado == "desistida")).fetchone()
    assert row
    return int(row[0])


def _linha(conn: psycopg.Connection, vid: int, key: str = "k1", **kw: object) -> int:
    cols: dict[str, object] = dict(sku_id=novo_sku(conn), pedido_artigo_id=None)
    cols.update(kw)
    row = conn.execute(
        "INSERT INTO proposta_linha (versao_id, linha_key, ordem, sku_id, pedido_artigo_id, cor,"
        " tamanho, qtd, preco_unit) VALUES (%s,%s,1,%s,%s,'AZ','M',10,9.5) RETURNING id",
        (vid, key, cols["sku_id"], cols["pedido_artigo_id"])).fetchone()
    assert row
    return int(row[0])


def test_type_column_does_not_exist_and_state_is_not_stored_on_proposal(
        conn: psycopg.Connection) -> None:
    cols = {r[0] for r in conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name IN ('proposta_versao', 'proposta')")}
    assert "tipo" not in cols and "estado_proposta" not in cols
    assert "estado" in cols  # só o estado da versão


def test_line_needs_exactly_one_of_sku_or_new_article(conn: psycopg.Connection) -> None:
    pid, _ = _proposta(conn)
    vid = _versao(conn, pid)
    _linha(conn, vid, "a")
    _linha(conn, vid, "b", sku_id=None, pedido_artigo_id=novo_pedido_artigo(conn))
    with pytest.raises(psycopg.errors.CheckViolation):  # ambos
        _linha(conn, vid, "c", pedido_artigo_id=novo_pedido_artigo(conn))
    with pytest.raises(psycopg.errors.CheckViolation):  # nenhum
        _linha(conn, vid, "d", sku_id=None)


def test_version_constraints(conn: psycopg.Connection) -> None:
    pid, uid = _proposta(conn)
    _versao(conn, pid, 1, "pendente", uid)
    with pytest.raises(psycopg.errors.UniqueViolation):  # (proposta, n)
        _versao(conn, pid, 1)
    with pytest.raises(psycopg.errors.UniqueViolation):  # duas pendentes
        _versao(conn, pid, 2, "pendente", uid)
    _versao(conn, pid, 3, "aprovada", uid)
    with pytest.raises(psycopg.errors.UniqueViolation):  # duas aprovadas
        _versao(conn, pid, 4, "aprovada", uid)
    _versao(conn, pid, 5, "nao_aprovada", uid)  # várias não aprovadas são legítimas
    with pytest.raises(psycopg.errors.CheckViolation):  # estado fora do enum
        conn.execute("INSERT INTO proposta_versao (proposta_id, n, estado) VALUES (%s, 9, 'xpto')",
                     (pid,))


def test_kp4_decision_without_user_is_refused_by_the_database(conn: psycopg.Connection) -> None:
    pid, uid = _proposta(conn)
    vid = _versao(conn, pid, 1, "pendente", uid)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE proposta_versao SET estado='aprovada', decidida_em=now(),"
                     " evidencia='x', aa='26' WHERE id=%s", (vid,))
    with pytest.raises(psycopg.errors.CheckViolation):  # utilizador mas sem evidência
        conn.execute("UPDATE proposta_versao SET estado='aprovada', decidida_em=now(),"
                     " decidida_por=%s, aa='26' WHERE id=%s", (uid, vid))


def test_sent_version_needs_sender(conn: psycopg.Connection) -> None:
    pid, _ = _proposta(conn)
    vid = _versao(conn, pid)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE proposta_versao SET estado='pendente' WHERE id=%s", (vid,))


def test_circular_fk_is_deferrable_and_pointer_must_belong_to_the_proposal(
        conn: psycopg.Connection) -> None:
    u = novo_utilizador(conn, Papel.COMERCIAL)
    cli = novo_cliente(conn)
    with conn.transaction():  # proposta e versão apontadas na mesma transação
        pid = conn.execute(SQL_PROPOSTA, ("LAC-P-2026-0001", cli, u.id)).fetchone()[0]  # type: ignore[index]
        vid = _versao(conn, pid)
        conn.execute("UPDATE proposta SET versao_vigente_id=%s WHERE id=%s", (vid, pid))
    outra = conn.execute(SQL_PROPOSTA, ("LAC-P-2026-0002", cli, u.id)).fetchone()[0]  # type: ignore[index]
    with pytest.raises(psycopg.errors.ForeignKeyViolation):  # versão de outra proposta
        conn.execute("UPDATE proposta SET versao_vigente_id=%s WHERE id=%s", (vid, outra))
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("UPDATE proposta SET versao_aprovada_id=%s WHERE id=%s", (vid, outra))


def test_cancellation_needs_reason(conn: psycopg.Connection) -> None:
    pid, _ = _proposta(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE proposta SET cancelada_em=now() WHERE id=%s", (pid,))
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE proposta SET cancelada_em=now(), motivo_cancelamento='  ' "
                     "WHERE id=%s", (pid,))
    conn.execute("UPDATE proposta SET cancelada_em=now(), motivo_cancelamento='desistiu' "
                 "WHERE id=%s", (pid,))


def test_draft_is_editable_but_sent_version_is_frozen(conn: psycopg.Connection) -> None:
    pid, uid = _proposta(conn)
    vid = _versao(conn, pid)
    lid = _linha(conn, vid)
    conn.execute("INSERT INTO personalizacao (linha_id, ordem, codigo, valor) "
                 "VALUES (%s, 1, 'NOME', 'Rui')", (lid,))
    conn.execute("UPDATE proposta_linha SET qtd=11 WHERE id=%s", (lid,))  # rascunho: livre
    conn.execute("UPDATE proposta_versao SET estado='pendente', enviada_por=%s,"
                 " enviada_em=now(), email_envio_id='<m@x>' WHERE id=%s", (uid, vid))
    frozen = [
        "UPDATE proposta_linha SET qtd=12 WHERE id={lid}",
        "UPDATE proposta_linha SET preco_unit=1 WHERE id={lid}",
        "DELETE FROM proposta_linha WHERE id={lid}",
        "UPDATE personalizacao SET valor='X' WHERE linha_id={lid}",
        "DELETE FROM personalizacao WHERE linha_id={lid}",
        "INSERT INTO personalizacao (linha_id, ordem, codigo, valor) VALUES ({lid},2,'NUMC','7')",
        "INSERT INTO proposta_linha (versao_id, linha_key, ordem, sku_id, cor, tamanho, qtd,"
        " preco_unit) VALUES ({vid},'nova',2,{sku},'AZ','M',1,1)",
        "UPDATE proposta_versao SET n=7 WHERE id={vid}",
        "UPDATE proposta_versao SET email_envio_id='outro' WHERE id={vid}",
        "UPDATE proposta_versao SET enviada_por=NULL WHERE id={vid}",
        "DELETE FROM proposta_versao WHERE id={vid}",
        "TRUNCATE proposta_linha CASCADE",
        "TRUNCATE personalizacao",
        "TRUNCATE proposta_versao CASCADE",
    ]
    sku = novo_sku(conn)
    for sql in frozen:
        with pytest.raises(psycopg.errors.RaiseException, match="imutáve|só de acréscimo"):
            conn.execute(sql.format(lid=lid, vid=vid, sku=sku))  # type: ignore[arg-type]
    # os campos de estado continuam a poder mudar (pendente -> aprovada)
    conn.execute("UPDATE proposta_versao SET estado='aprovada', decidida_por=%s,"
                 " decidida_em=now(), evidencia='ok', aa='26' WHERE id=%s", (uid, vid))
    with pytest.raises(psycopg.errors.RaiseException, match="imutáve"):  # decisão fixa
        conn.execute("UPDATE proposta_versao SET evidencia='mudou' WHERE id=%s", (vid,))


def test_draft_version_can_be_discarded_with_its_lines(conn: psycopg.Connection) -> None:
    pid, _ = _proposta(conn)
    vid = _versao(conn, pid)
    lid = _linha(conn, vid)
    conn.execute("INSERT INTO personalizacao (linha_id, ordem, codigo, valor) "
                 "VALUES (%s, 1, 'NOME', 'Rui')", (lid,))
    conn.execute("DELETE FROM proposta_versao WHERE id=%s", (vid,))
    assert conn.execute("SELECT count(*) FROM proposta_linha").fetchone() == (0,)


def test_linha_sku_is_write_once_and_allowed_on_frozen_versions(conn: psycopg.Connection) -> None:
    pid2, uid2 = _proposta(conn, "LAC-P-2026-0002")
    v2 = _versao(conn, pid2)
    lid = _linha(conn, v2, sku_id=None, pedido_artigo_id=novo_pedido_artigo(conn))
    conn.execute("UPDATE proposta_versao SET estado='pendente', enviada_por=%s, enviada_em=now() "
                 "WHERE id=%s", (uid2, v2))
    sku = novo_sku(conn)
    conn.execute("INSERT INTO linha_sku (linha_id, sku_id) VALUES (%s, %s)", (lid, sku))
    for sql in ("UPDATE linha_sku SET sku_id = sku_id", "DELETE FROM linha_sku",
                "TRUNCATE linha_sku"):
        with pytest.raises(psycopg.errors.RaiseException, match="só de acréscimo"):
            conn.execute(sql)  # type: ignore[arg-type]


def test_db_version_transitions_match_the_python_table(conn: psycopg.Connection) -> None:
    for i, (de, para) in enumerate(product(EstadoVersao, EstadoVersao)):
        if de == para:
            continue
        pid, uid = _proposta(conn, f"LAC-P-2026-{i + 1:04d}")
        vid = _versao(conn, pid, 1, de.value, uid)
        decidida = para.value in ("aprovada", "nao_aprovada", "substituida")
        enviada = para.value != "rascunho"
        try:
            with conn.transaction():
                conn.execute(
                    "UPDATE proposta_versao SET estado=%s,"
                    " enviada_por=COALESCE(enviada_por, %s),"
                    " enviada_em=COALESCE(enviada_em, now()),"
                    " decidida_por=COALESCE(decidida_por, %s), decidida_em=COALESCE(decidida_em,"
                    " CASE WHEN %s THEN now() END), evidencia=COALESCE(evidencia,"
                    " CASE WHEN %s THEN 'e' END),"
                    " aa=CASE WHEN %s IN ('aprovada','substituida') THEN '26' END,"
                    " desistida_em=CASE WHEN %s = 'desistida' THEN now() END WHERE id=%s",
                    (para.value, uid if enviada else None, uid if decidida else None,
                     decidida, decidida, para.value, para.value, vid))
            aceite = True
        except (psycopg.errors.RaiseException, psycopg.errors.CheckViolation):
            aceite = False
        assert aceite == ((de, para) in TRANSICOES_VERSAO), (de, para)


def test_50_concurrent_creations_get_unique_numbers(conn: psycopg.Connection) -> None:
    comercial = novo_utilizador(conn, Papel.COMERCIAL)
    cliente = novo_cliente(conn)
    numeros: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        assert TEST_URL
        with psycopg.connect(TEST_URL, autocommit=True) as c:
            ref = criar_proposta(c, cliente_id=cliente, comercial=comercial)
            with lock:
                numeros.append(ref.numero)

    ts = [threading.Thread(target=worker) for _ in range(50)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(numeros) == 50 and len(set(numeros)) == 50
    assert all(n.startswith("LAC-P-") for n in numeros)


def test_event_table_is_immutable_and_idempotent(conn: psycopg.Connection) -> None:
    conn.execute("INSERT INTO evento (tipo, chave, ocorrido_em) VALUES ('t', 'k', now())")
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute("INSERT INTO evento (tipo, chave, ocorrido_em) VALUES ('t', 'k', now())")
    for sql in ("UPDATE evento SET tipo='x'", "DELETE FROM evento", "TRUNCATE evento"):
        with pytest.raises(psycopg.errors.RaiseException, match="só de acréscimo"):
            conn.execute(sql)  # type: ignore[arg-type]
    conn.execute("SET ROLE lacatoni_app")
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE evento SET tipo='x'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM proposta_sequencia")  # sem DELETE concedido
    finally:
        conn.execute("RESET ROLE")


def test_sage_doc_history(conn: psycopg.Connection) -> None:
    pid, uid = _proposta(conn)
    v1 = _versao(conn, pid, 1, "aprovada", uid)
    ins = ("INSERT INTO proposta_sage_doc (proposta_id, versao_id, ref_externa, estado) "
           "VALUES (%s, %s, %s, %s)")
    conn.execute(ins, (pid, v1, "LAC-P-2026-0001/1", "ATIVO"))
    with pytest.raises(psycopg.errors.UniqueViolation):  # um só ativo por referência (D19)
        conn.execute(ins, (pid, v1, "LAC-P-2026-0001/1", "ATIVO"))
    conn.execute(ins, (pid, v1, "LAC-P-2026-0001/1", "ANULADO"))  # histórico permitido
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(ins, (pid, v1, "x", "OUTRO"))
