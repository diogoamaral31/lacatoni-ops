"""PE-112: pré-visualização, confirmação humana e envio idempotente da versão."""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from lacatoni_ops.comercial import (
    Conflito,
    Decisao,
    adicionar_contacto,
    adicionar_linha,
    cancelar_proposta,
    criar_proposta,
    criar_versao,
    decidir_versao,
    desistir_alteracao,
    registar_resposta,
)
from lacatoni_ops.comercial import RespostaCliente as Resp
from lacatoni_ops.comercial import TipoResposta as Tipo
from lacatoni_ops.comunicacao import (
    CanalClienteFake,
    EnvioFalhou,
    confirmar_envio,
    preparar_envio,
)
from lacatoni_ops.design import (
    MaquetePendente,
    criar_tarefa,
    entregar_maquete,
    maquetes_da_versao,
)
from lacatoni_ops.platform.authz import Papel, Recusado
from lacatoni_ops.platform.storage import ArmazemLocal, IntegridadeViolada, SemAntivirus
from tests.helpers import novo_cliente, novo_pedido_artigo, novo_sku, novo_utilizador

pytestmark = pytest.mark.db
PNG = b"\x89PNG\r\n\x1a\n" + b"1" * 40


class E:
    def __init__(self, conn: psycopg.Connection, tmp: Path, novo_artigo: bool = False) -> None:
        self.conn = conn
        self.ana = novo_utilizador(conn, Papel.COMERCIAL)
        self.des = novo_utilizador(conn, Papel.DESIGN)
        self.cli = novo_cliente(conn)
        adicionar_contacto(conn, cliente_id=self.cli, nome="Rui", email="rui@clube.pt", pode_aprovar=True)
        self.pid = criar_proposta(conn, cliente_id=self.cli, comercial=self.ana).id
        self.v = criar_versao(conn, proposta_id=self.pid, autor=self.ana)
        self.pedido = novo_pedido_artigo(conn) if novo_artigo else None
        adicionar_linha(conn, versao_id=self.v, linha_key="k1", cor="AZ", tamanho="M", qtd=10, preco_unit=Decimal("9"),
                        sku_id=None if novo_artigo else novo_sku(conn), pedido_artigo_id=self.pedido)
        self.armazem = ArmazemLocal(tmp, antivirus=SemAntivirus(), segredo=b"x" * 40)
        self.canal = CanalClienteFake()

    def preparar(self, para: str = "rui@clube.pt"):  # type: ignore[no-untyped-def]
        return preparar_envio(self.conn, versao_id=self.v, para=para, autor=self.ana, armazem=self.armazem,
                              agora=datetime(2026, 6, 1, tzinfo=UTC))

    def confirmar(self, envio_id: int):  # type: ignore[no-untyped-def]
        return confirmar_envio(self.conn, envio_id=envio_id, autor=self.ana, armazem=self.armazem, canal=self.canal)

    def estado(self) -> str:
        r = self.conn.execute("SELECT estado FROM proposta_versao WHERE id=%s", (self.v,)).fetchone()
        assert r
        return str(r[0])


@pytest.fixture
def e(conn: psycopg.Connection, tmp_path: Path) -> E:
    return E(conn, tmp_path)


def test_preview_does_not_send_or_change_the_version(e: E) -> None:
    p = e.preparar()
    assert p.assunto.startswith("[LAC-P-") and "LAC-P-" in p.assunto and len(p.pdf_hash) == 64
    assert e.estado() == "rascunho" and e.canal.mensagens == {}


def test_confirmed_send_stores_the_exact_pdf_and_marks_the_version_pending(e: E) -> None:
    p = e.preparar()
    r = e.confirmar(p.envio_id)
    msg = next(iter(e.canal.mensagens.values()))
    import hashlib
    assert hashlib.sha256(msg.anexos[0].conteudo).hexdigest() == p.pdf_hash          # o enviado é o guardado
    assert msg.assunto == p.assunto and msg.para == "rui@clube.pt"
    assert e.estado() == "pendente"
    assert e.conn.execute("SELECT email_envio_id, enviada_por FROM proposta_versao WHERE id=%s", (e.v,)
                          ).fetchone() == (r.message_id, e.ana.id)
    assert e.conn.execute("SELECT count(*) FROM evento WHERE tipo IN ('versao_enviada','email_enviado')"
                          ).fetchone() == (2,)


def test_repeating_the_confirmation_never_sends_two_emails(e: E) -> None:
    p = e.preparar()
    a, b = e.confirmar(p.envio_id), e.confirmar(p.envio_id)
    assert b.ja_enviado and a.message_id == b.message_id and len(e.canal.mensagens) == 1


def test_channel_failure_leaves_the_version_a_draft_and_retry_sends_once(e: E) -> None:
    p = e.preparar()
    e.canal.disponivel = False
    with pytest.raises(EnvioFalhou):
        e.confirmar(p.envio_id)
    assert e.estado() == "rascunho"
    assert e.conn.execute("SELECT estado, tentativas FROM envio_versao").fetchone() == ("falhado", 1)
    e.canal.disponivel = True
    e.confirmar(p.envio_id)
    assert e.estado() == "pendente" and len(e.canal.mensagens) == 1


def test_database_failure_after_the_channel_does_not_resend(e: E, monkeypatch: pytest.MonkeyPatch) -> None:
    import lacatoni_ops.comunicacao.envio as modulo
    p = e.preparar()
    real = modulo.enviar_versao_com_maquetes

    def falha(*a: object, **k: object) -> None:
        raise Conflito("falha simulada na base")
    monkeypatch.setattr(modulo, "enviar_versao_com_maquetes", falha)
    with pytest.raises(Conflito):
        e.confirmar(p.envio_id)
    assert e.estado() == "rascunho" and len(e.canal.mensagens) == 1
    assert e.conn.execute("SELECT estado FROM envio_versao").fetchone() == ("enviado_canal",)
    monkeypatch.setattr(modulo, "enviar_versao_com_maquetes", real)
    e.confirmar(p.envio_id)
    assert e.estado() == "pendente" and len(e.canal.mensagens) == 1          # nenhum segundo email


def test_edited_version_invalidates_the_preview(e: E) -> None:
    p = e.preparar()
    e.conn.execute("UPDATE proposta_linha SET qtd = 11 WHERE versao_id = %s", (e.v,))
    with pytest.raises(Conflito, match="mudou"):
        e.confirmar(p.envio_id)
    assert e.canal.mensagens == {}
    p2 = e.preparar()                                                         # nova pré-visualização
    with pytest.raises(Conflito, match="substituída"):
        e.confirmar(p.envio_id)
    e.confirmar(p2.envio_id)


def test_recipient_must_be_a_contact_and_only_the_owner_sends(e: E) -> None:
    with pytest.raises(ValueError, match="contacto"):
        e.preparar("estranho@x.pt")
    p = e.preparar()
    with pytest.raises(Recusado):
        confirmar_envio(e.conn, envio_id=p.envio_id, autor=novo_utilizador(e.conn, Papel.COMERCIAL),
                        armazem=e.armazem, canal=e.canal)
    with pytest.raises(Recusado):
        preparar_envio(e.conn, versao_id=e.v, para="rui@clube.pt", autor=e.des, armazem=e.armazem)
    with pytest.raises(LookupError):
        e.confirmar(999999)


def test_tampered_pdf_is_refused(e: E, tmp_path: Path) -> None:
    p = e.preparar()
    ficheiro = tmp_path / p.pdf_hash[:2] / p.pdf_hash
    ficheiro.chmod(0o644)
    ficheiro.write_bytes(b"%PDF-adulterado")
    with pytest.raises(IntegridadeViolada):
        e.confirmar(p.envio_id)
    assert e.estado() == "rascunho" and e.canal.mensagens == {}


def test_sent_version_cannot_be_sent_again_and_c01_resolves_by_the_stored_message_id(e: E) -> None:
    p = e.preparar()
    r = e.confirmar(p.envio_id)
    with pytest.raises(Conflito):
        e.preparar()
    res = registar_resposta(e.conn, proposta_id=e.pid, autor=e.ana,
                            resposta=Resp(Tipo.APROVACAO, "ok do Rui", in_reply_to=r.message_id,
                                          remetente_email="rui@clube.pt"))
    assert res.versao_id == e.v


def test_new_article_needs_a_delivered_mockup_and_embeds_it(conn: psycopg.Connection, tmp_path: Path) -> None:
    e = E(conn, tmp_path, novo_artigo=True)
    assert e.pedido
    with pytest.raises(MaquetePendente):
        e.preparar()
    tid = criar_tarefa(conn, proposta_id=e.pid, pedido_artigo_id=e.pedido, briefing="polo", autor=e.ana)
    with pytest.raises(MaquetePendente):                      # pedida mas não entregue
        e.preparar()
    h = e.armazem.guardar(PNG, tipo="image/png", nome="m.png").sha256
    entregar_maquete(conn, tarefa_id=tid, ficheiro_hash=h, nome="m.png", autor=e.des)
    p = e.preparar()
    assert p.maquetes == 1
    e.confirmar(p.envio_id)
    assert list(maquetes_da_versao(conn, e.v).values()) and e.estado() == "pendente"


def test_a_cancelled_proposal_sends_nothing_to_the_customer(e: E) -> None:
    p = e.preparar()
    cancelar_proposta(e.conn, proposta_id=e.pid, motivo="desistiu", autor=e.ana)
    with pytest.raises(Conflito, match="cancelada"):
        e.confirmar(p.envio_id)
    with pytest.raises(Conflito, match="cancelada"):
        e.preparar()
    assert e.canal.enviadas == {}
    assert e.conn.execute("SELECT estado FROM envio_versao").fetchall() == [("preparado",)]


def test_an_abandoned_change_sends_nothing_to_the_customer(e: E) -> None:
    e.confirmar(e.preparar().envio_id)
    decidir_versao(e.conn, versao_id=e.v, decisao=Decisao.APROVAR, autor=e.ana, evidencia="ok")
    e.v = criar_versao(e.conn, proposta_id=e.pid, autor=e.ana)
    p = e.preparar()
    desistir_alteracao(e.conn, proposta_id=e.pid, motivo="fica como estava", autor=e.ana)
    with pytest.raises(Conflito, match="desistida"):
        e.confirmar(p.envio_id)
    assert len(e.canal.enviadas) == 1
