"""PE-301 a PE-304 e PE-315: ingestão com uma caixa falsa, correlação, triagem, pré-filtro e
autenticação do remetente."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from lacatoni_ops.comercial import (
    adicionar_contacto,
    adicionar_dominio,
    adicionar_linha,
    criar_proposta,
    criar_versao,
    enviar_versao,
)
from lacatoni_ops.comunicacao import CanalPorPreferencia
from lacatoni_ops.ingestao import (
    FonteFalsa,
    adicionar_caixa,
    associar,
    criar_proposta_de_mensagem,
    descartar,
    email_falso,
    ingerir_caixa,
    ingerir_todas,
    listar_triagem,
    recuperar,
)
from lacatoni_ops.platform.authz import Papel, Recusado, Utilizador
from lacatoni_ops.platform.storage import ArmazemLocal, SemAntivirus
from lacatoni_ops.worker.ciclo import ciclo
from tests.helpers import novo_cliente, novo_sku, novo_utilizador

pytestmark = pytest.mark.db


class Cenario:
    def __init__(self, conn: psycopg.Connection, tmp: Path) -> None:
        self.conn = conn
        self.armazem = ArmazemLocal(tmp, antivirus=SemAntivirus(), segredo=b"s" * 32)
        self.ana = novo_utilizador(conn, Papel.COMERCIAL)
        self.rui = novo_utilizador(conn, Papel.COMERCIAL)
        self.cliente = novo_cliente(conn)
        adicionar_contacto(conn, cliente_id=self.cliente, nome="Carla", email="carla@clube.pt", pode_aprovar=True)
        adicionar_dominio(conn, cliente_id=self.cliente, dominio="clube.pt")
        self.caixa = adicionar_caixa(conn, endereco="comercial@lacatoni.pt", tipo="PARTILHADA")
        self.fonte = FonteFalsa()

    def proposta(self, dono: Utilizador | None = None, envio: str = "<v1@lacatoni>") -> tuple[int, str, int]:
        dono = dono or self.ana
        ref = criar_proposta(self.conn, cliente_id=self.cliente, comercial=dono)
        vid = criar_versao(self.conn, proposta_id=ref.id, autor=dono)
        adicionar_linha(self.conn, versao_id=vid, linha_key="k1", cor="AZBR", tamanho="MM", qtd=10,
                        preco_unit=Decimal(9), sku_id=novo_sku(self.conn))
        enviar_versao(self.conn, versao_id=vid, autor=dono, email_envio_id=envio)
        return ref.id, ref.numero, vid

    def chega(self, **kw: object) -> None:
        self.fonte.entregar("comercial@lacatoni.pt", "INBOX", email_falso(**kw))  # type: ignore[arg-type]

    def ingerir(self) -> None:
        ingerir_caixa(self.conn, self.caixa, fonte=self.fonte, armazem=self.armazem)

    def mensagem(self, mid: str) -> dict[str, object]:
        cur = self.conn.execute("SELECT * FROM mensagem WHERE internet_message_id = %s", (mid,))
        linha = cur.fetchone()
        assert linha and cur.description
        return {d.name: v for d, v in zip(cur.description, linha, strict=True)}


@pytest.fixture
def c(conn: psycopg.Connection, tmp_path: Path) -> Cenario:
    return Cenario(conn, tmp_path)


# ---------------------------------------------------------------- PE-301
def test_ingest_stores_original_mime_and_attachments_once(c: Cenario) -> None:
    c.chega(mid="<a@clube>", assunto="Pedido", corpo="Olá", anexos=[("lista.csv", "text/csv", b"tam;qtd\nM;2\n")])
    c.ingerir()
    c.ingerir()
    m = c.mensagem("<a@clube>")
    assert m["assunto"] == "Pedido" and m["raw_sha"]
    assert c.armazem.ler(f"{str(m['raw_sha'])[:2]}/{m['raw_sha']}").startswith(b"From:")
    anexos = c.conn.execute("SELECT nome, tipo, sha256 FROM mensagem_anexo").fetchall()
    assert [(a[0], a[1]) for a in anexos] == [("lista.csv", "text/csv")] and anexos[0][2]
    assert c.conn.execute("SELECT count(*) FROM mensagem").fetchone() == (1,)


def test_same_message_in_two_mailboxes_is_one_message(c: Cenario) -> None:
    outra = adicionar_caixa(c.conn, endereco="vendas@lacatoni.pt", tipo="PARTILHADA")
    bruto = email_falso(mid="<a@clube>")
    c.fonte.entregar("comercial@lacatoni.pt", "INBOX", bruto)
    c.fonte.entregar("vendas@lacatoni.pt", "INBOX", bruto)
    ingerir_todas(c.conn, fonte=c.fonte, armazem=c.armazem)
    assert c.conn.execute("SELECT count(*) FROM mensagem").fetchone() == (1,)
    assert c.conn.execute("SELECT count(*) FROM mensagem_caixa").fetchone() == (2,)
    assert outra


def test_expired_cursor_resyncs_without_loss_or_duplicates(c: Cenario) -> None:
    c.chega(mid="<a@clube>")
    c.ingerir()
    c.chega(mid="<b@clube>")
    c.fonte.expirar_cursores()
    c.ingerir()
    assert c.conn.execute("SELECT count(*) FROM mensagem").fetchone() == (2,)


def test_broken_mailbox_does_not_delay_the_others_and_cursor_stays(c: Cenario) -> None:
    mau = adicionar_caixa(c.conn, endereco="avariada@lacatoni.pt", tipo="PARTILHADA")
    c.fonte.avariar("avariada@lacatoni.pt")
    c.chega(mid="<a@clube>")
    r = ingerir_todas(c.conn, fonte=c.fonte, armazem=c.armazem)
    assert r.novas == 1 and list(r.falhas) == [mau]
    assert c.conn.execute("SELECT delta_cursor, erro IS NOT NULL FROM caixa_pasta WHERE caixa_id = %s", (mau,)
                          ).fetchone() == (None, True)


def test_cursor_only_advances_when_the_batch_is_committed(c: Cenario, monkeypatch: pytest.MonkeyPatch) -> None:
    from lacatoni_ops.ingestao import ingestao as modulo
    c.chega(mid="<a@clube>")

    def rebenta(*_: object, **__: object) -> None:
        raise RuntimeError("base indisponível a meio")

    monkeypatch.setattr(modulo, "correlacionar", rebenta)
    with pytest.raises(RuntimeError):
        c.ingerir()
    assert c.conn.execute("SELECT count(*) FROM mensagem").fetchone() == (0,)
    monkeypatch.undo()
    c.ingerir()
    assert c.conn.execute("SELECT count(*) FROM mensagem").fetchone() == (1,)


def test_message_that_cannot_be_stored_does_not_block_the_mailbox(c: Cenario, tmp_path: Path) -> None:
    pequeno = ArmazemLocal(tmp_path / "p", antivirus=SemAntivirus(), segredo=b"s" * 32, limite_bytes=600)
    c.chega(mid="<grande@clube>", corpo="x" * 2000)
    c.chega(mid="<b@clube>", corpo="ok")
    ingerir_caixa(c.conn, c.caixa, fonte=c.fonte, armazem=pequeno)
    grande = c.mensagem("<grande@clube>")
    assert grande["raw_sha"] is None and "tamanho" in str(grande["aviso"]) and grande["estado"] == "por_triar"
    assert c.mensagem("<b@clube>")["raw_sha"]


def test_message_without_id_gets_a_stable_one(c: Cenario) -> None:
    c.chega(mid="")
    c.ingerir()
    c.fonte.expirar_cursores()
    c.ingerir()
    assert c.conn.execute("SELECT count(*) FROM mensagem").fetchone() == (1,)


# ---------------------------------------------------------------- PE-302 / PE-315
def test_reply_header_wins_and_identifies_the_version(c: Cenario) -> None:
    pid, _, vid = c.proposta()
    _, numero_outra, _ = c.proposta(envio="<v1b@lacatoni>")
    c.chega(mid="<r@clube>", assunto=f"Re: [{numero_outra}]", in_reply_to="<v1@lacatoni>")
    c.ingerir()
    m = c.mensagem("<r@clube>")
    assert (m["proposta_id"], m["versao_alvo_id"], m["associacao_origem"], m["estado"]) == (pid, vid, "AUTO", "associada")


def test_token_needs_a_known_contact_and_sender_alone_only_suggests(c: Cenario) -> None:
    pid, numero, _ = c.proposta()
    c.chega(mid="<t@clube>", assunto=f"[{numero}] dúvida")
    c.chega(mid="<estranho@x>", de="outro@desconhecido.pt", assunto=f"[{numero}] dúvida")
    c.chega(mid="<so-remetente@clube>", assunto="Novo pedido")
    c.ingerir()
    assert c.mensagem("<t@clube>")["proposta_id"] == pid
    for mid in ("<estranho@x>", "<so-remetente@clube>"):
        assert c.mensagem(mid)["proposta_id"] is None and c.mensagem(mid)["estado"] == "por_triar"


def test_thread_reference_associates_follow_ups(c: Cenario) -> None:
    pid, numero, _ = c.proposta()
    c.fonte.entregar("comercial@lacatoni.pt", "INBOX", email_falso(mid="<1@clube>", assunto=f"[{numero}]"), thread="T1")
    c.fonte.entregar("comercial@lacatoni.pt", "INBOX", email_falso(mid="<2@clube>", assunto="outra coisa"), thread="T1")
    c.ingerir()
    assert c.mensagem("<2@clube>")["proposta_id"] == pid


def test_automatic_association_never_overrides_a_human_one(c: Cenario) -> None:
    pid1, _, _ = c.proposta()
    pid2, numero2, _ = c.proposta(envio="<v2@lacatoni>")
    c.chega(mid="<h@clube>", assunto=f"[{numero2}]")
    c.ingerir()
    associar(c.conn, mensagem_id=int(str(c.mensagem("<h@clube>")["id"])), proposta_id=pid1, autor=c.ana)
    c.fonte.expirar_cursores()
    c.ingerir()
    m = c.mensagem("<h@clube>")
    assert (m["proposta_id"], m["associacao_origem"]) == (pid1, "HUMANA")
    assert c.conn.execute("SELECT proposta_anterior_id, proposta_nova_id FROM associacao_erro").fetchall() == [(pid2, pid1)]


def test_outgoing_copy_is_not_sent_to_triage(c: Cenario) -> None:
    c.fonte.entregar("comercial@lacatoni.pt", "SentItems",
                     email_falso(mid="<s@lacatoni>", de="comercial@lacatoni.pt", para="carla@clube.pt"))
    c.ingerir()
    m = c.mensagem("<s@lacatoni>")
    assert (m["direcao"], m["estado"]) == ("SAIDA", "enviada")


@pytest.mark.parametrize("auth", [None, "mx; spf=pass; dkim=pass; dmarc=fail header.from=clube.pt",
                                  "mx; dmarc=pass header.from=outro.pt",
                                  "mx; spf=pass smtp.mailfrom=clube.pt; dkim=pass header.d=clube.pt"])
def test_unauthenticated_sender_goes_to_triage_with_a_warning(c: Cenario, auth: str | None) -> None:
    c.proposta()
    c.chega(mid="<f@clube>", in_reply_to="<v1@lacatoni>", auth=auth)
    c.ingerir()
    m = c.mensagem("<f@clube>")
    assert m["autenticada"] is False and m["estado"] == "por_triar" and m["proposta_id"] is None
    assert "autentic" in str(m["aviso"])


def test_injected_authentication_header_below_the_server_one_is_ignored(c: Cenario) -> None:
    c.chega(mid="<i@clube>", auth="mx; dmarc=fail header.from=clube.pt",
            auth_injetado="mx; dmarc=pass header.from=clube.pt")
    c.ingerir()
    assert c.mensagem("<i@clube>")["autenticada"] is False


# ---------------------------------------------------------------- PE-304
@pytest.mark.parametrize("cabecalhos", [{"Auto-Submitted": "auto-replied"}, {"Precedence": "bulk"},
                                        {"X-Autoreply": "yes"}, {"List-Id": "<news.loja.pt>"},
                                        {"List-Unsubscribe": "<mailto:x@loja.pt>"}])
def test_newsletters_and_auto_replies_are_filtered_but_recoverable(c: Cenario, cabecalhos: dict[str, str]) -> None:
    c.chega(mid="<n@loja>", de="news@loja.pt", extra=cabecalhos)
    c.ingerir()
    m = c.mensagem("<n@loja>")
    assert m["estado"] == "filtrada" and m["filtro"]
    assert [x.id for x in listar_triagem(c.conn, c.ana, estado="filtrada")] == [m["id"]]
    recuperar(c.conn, mensagem_id=int(str(m["id"])), autor=c.ana)
    assert c.mensagem("<n@loja>")["estado"] == "por_triar"


def test_customer_reply_with_mailing_header_is_not_filtered(c: Cenario) -> None:
    pid, _, _ = c.proposta()
    c.chega(mid="<l@clube>", in_reply_to="<v1@lacatoni>", extra={"List-Unsubscribe": "<mailto:x@clube.pt>"})
    c.ingerir()
    assert c.mensagem("<l@clube>")["proposta_id"] == pid


# ---------------------------------------------------------------- PE-303
def test_triage_suggests_the_client_and_only_its_proposals(c: Cenario) -> None:
    pid, numero, _ = c.proposta()
    c.chega(mid="<q@clube>", de="novo@clube.pt", assunto="Quero encomendar")
    c.ingerir()
    (item,) = listar_triagem(c.conn, c.ana)
    assert item.clientes_sugeridos == (c.cliente,) and [p[0] for p in item.propostas_sugeridas] == [pid]
    assert numero in item.propostas_sugeridas[0][1]


def test_triage_creates_one_proposal_per_thread(c: Cenario) -> None:
    for mid in ("<1@clube>", "<2@clube>"):
        c.fonte.entregar("comercial@lacatoni.pt", "INBOX", email_falso(mid=mid, assunto="Pedido"), thread="T9")
    c.ingerir()
    ids = [int(str(c.mensagem(m)["id"])) for m in ("<1@clube>", "<2@clube>")]
    a = criar_proposta_de_mensagem(c.conn, mensagem_id=ids[0], cliente_id=c.cliente, autor=c.ana)
    b = criar_proposta_de_mensagem(c.conn, mensagem_id=ids[1], cliente_id=c.cliente, autor=c.ana)
    assert a == b and c.conn.execute("SELECT count(*) FROM proposta").fetchone() == (1,)


def test_discard_needs_a_reason_and_only_the_owner_associates(c: Cenario) -> None:
    pid, _, _ = c.proposta()
    c.chega(mid="<d@clube>", assunto="spam")
    c.ingerir()
    mid = int(str(c.mensagem("<d@clube>")["id"]))
    with pytest.raises(ValueError):
        descartar(c.conn, mensagem_id=mid, motivo="  ", autor=c.ana)
    with pytest.raises(Recusado):
        associar(c.conn, mensagem_id=mid, proposta_id=pid, autor=c.rui)
    descartar(c.conn, mensagem_id=mid, motivo="publicidade", autor=c.ana)
    assert c.mensagem("<d@clube>")["estado"] == "descartada" and listar_triagem(c.conn, c.ana) == []


def test_personal_mailbox_is_only_visible_to_its_owner(c: Cenario) -> None:
    pessoal = adicionar_caixa(c.conn, endereco="rui@lacatoni.pt", tipo="PESSOAL", dono_id=c.rui.id)
    c.fonte.entregar("rui@lacatoni.pt", "INBOX", email_falso(mid="<p@x>", de="x@y.pt"))
    ingerir_caixa(c.conn, pessoal, fonte=c.fonte, armazem=c.armazem)
    mid = int(str(c.mensagem("<p@x>")["id"]))
    assert listar_triagem(c.conn, c.ana) == [] and [x.id for x in listar_triagem(c.conn, c.rui)] == [mid]
    with pytest.raises(LookupError):
        descartar(c.conn, mensagem_id=mid, motivo="x", autor=c.ana)
    with pytest.raises(Recusado):
        listar_triagem(c.conn, novo_utilizador(c.conn, Papel.DESIGN))


# ---------------------------------------------------------------- PE-301 carga
def test_two_thousand_messages_are_ingested_well_within_the_window(c: Cenario) -> None:
    for i in range(2000):
        c.chega(mid=f"<c{i}@clube>", assunto=f"Pedido {i}", corpo="15 camisolas")
    inicio = datetime.now(UTC)
    c.ingerir()
    segundos = (datetime.now(UTC) - inicio).total_seconds()
    assert c.conn.execute("SELECT count(*) FROM mensagem").fetchone() == (2000,)
    print(f"2000 mensagens em {segundos:.1f} s")
    assert segundos < 120


# ---------------------------------------------------------------- PE-602: entrada segura
def test_a_reply_from_someone_who_is_not_a_contact_is_only_suggested(c: Cenario) -> None:
    pid, _, _ = c.proposta()
    c.chega(mid="<fwd@outro>", de="alguem@outro.pt", in_reply_to="<v1@lacatoni>")
    c.ingerir()
    m = c.mensagem("<fwd@outro>")
    assert (m["proposta_id"], m["proposta_sugerida_id"], m["estado"]) == (None, pid, "por_triar")


def test_a_thread_follow_up_from_someone_who_is_not_a_contact_is_only_suggested(c: Cenario) -> None:
    pid, numero, _ = c.proposta()
    c.fonte.entregar("comercial@lacatoni.pt", "INBOX", email_falso(mid="<1@clube>", assunto=f"[{numero}]"), thread="T9")
    c.fonte.entregar("comercial@lacatoni.pt", "INBOX",
                     email_falso(mid="<2@outro>", de="alguem@outro.pt", assunto="também quero"), thread="T9")
    c.ingerir()
    assert c.mensagem("<1@clube>")["proposta_id"] == pid
    m = c.mensagem("<2@outro>")
    assert (m["proposta_id"], m["proposta_sugerida_id"]) == (None, pid)


def test_the_worker_checks_who_wrote_the_authentication_header(c: Cenario) -> None:
    c.chega(mid="<forjado@clube>", auth="mx.de-outro.pt; dmarc=pass header.from=clube.pt")
    c.chega(mid="<bom@clube>")
    ciclo(c.conn, canal=CanalPorPreferencia(c.conn), armazem=c.armazem, fonte=c.fonte, authserv_id="mx.lacatoni.pt")
    assert c.mensagem("<forjado@clube>")["autenticada"] is False
    assert c.mensagem("<bom@clube>")["autenticada"] is True


def test_a_mailbox_is_real_unless_marked_synthetic(c: Cenario) -> None:
    teste = adicionar_caixa(c.conn, endereco="simulados@lacatoni.local", tipo="PARTILHADA", sintetica=True)
    assert dict(c.conn.execute("SELECT id, sintetica FROM caixa_email").fetchall()) == {c.caixa: False, teste: True}
