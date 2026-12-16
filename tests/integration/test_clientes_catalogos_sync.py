"""PE-101 / PE-102 / PE-122 (base de dados)."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from lacatoni_ops.catalogo import (
    ArtigoSage,
    adicionar_valor,
    analisar,
    carregar_de_analise,
    codigo_existe_no_sage,
    definir_ativo,
    importar_artigos,
    segmentos_em_falta,
    skus_da_app_sem_artigo_sage,
    taxa_decomposicao,
)
from lacatoni_ops.comercial import (
    ClienteSage,
    adicionar_contacto,
    adicionar_dominio,
    cliente_sem_codigo_sage,
    clientes_sem_codigo_sage,
    contacto_pode_aprovar,
    importar_clientes,
    sugerir_clientes_por_email,
)
from lacatoni_ops.sage import (
    SageError,
    atraso_minutos,
    desatualizado,
    sincronizar_artigos,
    sincronizar_clientes,
)
from lacatoni_ops.sage.__main__ import correr
from tests.conftest import TEST_URL
from tests.helpers import novo_cliente, novo_sku

pytestmark = pytest.mark.db
T0 = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


# ------------------------------------------------------------------ PE-101
def test_client_import_is_idempotent_and_never_deletes(conn: psycopg.Connection) -> None:
    r = importar_clientes(conn, [ClienteSage("C1", "Clube A"), ClienteSage("C2", "Clube B")])
    assert (r.criados, r.atualizados, r.desativados) == (2, 0, 0)
    assert importar_clientes(conn, [ClienteSage("C1", "Clube A"), ClienteSage("C2", "Clube B")]) \
        == type(r)(0, 0, 0, 0)
    r2 = importar_clientes(conn, [ClienteSage("C1", "Clube A (novo nome)")])
    assert (r2.atualizados, r2.desativados) == (1, 1)
    assert conn.execute("SELECT ativo FROM cliente WHERE codigo_sage = 'C2'").fetchone() == (False,)
    r3 = importar_clientes(conn, [ClienteSage("C1", "Clube A (novo nome)"), ClienteSage("C2", "Clube B")])
    assert r3.reativados == 1
    assert conn.execute("SELECT count(*) FROM cliente").fetchone() == (2,)


def test_empty_sage_read_does_not_deactivate_anyone(conn: psycopg.Connection) -> None:
    importar_clientes(conn, [ClienteSage("C1", "A")])
    with pytest.raises(ValueError, match="vazia"):
        importar_clientes(conn, [])
    assert conn.execute("SELECT ativo FROM cliente").fetchone() == (True,)


def test_manual_clients_without_sage_code_are_untouched_and_flagged(conn: psycopg.Connection) -> None:
    manual = novo_cliente(conn)
    importar_clientes(conn, [ClienteSage("C1", "A")])
    assert cliente_sem_codigo_sage(conn, manual) is True
    assert clientes_sem_codigo_sage(conn) == [manual]
    assert conn.execute("SELECT ativo FROM cliente WHERE id = %s", (manual,)).fetchone() == (True,)
    with pytest.raises(LookupError):
        cliente_sem_codigo_sage(conn, 99999)


def test_contacts_roles_and_approval_flag(conn: psycopg.Connection) -> None:
    c = novo_cliente(conn)
    adicionar_contacto(conn, cliente_id=c, nome="Ana", email=" Ana@Clube.PT ", papel="aprovador",
                       pode_aprovar=True)
    adicionar_contacto(conn, cliente_id=c, nome="Rui", email="rui@clube.pt")
    assert contacto_pode_aprovar(conn, c, "ana@clube.pt") is True
    assert contacto_pode_aprovar(conn, c, "rui@clube.pt") is False
    assert contacto_pode_aprovar(conn, c, "desconhecido@x.pt") is False
    with pytest.raises(psycopg.errors.UniqueViolation):
        adicionar_contacto(conn, cliente_id=c, nome="Ana2", email="ana@clube.pt")
    with pytest.raises(ValueError):
        adicionar_contacto(conn, cliente_id=c, nome="X", email="x@y.pt", papel="chefe")
    with pytest.raises(psycopg.errors.CheckViolation):
        adicionar_contacto(conn, cliente_id=c, nome="X", email="sem-arroba")


def test_sender_only_suggests_by_contact_then_domain(conn: psycopg.Connection) -> None:
    a, b = novo_cliente(conn), novo_cliente(conn)
    adicionar_contacto(conn, cliente_id=a, nome="Ana", email="ana@clube.pt")
    adicionar_dominio(conn, cliente_id=a, dominio="@Clube.pt")
    adicionar_dominio(conn, cliente_id=b, dominio="clube.pt")  # domínio partilhado: 2 sugestões
    assert sugerir_clientes_por_email(conn, "ana@clube.pt") == [a, b]
    assert sugerir_clientes_por_email(conn, "outro@clube.pt") == [a, b]
    assert sugerir_clientes_por_email(conn, "alguem@outro.pt") == []
    assert sugerir_clientes_por_email(conn, "invalido") == []
    with pytest.raises(ValueError, match="genérico"):
        adicionar_dominio(conn, cliente_id=a, dominio="gmail.com")
    adicionar_contacto(conn, cliente_id=a, nome="Gm", email="ana.clube@gmail.com")
    assert sugerir_clientes_por_email(conn, "ana.clube@gmail.com") == [a]   # contacto exato
    assert sugerir_clientes_por_email(conn, "qualquer@gmail.com") == []     # domínio genérico
    conn.execute("UPDATE cliente SET ativo = false WHERE id = %s", (a,))
    assert sugerir_clientes_por_email(conn, "outro@clube.pt") == [b]


# ------------------------------------------------------------------ PE-102
def test_catalog_constraints(conn: psycopg.Connection) -> None:
    adicionar_valor(conn, "molde", "012", "Camisola")
    adicionar_valor(conn, "malha", "CO", "Corte", processo_padrao="corte")
    adicionar_valor(conn, "cor", "AZ", "Azul")
    adicionar_valor(conn, "tamanho", "XL", "XL", ordem=7)
    adicionar_valor(conn, "prefixo", "LC", "Lacatoni")
    for cat, codigo, extra in [("molde", "12", {}), ("molde", "0123", {}), ("malha", "c", {}),
                               ("cor", "AZB", {}), ("tamanho", "X", {"ordem": 9}),
                               ("prefixo", "lc", {})]:
        with pytest.raises(psycopg.errors.CheckViolation):
            adicionar_valor(conn, cat, codigo, "x", **extra)  # type: ignore[arg-type]
    with pytest.raises(psycopg.errors.UniqueViolation):
        adicionar_valor(conn, "molde", "012", "outro")
    with pytest.raises(psycopg.errors.UniqueViolation):  # ordem única
        adicionar_valor(conn, "tamanho", "LL", "LL", ordem=7)
    with pytest.raises(ValueError):
        adicionar_valor(conn, "tamanho", "MM", "MM")
    with pytest.raises(ValueError, match="processo"):
        adicionar_valor(conn, "malha", "EO", "x", processo_padrao="magia")
    with pytest.raises(ValueError, match="desconhecido"):
        adicionar_valor(conn, "users; DROP TABLE cliente", "AA", "x")
    assert conn.execute("SELECT processo_padrao FROM malha WHERE codigo='CO'").fetchone() == ("corte",)


def test_catalog_values_are_deactivated_never_deleted(conn: psycopg.Connection) -> None:
    adicionar_valor(conn, "cor", "AZ", "Azul")
    with pytest.raises(psycopg.errors.RaiseException, match="desative"):
        conn.execute("DELETE FROM cor WHERE codigo = 'AZ'")
    definir_ativo(conn, "cor", "AZ", False)
    assert conn.execute("SELECT ativo FROM cor").fetchone() == (False,)
    with pytest.raises(LookupError):
        definir_ativo(conn, "cor", "ZZ", False)


def _catalogos_basicos(conn: psycopg.Connection) -> None:
    for cat, codigo, extra in [("prefixo", "LC", {}), ("molde", "012", {}), ("malha", "CO", {}),
                               ("cor", "AZ", {}), ("cor", "BR", {}), ("tamanho", "XL", {"ordem": 1})]:
        adicionar_valor(conn, cat, codigo, codigo, **extra)  # type: ignore[arg-type]


def test_decomposition_against_catalogs(conn: psycopg.Connection) -> None:
    _catalogos_basicos(conn)
    assert segmentos_em_falta(conn, "26LC012COAZBRXL") == []
    assert segmentos_em_falta(conn, "26MT012COAZBRXL") == ["prefixo"]
    assert segmentos_em_falta(conn, "26LC999EOAZVMXL") == ["molde", "malha", "cor"]
    assert segmentos_em_falta(conn, "curto") == ["forma"]
    definir_ativo(conn, "cor", "BR", False)  # inativo deixa de decompor
    assert segmentos_em_falta(conn, "26LC012COAZBRXL") == ["cor"]
    assert taxa_decomposicao(conn, ["26LC012COAZBRXL", "26LC012COAZAZXL", "curto"]) == pytest.approx(100 / 3)
    assert taxa_decomposicao(conn, []) == 0.0


def test_load_catalogs_from_reviewed_analysis_is_idempotent(conn: psycopg.Connection) -> None:
    a = analisar(["26LC012COAZBRXL", "26LC012COAZBR2X", "26MT126EOVMBR00"])
    freq = {k: dict(v) for k, v in a.frequencias.items()}
    criados = carregar_de_analise(conn, freq, nomes={("malha", "CO"): "Corte"})
    assert criados == {"prefixo": 2, "molde": 2, "malha": 2, "cor": 3, "tamanho": 3}
    assert carregar_de_analise(conn, freq) == {"prefixo": 0, "molde": 0, "malha": 0, "cor": 0, "tamanho": 0}
    assert taxa_decomposicao(conn, ["26LC012COAZBRXL", "26MT126EOVMBR00", "26LC012COAZBRL0"]) == pytest.approx(200 / 3)  # L0 não está no catálogo


# ------------------------------------------------------------------ PE-122
class LeitorFalso:
    def __init__(self, artigos: list[ArtigoSage], clientes: list[ClienteSage]) -> None:
        self._a, self._c = artigos, clientes

    def artigos(self) -> list[ArtigoSage]:
        return self._a

    def clientes(self) -> list[ClienteSage]:
        return self._c


def test_article_mirror_idempotent_and_deactivates_missing(conn: psycopg.Connection) -> None:
    assert importar_artigos(conn, [ArtigoSage("A1", "PACAB"), ArtigoSage("A2", "MERC")]) == (2, 0)
    assert importar_artigos(conn, [ArtigoSage("A1", "PACAB"), ArtigoSage("A2", "MERC")]) == (0, 0)
    assert importar_artigos(conn, [ArtigoSage("A1", "MERC")]) == (0, 1)
    assert codigo_existe_no_sage(conn, "A1") and not codigo_existe_no_sage(conn, "A2")
    assert not codigo_existe_no_sage(conn, "NAO")
    with pytest.raises(ValueError, match="vazia"):
        importar_artigos(conn, [])


def test_app_skus_missing_in_sage_are_flagged(conn: psycopg.Connection) -> None:
    sku = novo_sku(conn)
    codigo = conn.execute("SELECT codigo FROM sku WHERE id = %s", (sku,)).fetchone()
    assert codigo
    assert skus_da_app_sem_artigo_sage(conn) == [codigo[0]]
    importar_artigos(conn, [ArtigoSage(codigo[0], "PACAB")])
    assert skus_da_app_sem_artigo_sage(conn) == []


def test_sync_records_runs_and_staleness_within_15_minutes(conn: psycopg.Connection) -> None:
    leitor = LeitorFalso([ArtigoSage("A1", "PACAB")], [ClienteSage("C1", "Clube")])
    assert desatualizado(conn, "artigos", T0)           # nunca correu
    assert atraso_minutos(conn, "artigos", T0) is None
    sincronizar_artigos(conn, leitor, T0)
    sincronizar_clientes(conn, leitor, T0)
    assert atraso_minutos(conn, "artigos", T0 + timedelta(minutes=10)) == pytest.approx(10)
    assert not desatualizado(conn, "artigos", T0 + timedelta(minutes=15))
    assert desatualizado(conn, "artigos", T0 + timedelta(minutes=16))
    assert conn.execute("SELECT lidos, criados, desativados FROM sage_sync WHERE tipo='artigos'").fetchone() \
        == (1, 1, 0)
    sincronizar_artigos(conn, leitor, T0 + timedelta(minutes=15))  # segunda execução: nada novo
    assert conn.execute("SELECT criados FROM sage_sync WHERE tipo='artigos' ORDER BY id DESC").fetchone() == (0,)


def test_failed_sync_is_recorded_and_does_not_refresh_staleness(conn: psycopg.Connection) -> None:
    sincronizar_artigos(conn, LeitorFalso([ArtigoSage("A1", "PACAB")], []), T0)

    class Quebrado(LeitorFalso):
        def artigos(self) -> list[ArtigoSage]:
            raise RuntimeError("rede em baixo")

    with pytest.raises(RuntimeError):
        sincronizar_artigos(conn, Quebrado([], []), T0 + timedelta(minutes=20))
    assert conn.execute("SELECT erro FROM sage_sync WHERE erro IS NOT NULL").fetchone() == ("rede em baixo",)
    assert desatualizado(conn, "artigos", T0 + timedelta(minutes=20))


# ------------------------------------------------------------- comando de sincronização
class _LeitorFixo:
    def artigos(self) -> list[ArtigoSage]:
        return [ArtigoSage("ART-CLI", "PACAB")]

    def clientes(self) -> list[ClienteSage]:
        return [ClienteSage("90001", "Clube do Comando")]


def test_dry_run_reads_sage_and_writes_nothing(monkeypatch: pytest.MonkeyPatch,
                                                capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("LACATONI_DATABASE_URL", raising=False)
    assert correr(["--dry-run"], leitor=_LeitorFixo()) == 0
    saida = capsys.readouterr().out
    assert "artigos: 1" in saida and "clientes: 1" in saida


def test_sync_command_writes_articles_and_customers(conn: psycopg.Connection,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    assert correr([], leitor=_LeitorFixo()) == 0
    assert conn.execute("SELECT count(*) FROM artigo_sage WHERE codigo = 'ART-CLI'").fetchone() == (1,)
    assert conn.execute("SELECT nome FROM cliente WHERE codigo_sage = '90001'").fetchone() == ("Clube do Comando",)
    assert conn.execute("SELECT count(*) FROM sage_sync WHERE concluida_em IS NOT NULL").fetchone() == (2,)


def test_sync_command_reports_a_sage_failure(capsys: pytest.CaptureFixture[str]) -> None:
    class Partido(_LeitorFixo):
        def artigos(self) -> list[ArtigoSage]:
            raise SageError("não foi possível ligar ao Sage (OperationalError)")

    assert correr(["--dry-run"], leitor=Partido()) == 1
    assert "não foi possível ligar" in capsys.readouterr().err
