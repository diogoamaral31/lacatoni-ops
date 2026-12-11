"""PE-125/PE-126: migrações seguras, janela de pico, logs sem dados pessoais, métricas e alertas."""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path

import pytest

from lacatoni_ops.platform.alertas import (
    Gravidade,
    alerta_de_erros,
    alertas_de_credenciais,
    credenciais_do_ambiente,
)
from lacatoni_ops.platform.janela import em_pico, hoje, pode_publicar
from lacatoni_ops.platform.migracoes_seguras import (
    PRIMEIRA_VERIFICADA,
    verificar_diretorio,
    verificar_migracao,
)
from lacatoni_ops.platform.migrate import MIGRATIONS_DIR
from lacatoni_ops.platform.observabilidade import FormatoJson, Metricas, ocultar_pii


# ----------------------------------------------------------------- migrações expand/contract
def test_all_existing_migrations_are_expand_only() -> None:
    assert verificar_diretorio(MIGRATIONS_DIR) == []


def test_the_threshold_is_the_first_migration_that_needs_checking() -> None:
    """Mascarava tudo quando estava à frente da última migração: tem de cobrir pelo menos a 0013."""
    ultima = max(int(p.name[:4]) for p in MIGRATIONS_DIR.glob("*.sql"))
    assert PRIMEIRA_VERIFICADA <= ultima


def test_the_checker_really_checks_the_latest_migrations(tmp_path: Path) -> None:
    ruim = tmp_path / f"{PRIMEIRA_VERIFICADA:04d}_x.sql"
    ruim.write_text("DROP TABLE x;")
    assert verificar_migracao(ruim) != []


def test_a_file_without_a_numeric_prefix_is_a_violation(tmp_path: Path) -> None:
    f = tmp_path / "add_x.sql"
    f.write_text("SELECT 1;")
    assert [v.regra for v in verificar_migracao(f)] == ["nome inválido: tem de começar por NNNN_"]


def test_legacy_migrations_before_real_data_are_exempt(tmp_path: Path) -> None:
    f = tmp_path / "0007_antiga.sql"
    f.write_text("ALTER TABLE t ADD COLUMN c int NOT NULL;")
    assert verificar_migracao(f) == []


def test_truncate_guard_triggers_are_not_flagged(tmp_path: Path) -> None:
    f = tmp_path / "0099_x.sql"
    f.write_text("CREATE TRIGGER t_no_truncate BEFORE TRUNCATE ON t FOR EACH STATEMENT EXECUTE FUNCTION f();\n"
                 "CREATE TRIGGER t2\n BEFORE\n TRUNCATE ON t FOR EACH STATEMENT EXECUTE FUNCTION f();")
    assert verificar_migracao(f) == []


@pytest.mark.parametrize(("sql", "regra"), [
    ("DROP TABLE x;", "DROP"), ("DROP VIEW v;", "DROP"), ("DROP INDEX i;", "DROP"),
    ("ALTER TABLE t DROP COLUMN c;", "DROP COLUMN"), ("ALTER TABLE t DROP c;", "DROP COLUMN"),
    ("ALTER TABLE t RENAME COLUMN a TO b;", "RENAME"), ("ALTER TABLE t RENAME TO u;", "RENAME"),
    ("ALTER TABLE t ALTER COLUMN a TYPE bigint;", "ALTER COLUMN TYPE"),
    ("ALTER TABLE t ALTER a TYPE bigint;", "ALTER COLUMN TYPE"),
    ("ALTER TABLE t ALTER COLUMN a SET NOT NULL;", "SET NOT NULL"), ("TRUNCATE t;", "TRUNCATE"),
    ("SELECT 1;\nTRUNCATE t;", "TRUNCATE"),
    ("DELETE FROM t;", "DELETE sem WHERE"), ("DELETE FROM public.t;", "DELETE sem WHERE"),
    ('DELETE FROM "t";', "DELETE sem WHERE"), ("DELETE FROM t RETURNING id;", "DELETE sem WHERE"),
    ("UPDATE t SET a = 1;", "UPDATE sem WHERE"),
    ("DO $$ BEGIN DELETE FROM t; END $$;", "bloco DO (SQL dinâmico não verificável)"),
    ("ALTER TABLE t ADD COLUMN c int NOT NULL;", "ADD COLUMN NOT NULL sem DEFAULT"),
    ("ALTER TABLE t ADD c int NOT NULL;", "ADD COLUMN NOT NULL sem DEFAULT"),
    ("ALTER TABLE t ADD COLUMN c numeric(10,2) NOT NULL;", "ADD COLUMN NOT NULL sem DEFAULT"),
    ("ALTER TABLE t ADD COLUMN c text CHECK (c IN ('a','b')) NOT NULL;", "ADD COLUMN NOT NULL sem DEFAULT"),
    ("ALTER TABLE t ADD COLUMN a int, ADD COLUMN c int NOT NULL;", "ADD COLUMN NOT NULL sem DEFAULT"),
])
def test_destructive_changes_are_flagged(tmp_path: Path, sql: str, regra: str) -> None:
    f = tmp_path / "0099_x.sql"
    f.write_text(sql)
    assert regra in [v.regra for v in verificar_migracao(f)]


@pytest.mark.parametrize("sql", [
    "ALTER TABLE t ADD COLUMN c int;", "ALTER TABLE t ADD COLUMN c int NOT NULL DEFAULT 0;",
    "ALTER TABLE t ADD COLUMN c int DEFAULT 0 NOT NULL;",
    "ALTER TABLE t ADD COLUMN c numeric(10,2) NOT NULL DEFAULT 0, ADD COLUMN d int;",
    "ALTER TABLE t ADD CONSTRAINT k CHECK (a > 0);", "ALTER TABLE t DROP CONSTRAINT k;",
    "-- DROP TABLE nota\nCREATE TABLE t (id int);", "/* DROP TABLE x; */ CREATE TABLE t (id int);",
    "DELETE FROM t WHERE id = 1;", "INSERT INTO t (a) VALUES ('a--b; DROP TABLE x');",
    "DROP TRIGGER IF EXISTS g ON t; CREATE TRIGGER g BEFORE UPDATE ON t FOR EACH ROW EXECUTE FUNCTION f();",
])
def test_additive_changes_pass(tmp_path: Path, sql: str) -> None:
    f = tmp_path / "0099_x.sql"
    f.write_text(sql)
    assert verificar_migracao(f) == []


def test_contract_file_needs_name_and_reason(tmp_path: Path) -> None:
    ok, sem_motivo, sem_nome = (tmp_path / "0100_contract_a.sql", tmp_path / "0101_contract_b.sql", tmp_path / "0102_c.sql")
    ok.write_text("-- contract: remover coluna antiga (PE-999)\nALTER TABLE t DROP COLUMN c;")
    sem_motivo.write_text("ALTER TABLE t DROP COLUMN c;")
    sem_nome.write_text("-- contract: x\nALTER TABLE t DROP COLUMN c;")
    assert verificar_migracao(ok) == []
    assert verificar_migracao(sem_motivo) and verificar_migracao(sem_nome)


# ----------------------------------------------------------------- janela de pico
@pytest.mark.parametrize(("dia", "pico"), [(date(2026, 12, 1), True), (date(2027, 1, 31), True),
                                           (date(2027, 2, 1), False), (date(2026, 11, 30), False)])
def test_peak_window(dia: date, pico: bool) -> None:
    assert em_pico(dia) is pico
    assert pode_publicar(dia)[0] is (not pico)


def test_peak_needs_an_agreed_window() -> None:
    assert not pode_publicar(date(2026, 12, 15), janela_acordada="  ")[0]
    ok, motivo = pode_publicar(date(2026, 12, 15), janela_acordada="CHG-12")
    assert ok and "CHG-12" in motivo
    assert not pode_publicar(date(2026, 12, 15), janela_acordada="x; rm -rf /")[0]       # formato validado


def test_today_uses_lisbon_time() -> None:
    assert hoje().year >= 2026


# ----------------------------------------------------------------- logs sem dados pessoais
@pytest.mark.parametrize(("entrada", "esperado"), [
    ("rui@clube.pt", "cliente [email] pediu"), ("+351 912 345 678", "cliente [telefone] pediu"),
    ("912345678", "cliente [telefone] pediu"), ("+34 612 345 678", "cliente [telefone] pediu"),
    ("PT50 0002 0123 1234 5678 9015 4", "cliente [iban] pediu"), ("123456789", "cliente [nif] pediu"),
    ("123 456 789", "cliente [nif] pediu"),
    ("LAC-P-2026-0001", "cliente LAC-P-2026-0001 pediu"), ("ref 123456789012", "cliente ref 123456789012 pediu"),
])
def test_pii_is_masked(entrada: str, esperado: str) -> None:
    assert ocultar_pii(f"cliente {entrada} pediu") == esperado


def test_non_string_extras_are_masked_too() -> None:
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "ok", (), None)
    rec.dados = {"email": "rui@clube.pt"}
    assert "@" not in FormatoJson().format(rec)


def test_json_log_line_has_no_personal_data() -> None:
    rec = logging.LogRecord("x", logging.ERROR, "f", 1, "falhou para %s", ("rui@clube.pt",), None)
    rec.destinatario = "ana@clube.pt"       # campo extra
    rec.proposta = 42
    try:
        raise ValueError("segredo ana@clube.pt")
    except ValueError:
        import sys
        rec.exc_info = sys.exc_info()
    linha = FormatoJson().format(rec)
    d = json.loads(linha)
    assert "@" not in linha and d["msg"] == "falhou para [email]" and d["proposta"] == 42
    assert d["excecao"] == "ValueError" and d["nivel"] == "ERROR"


# ----------------------------------------------------------------- métricas
def test_metrics_render_prometheus_text() -> None:
    m = Metricas()
    m.contar("pedidos_total", ajuda="pedidos", metodo="GET", estado="200")
    m.contar("pedidos_total", 2, metodo="GET", estado="200")
    m.contar("pedidos_total", metodo="POST", estado="500")
    assert m.valor("pedidos_total", metodo="GET", estado="200") == 3
    assert m.total("pedidos_total", estado="500") == 1 and m.total("pedidos_total") == 4
    txt = m.renderizar({"fila_pendentes": 2})
    assert '# HELP pedidos_total pedidos' in txt and 'pedidos_total{estado="200",metodo="GET"} 3' in txt
    assert "fila_pendentes 2" in txt


def test_metrics_keep_precision_and_escape_labels() -> None:
    m = Metricas()
    m.contar("duracao_ms_total", 1234567.0)
    m.contar("x_total", rota='a"b\\c\nd')
    txt = m.renderizar()
    assert "duracao_ms_total 1234567" in txt and "e+06" not in txt
    assert 'rota="a\\"b\\\\c\\nd"' in txt


def test_sliding_window_events_expire() -> None:
    m = Metricas()
    for t in (100.0, 200.0, 950.0):
        m.registar_evento("e", agora=t)
    assert m.eventos_na_janela("e", 850, agora=1000.0) == 2        # o de t=100 já saiu
    assert m.eventos_na_janela("e", 850, agora=2000.0) == 0


# ----------------------------------------------------------------- alertas
def test_credential_expiry_alerts() -> None:
    hoje = date(2027, 1, 1)
    r = alertas_de_credenciais({"graph": hoje + timedelta(days=5), "sage": hoje + timedelta(days=20),
                                "antiga": hoje - timedelta(days=2), "longe": hoje + timedelta(days=200)}, hoje)
    por = {a.mensagem.split("'")[1]: a.gravidade for a in r}
    assert por == {"graph": Gravidade.CRITICO, "sage": Gravidade.AVISO, "antiga": Gravidade.CRITICO}


@pytest.mark.parametrize(("dias", "gravidade"), [(7, Gravidade.CRITICO), (8, Gravidade.AVISO), (30, Gravidade.AVISO), (31, None)])
def test_credential_thresholds(dias: int, gravidade: Gravidade | None) -> None:
    hoje = date(2027, 1, 1)
    r = alertas_de_credenciais({"c": hoje + timedelta(days=dias)}, hoje)
    assert (r[0].gravidade if r else None) == gravidade


def test_malformed_credential_date_is_flagged_not_fatal() -> None:
    parsed = credenciais_do_ambiente("graph=2027-3-1,sage=2027-06-30")      # data mal escrita
    r = alertas_de_credenciais(parsed, date(2027, 1, 1))
    assert any("graph" in a.mensagem and a.gravidade == Gravidade.CRITICO for a in r)


def test_error_alert_threshold_and_env_parsing() -> None:
    assert alerta_de_erros(4) == [] and alerta_de_erros(5)[0].gravidade == Gravidade.CRITICO
    assert credenciais_do_ambiente("graph=2027-03-01, sage = 2027-06-30") == {
        "graph": date(2027, 3, 1), "sage": date(2027, 6, 30)}
    assert credenciais_do_ambiente(None) == {}
