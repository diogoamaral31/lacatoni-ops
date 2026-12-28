"""PE-117 (envio periódico), PE-501 (canal na app), PE-303 (ecrã de triagem), PE-305 (ecrã de CSV),
PE-118 (painel) e tamanhos por molde, pela API e pelo worker."""
from __future__ import annotations

import base64
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from lacatoni_ops.catalogo import ArtigoSage, adicionar_valor, importar_artigos
from lacatoni_ops.comercial import (
    adicionar_contacto,
    criar_proposta,
    criar_versao,
    emitir_evento,
)
from lacatoni_ops.comunicacao import (
    CanalInApp,
    CanalIndisponivel,
    CanalInternoFake,
    CanalPorPreferencia,
    Notificacao,
    definir_preferencia,
    enviar_pendentes,
    ler_inbox,
    preferencia_de,
    projetar_notificacoes,
)
from lacatoni_ops.ingestao import FonteFalsa, adicionar_caixa, email_falso, ingerir_caixa
from lacatoni_ops.platform.authz import Papel, Utilizador
from lacatoni_ops.platform.storage import ArmazemLocal, SemAntivirus
from lacatoni_ops.web import criar_app
from lacatoni_ops.worker import ciclo
from tests.conftest import TEST_URL
from tests.helpers import novo_cliente, novo_utilizador

pytestmark = pytest.mark.db


@pytest.fixture
def api(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    monkeypatch.setenv("LACATONI_DATABASE_URL", str(TEST_URL))
    monkeypatch.setenv("LACATONI_DEV_LOGIN", "1")
    monkeypatch.setenv("LACATONI_STORAGE_DIR", str(tmp_path))
    return TestClient(criar_app())


@pytest.fixture
def outra_ligacao(conn: psycopg.Connection) -> Iterator[psycopg.Connection]:
    with psycopg.connect(str(TEST_URL), autocommit=True) as c:
        yield c


def armazem(tmp_path: Path) -> ArmazemLocal:
    return ArmazemLocal(tmp_path, antivirus=SemAntivirus(), segredo=b"s" * 32)


def h(u: Utilizador) -> dict[str, str]:
    return {"X-Utilizador": str(u.id)}


def b64(texto: str) -> str:
    return base64.b64encode(texto.encode()).decode()


def evento_de_maquete(conn: psycopg.Connection, comercial: Utilizador, chave: str = "1") -> None:
    pid = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=comercial).id
    emitir_evento(conn, tipo="maquete_entregue", chave=chave, proposta_id=pid)
    projetar_notificacoes(conn)


# ------------------------------------------------------------------ PE-501
def test_inapp_channel_honours_the_contract(conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.DESIGN)
    canal = CanalInApp(conn)
    n = Notificacao("evt:1", "papel:design", "a", "b")
    canal.notificar(n)
    canal.notificar(n)
    assert [x.assunto for x in ler_inbox(conn, ana.id)] == ["a"]
    fechada = psycopg.connect(str(TEST_URL), autocommit=True)
    fechada.close()
    with pytest.raises(CanalIndisponivel):
        CanalInApp(fechada).notificar(n)


def test_role_fans_out_and_nobody_to_tell_is_a_failure(conn: psycopg.Connection) -> None:
    a, b = novo_utilizador(conn, Papel.DESIGN), novo_utilizador(conn, Papel.DESIGN)
    CanalInApp(conn).notificar(Notificacao("evt:1", "papel:design", "a", "b"))
    assert ler_inbox(conn, a.id) and ler_inbox(conn, b.id)
    with pytest.raises(CanalIndisponivel):
        CanalInApp(conn).notificar(Notificacao("evt:2", "papel:validador_sku", "a", "b"))


def test_preference_chooses_the_channel_per_person(conn: psycopg.Connection) -> None:
    a, b = novo_utilizador(conn, Papel.DESIGN), novo_utilizador(conn, Papel.DESIGN)
    assert preferencia_de(conn, a.id) == "app"
    definir_preferencia(conn, a.id, "email")
    email = CanalInternoFake()
    CanalPorPreferencia(conn, email=email).notificar(Notificacao("evt:1", "papel:design", "a", "b"))
    assert [n.destinatario for n in email.recebidas.values()] == [f"utilizador:{a.id}"]
    assert not ler_inbox(conn, a.id) and ler_inbox(conn, b.id)
    CanalPorPreferencia(conn, email=None).notificar(Notificacao("evt:2", "papel:design", "c", "d"))
    assert [x.assunto for x in ler_inbox(conn, a.id)] == ["c"]      # sem adaptador de email: fica na app
    with pytest.raises(ValueError):
        definir_preferencia(conn, a.id, "pombo")


# ------------------------------------------------------------------ PE-117
def test_retries_wait_longer_each_time(conn: psycopg.Connection) -> None:
    evento_de_maquete(conn, novo_utilizador(conn, Papel.COMERCIAL))
    canal = CanalInternoFake()
    canal.disponivel = False
    minuto = timedelta(minutes=1)
    assert enviar_pendentes(conn, canal, espera=minuto) == (0, 1)
    assert enviar_pendentes(conn, canal, espera=minuto) == (0, 0)
    conn.execute("UPDATE notificacao SET proxima_tentativa_em = now()")
    assert enviar_pendentes(conn, canal, espera=minuto) == (0, 1)
    row = conn.execute("SELECT proxima_tentativa_em > now() + interval '90 seconds' FROM notificacao").fetchone()
    assert row and row[0]


def test_worker_cycle_delivers_and_ingests(conn: psycopg.Connection, tmp_path: Path) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    evento_de_maquete(conn, ana)
    adicionar_caixa(conn, endereco="comercial@lacatoni.pt", tipo="PARTILHADA")
    fonte = FonteFalsa()
    fonte.entregar("comercial@lacatoni.pt", "INBOX", email_falso(mid="<a@x>", corpo="olá"))
    r = ciclo(conn, canal=CanalInApp(conn), armazem=armazem(tmp_path), fonte=fonte)
    assert r and r.ingeridas == 1 and r.enviadas == 1 and not r.erros
    assert ler_inbox(conn, ana.id)


def test_one_failing_step_does_not_stop_the_others(conn: psycopg.Connection, tmp_path: Path) -> None:
    ana = novo_utilizador(conn, Papel.COMERCIAL)
    evento_de_maquete(conn, ana)

    class Avariada(FonteFalsa):
        def ler(self, *a: object, **kw: object):  # type: ignore[no-untyped-def,override]
            raise RuntimeError("fonte partida")

    adicionar_caixa(conn, endereco="comercial@lacatoni.pt", tipo="PARTILHADA")
    r = ciclo(conn, canal=CanalInApp(conn), armazem=armazem(tmp_path), fonte=Avariada())
    assert r and r.enviadas == 1 and r.erros


def test_two_workers_do_not_run_at_the_same_time(conn: psycopg.Connection, outra_ligacao: psycopg.Connection,
                                                 tmp_path: Path) -> None:
    outra_ligacao.execute("SELECT pg_advisory_lock(117)")
    assert ciclo(conn, canal=CanalInApp(conn), armazem=armazem(tmp_path)) is None
    outra_ligacao.execute("SELECT pg_advisory_unlock(117)")
    assert ciclo(conn, canal=CanalInApp(conn), armazem=armazem(tmp_path)) is not None


def test_inbox_is_private(api: TestClient, conn: psycopg.Connection) -> None:
    a, b = novo_utilizador(conn, Papel.DESIGN), novo_utilizador(conn, Papel.COMERCIAL)
    CanalInApp(conn).notificar(Notificacao("evt:1", "papel:design", "Maquete pedida", "corpo"))
    [item] = api.get("/api/inbox", headers=h(a)).json()
    assert item["assunto"] == "Maquete pedida" and item["lida"] is False
    assert api.get("/api/inbox", headers=h(b)).json() == []
    assert api.post(f"/api/inbox/{item['id']}/lida", headers=h(b)).status_code == 404
    assert api.post(f"/api/inbox/{item['id']}/lida", headers=h(a)).status_code == 200
    assert api.get("/api/inbox", headers=h(a)).json()[0]["lida"] is True
    assert api.put("/api/preferencias", headers=h(a), json={"canal": "email"}).status_code == 200
    assert api.get("/api/preferencias", headers=h(a)).json() == {"canal": "email", "email_disponivel": False}
    assert api.put("/api/preferencias", headers=h(a), json={"canal": "x"}).status_code == 422


# ------------------------------------------------------------------ PE-303
def correio(conn: psycopg.Connection, tmp_path: Path, fonte: FonteFalsa, caixa: int, endereco: str,
            **kw: object) -> None:
    fonte.entregar(endereco, "INBOX", email_falso(**kw))  # type: ignore[arg-type]
    ingerir_caixa(conn, caixa, fonte=fonte, armazem=armazem(tmp_path))


def test_triage_over_http(api: TestClient, conn: psycopg.Connection, tmp_path: Path) -> None:
    ana, des = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.DESIGN)
    cli = novo_cliente(conn)
    adicionar_contacto(conn, cliente_id=cli, nome="Rui", email="rui@clube.pt", pode_aprovar=True)
    caixa = adicionar_caixa(conn, endereco="comercial@lacatoni.pt", tipo="PARTILHADA")
    fonte = FonteFalsa()
    for i in range(3):
        correio(conn, tmp_path, fonte, caixa, "comercial@lacatoni.pt", mid=f"<t{i}@x>", de="rui@clube.pt",
                assunto=f"Pedido {i}", corpo="Queremos polos")
    assert api.get("/api/triagem", headers=h(des)).status_code == 403
    itens = api.get("/api/triagem", headers=h(ana)).json()
    assert len(itens) == 3 and itens[0]["clientes_sugeridos"] == [{"id": cli, "nome": "Clube Teste"}]
    a, b, c = (x["id"] for x in itens)
    r = api.post(f"/api/triagem/{a}/proposta", headers=h(ana), json={"cliente_id": cli})
    assert r.status_code == 201
    pid = r.json()["proposta_id"]
    assert api.post(f"/api/triagem/{b}/associar", headers=h(ana), json={"proposta_id": pid}).status_code == 200
    assert api.post(f"/api/triagem/{c}/descartar", headers=h(ana), json={"motivo": " "}).status_code == 422
    assert api.post(f"/api/triagem/{c}/descartar", headers=h(ana), json={"motivo": "spam"}).status_code == 200
    assert api.get("/api/triagem", headers=h(ana)).json() == []
    assert api.post(f"/api/triagem/{c}/recuperar", headers=h(ana)).status_code == 200
    assert [x["id"] for x in api.get("/api/triagem", headers=h(ana)).json()] == [c]
    assert len(api.get("/api/triagem", headers=h(ana), params={"estado": "associada"}).json()) == 2


def test_personal_mailbox_is_invisible_to_others(api: TestClient, conn: psycopg.Connection, tmp_path: Path) -> None:
    ana, rui = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.COMERCIAL)
    caixa = adicionar_caixa(conn, endereco="ana@lacatoni.pt", tipo="PESSOAL", dono_id=ana.id)
    correio(conn, tmp_path, FonteFalsa(), caixa, "ana@lacatoni.pt", mid="<p@x>", corpo="privado")
    [item] = api.get("/api/triagem", headers=h(ana)).json()
    assert api.get("/api/triagem", headers=h(rui)).json() == []
    assert api.post(f"/api/triagem/{item['id']}/descartar", headers=h(rui), json={"motivo": "x"}).status_code == 404


# ------------------------------------------------------------------ PE-305
CSV = ("artigo;cor;tamanho;quantidade;nome;numero\n"
       "Polo;AZBR;M;1;Rui;7\n"
       "Polo;AZBR;MM;1;Ana;9\n"
       "Polo;AZBR;MM;3;;\n"
       "Polo;;L;2;;\n")


class Cenario:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn
        for cat, cod, nome in (("cor", "AZ", "Azul"), ("cor", "BR", "Branco"), ("cor", "PR", "Preto"),
                               ("molde", "012", "Polo")):
            adicionar_valor(conn, cat, cod, nome)
        adicionar_valor(conn, "tamanho", "MM", "M", ordem=1)
        adicionar_valor(conn, "tamanho", "LL", "L", ordem=2)
        importar_artigos(conn, [ArtigoSage("26LC012COAZBRMM", "PACAB"), ArtigoSage("26LC012COAZBRLL", "PACAB")])
        self.ana = novo_utilizador(conn, Papel.COMERCIAL)
        self.pid = criar_proposta(conn, cliente_id=novo_cliente(conn), comercial=self.ana).id
        self.vid = criar_versao(conn, proposta_id=self.pid, autor=self.ana)

    def revisao(self, api: TestClient) -> str:
        return str(api.get(f"/api/propostas/{self.pid}", headers=h(self.ana)).json()["revisao"])

    def linhas(self) -> list[tuple[str, str, int, int]]:
        return [(r[0], r[1], r[2], r[3]) for r in self.conn.execute(
            "SELECT s.codigo, l.tamanho, l.qtd, (SELECT count(*) FROM personalizacao p WHERE p.linha_id = l.id)"
            " FROM proposta_linha l JOIN sku s ON s.id = l.sku_id WHERE l.versao_id = %s ORDER BY s.codigo, l.qtd",
            (self.vid,))]

    def importar(self, api: TestClient, csv: str = CSV, **extra: object):  # type: ignore[no-untyped-def]
        corpo = {"conteudo_base64": b64(csv), "sku_codigo": "26LC012COAZBRMM", "cor_padrao": "AZBR",
                 "revisao": self.revisao(api), **extra}
        return api.post(f"/api/versoes/{self.vid}/csv/importar", headers=h(self.ana), json=corpo)


def test_csv_preview_groups_and_imports_one_line_per_variant(api: TestClient, conn: psycopg.Connection) -> None:
    c = Cenario(conn)
    pv = api.post(f"/api/versoes/{c.vid}/csv/pre-visualizar", headers=h(c.ana),
                  json={"conteudo_base64": b64(CSV), "cor_padrao": "AZBR"}).json()
    assert pv["reconhecido"] and pv["erros"] == [] and pv["artigos"] == ["Polo"] and pv["unidades"] == 7
    assert [(g["tamanho"], g["qtd"], len(g["personalizacoes"])) for g in pv["grupos"]] == [
        ("MM", 2, 4), ("MM", 3, 0), ("LL", 2, 0)]
    assert c.linhas() == []                                    # pré-visualizar não grava
    r = c.importar(api)
    assert r.status_code == 201 and r.json()["linhas"] == 3 and r.json()["unidades"] == 7
    assert c.linhas() == [("26LC012COAZBRLL", "LL", 2, 0), ("26LC012COAZBRMM", "MM", 2, 4),
                          ("26LC012COAZBRMM", "MM", 3, 0)]
    assert c.importar(api).status_code == 422                  # outra vez duplicaria as linhas
    assert len(c.linhas()) == 3


def test_csv_import_is_all_or_nothing(api: TestClient, conn: psycopg.Connection) -> None:
    c = Cenario(conn)
    r = c.importar(api, "cor;tamanho;quantidade\nAZBR;MM;1\nPRBR;LL;2\n")
    assert r.status_code == 422 and "PRBR" in r.json()["erro"] and c.linhas() == []
    r = c.importar(api, "tamanho;quantidade\nMM;abc\nLL;2\n")
    assert r.status_code == 422 and "linha 2" in r.json()["erro"] and c.linhas() == []
    r = c.importar(api, "artigo;tamanho;quantidade\nPolo;MM;1\nCalção;LL;2\n")
    assert r.status_code == 422 and "artigo" in r.json()["erro"]
    r = c.importar(api, "artigo;tamanho;quantidade\nPolo;MM;1\nCalção;LL;2\n", artigo="Polo")
    assert r.status_code == 201 and c.linhas() == [("26LC012COAZBRMM", "MM", 1, 0)]


def test_csv_names_of_colours_are_asked_not_guessed(api: TestClient, conn: psycopg.Connection) -> None:
    c = Cenario(conn)
    csv = "cor;tamanho;quantidade\nAzul e branco;M;1\n"
    pv = api.post(f"/api/versoes/{c.vid}/csv/pre-visualizar", headers=h(c.ana),
                  json={"conteudo_base64": b64(csv)}).json()
    assert pv["cores_por_resolver"] == ["Azul e branco"]
    assert c.importar(api, csv).status_code == 422
    assert c.importar(api, csv, cores={"Azul e branco": "AZBR"}).status_code == 201


def test_csv_unknown_header_is_mapped_once_per_customer(api: TestClient, conn: psycopg.Connection) -> None:
    c = Cenario(conn)
    csv = "medida;pecas\nMM;4\n"
    url = f"/api/versoes/{c.vid}/csv"
    pv = api.post(f"{url}/pre-visualizar", headers=h(c.ana), json={"conteudo_base64": b64(csv)}).json()
    assert pv["reconhecido"] is False and pv["cabecalho"] == ["medida", "pecas"]
    r = api.post(f"{url}/mapeamento", headers=h(c.ana),
                 json={"cabecalho": pv["cabecalho"], "colunas": {"tamanho": "medida", "quantidade": "pecas"}})
    assert r.status_code == 200
    assert c.importar(api, csv).status_code == 201 and c.linhas() == [("26LC012COAZBRMM", "MM", 4, 0)]


def test_csv_import_respects_revision_owner_and_mould(api: TestClient, conn: psycopg.Connection) -> None:
    c = Cenario(conn)
    assert c.importar(api, revisao="antiga").status_code == 409
    rui = novo_utilizador(conn, Papel.COMERCIAL)
    r = api.post(f"/api/versoes/{c.vid}/csv/importar", headers=h(rui), json={
        "conteudo_base64": b64(CSV), "sku_codigo": "26LC012COAZBRMM", "revisao": c.revisao(api)})
    assert r.status_code == 404
    admin = novo_utilizador(conn, Papel.ADMINISTRACAO)
    assert api.put("/api/moldes/012/tamanhos", headers=h(c.ana), json={"tamanhos": ["MM"]}).status_code == 403
    assert api.put("/api/moldes/012/tamanhos", headers=h(admin), json={"tamanhos": ["MM"]}).status_code == 200
    assert api.get("/api/moldes/012/tamanhos", headers=h(admin)).json() == {"tamanhos": ["MM"]}
    r = c.importar(api)
    assert r.status_code == 422 and "molde" in r.json()["erro"] and c.linhas() == []


# ------------------------------------------------------------------ PE-118 e alertas
def test_panel_has_association_and_cost_indicators(api: TestClient, conn: psycopg.Connection) -> None:
    ana = novo_utilizador(conn, Papel.PLANEAMENTO)
    conn.execute("INSERT INTO llm_uso (finalidade, mensagem_ref, modelo, tokens_entrada, tokens_saida, custo_eur)"
                 " VALUES ('producao', '<a>', 'm', 1, 1, 0.02), ('producao', '<b>', 'm', 1, 1, 0.04),"
                 " ('avaliacao', '<c>', 'm', 1, 1, 9)")
    ks = {k["id"]: k for k in api.get("/api/kpis", headers=h(ana)).json()}
    assert ks["KI8"]["unidade"] == "€" and ks["KI8"]["n"] == 2
    assert Decimal(str(ks["KI8"]["extra"]["eur_por_email"])) == Decimal("0.03")
    assert ks["KI7"]["unidade"] == "%" and ks["KI7"]["n"] == 0 and ks["KI7"]["amostra_suficiente"] is False
    assert ks["KN2"]["unidade"] == "h"
    faltam = {x["id"]: x["motivo"] for x in api.get("/api/kpis/por-medir", headers=h(ana)).json()}
    assert {"KN1", "KN6", "KI1", "KI3", "KI9"} <= set(faltam) and all(faltam.values())


def test_only_admin_sets_a_baseline(api: TestClient, conn: psycopg.Connection) -> None:
    ana, admin = novo_utilizador(conn, Papel.COMERCIAL), novo_utilizador(conn, Papel.ADMINISTRACAO)
    corpo = {"valor": 12.5, "nota": "medido em novembro"}
    assert api.post("/api/kpis/KN7/baseline", headers=h(ana), json=corpo).status_code == 403
    assert api.post("/api/kpis/KN7/baseline", headers=h(admin), json=corpo).status_code == 201
    assert api.post("/api/kpis/XX/baseline", headers=h(admin), json=corpo).status_code == 422
    sem = {"valor": None, "nota": "não há registos"}
    assert api.post("/api/kpis/KN2/baseline", headers=h(admin), json=sem).status_code == 201
    ks = {k["id"]: k for k in api.get("/api/kpis", headers=h(admin)).json()}
    assert ks["KN7"]["baseline"] == 12.5 and ks["KN2"]["baseline_definida"] and ks["KN2"]["baseline"] is None


def test_alerts_for_budget_ingestion_and_stuck_notifications(api: TestClient, conn: psycopg.Connection) -> None:
    admin = novo_utilizador(conn, Papel.ADMINISTRACAO)
    codigos = lambda: {a["codigo"] for a in api.get("/api/alertas", headers=h(admin)).json()}  # noqa: E731
    assert codigos() == set()
    conn.execute("INSERT INTO llm_uso (finalidade, mensagem_ref, modelo, tokens_entrada, tokens_saida, custo_eur)"
                 " VALUES ('producao', '<a>', 'm', 1, 1, 1.60)")
    caixa = adicionar_caixa(conn, endereco="c@lacatoni.pt", tipo="PARTILHADA")
    conn.execute("UPDATE caixa_pasta SET erro = 'sem acesso' WHERE caixa_id = %s AND pasta = 'INBOX'", (caixa,))
    conn.execute("INSERT INTO notificacao (chave, tipo, destinatario_papel, assunto, corpo, proxima_tentativa_em)"
                 " VALUES ('x', 'maquete_pedida', 'design', 'a', 'b', now() - interval '1 hour')")
    conn.execute("UPDATE notificacao SET criada_em = now() - interval '1 hour'")
    assert {"orcamento_llm", "erro_de_ingestao", "notificacoes_por_enviar"} <= codigos()
