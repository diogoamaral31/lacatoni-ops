"""PE-212: depois de um restauro para um ponto anterior, não se reutilizam números e os ficheiros batem certo."""
from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from lacatoni_ops.comercial import criar_proposta
from lacatoni_ops.platform import restauro
from lacatoni_ops.platform.authz import Papel
from lacatoni_ops.platform.storage import ArmazemLocal, SemAntivirus
from tests.conftest import TEST_URL
from tests.helpers import novo_cliente, novo_pedido_artigo, novo_utilizador

pytestmark = pytest.mark.db
PDF = b"%PDF-1.4 conteudo"


def test_proposal_numbers_jump_ahead_so_sent_tokens_are_never_reused(conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    cli = novo_cliente(conn)
    primeiro = criar_proposta(conn, cliente_id=cli, comercial=ana).numero
    assert restauro.avancar_sequencia(conn, margem=100)
    segundo = criar_proposta(conn, cliente_id=cli, comercial=ana).numero
    assert int(segundo[-4:]) == int(primeiro[-4:]) + 101
    assert conn.execute("SELECT count(*) FROM auditoria WHERE acao = 'avancar_sequencia'").fetchone() == (1,)


def test_year_without_rows_also_gets_the_margin(conn: psycopg.Connection) -> None:
    novo = restauro.avancar_sequencia(conn, margem=50, ano_atual=2027)
    assert novo == {2027: 50}
    assert conn.execute("SELECT proximo_numero_proposta(2027)").fetchone() == ("LAC-P-2027-0051",)


@pytest.mark.parametrize("margem", [0, -5, 10_000])
def test_bad_or_overflowing_margin_changes_nothing(conn: psycopg.Connection, margem: int) -> None:
    conn.execute("INSERT INTO proposta_sequencia VALUES (2027, 5)")
    with pytest.raises(ValueError):
        restauro.avancar_sequencia(conn, margem=margem, ano_atual=2027)
    assert conn.execute("SELECT ultimo FROM proposta_sequencia").fetchall() == [(5,)]


def _anexo(conn: psycopg.Connection, armazem: ArmazemLocal, conteudo: bytes) -> str:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    pid = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=ana).id
    obj = armazem.guardar(conteudo, tipo="application/pdf", nome="b.pdf")
    tarefa = conn.execute("INSERT INTO design_tarefa (proposta_id, pedido_artigo_id, briefing, criada_por)"
                          " VALUES (%s, %s, 'x', %s) RETURNING id", (pid, novo_pedido_artigo(conn), ana.id)).fetchone()
    assert tarefa
    conn.execute("INSERT INTO design_anexo (tarefa_id, hash, nome) VALUES (%s, %s, 'b.pdf')", (tarefa[0], obj.sha256))
    return obj.chave


def test_missing_or_tampered_objects_are_reported(conn: psycopg.Connection, tmp_path: Path) -> None:
    armazem = ArmazemLocal(tmp_path, antivirus=SemAntivirus(), segredo=b"s" * 32)
    a, b = _anexo(conn, armazem, PDF), _anexo(conn, armazem, PDF + b"2")
    assert restauro.verificar_objetos(conn, tmp_path) == []
    (tmp_path / a).unlink()
    (tmp_path / b).write_bytes(b"adulterado")
    assert sorted(p.problema for p in restauro.verificar_objetos(conn, tmp_path)) == ["adulterado", "em falta"]


def test_command_line_reports_and_exits_non_zero(conn: psycopg.Connection, tmp_path: Path,
                                                 monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    armazem = ArmazemLocal(tmp_path, antivirus=SemAntivirus(), segredo=b"s" * 32)
    chave = _anexo(conn, armazem, PDF)
    assert restauro.main(["verificar"]) == 0
    saida = capsys.readouterr().out
    assert "envios por reconciliar: 0" in saida and "trabalhos por rever: 0" in saida
    (tmp_path / chave).unlink()
    assert restauro.main(["verificar"]) == 1
    assert restauro.main(["avancar", "--margem", "10"]) == 0
    assert restauro.main(["outra-coisa"]) == 2
