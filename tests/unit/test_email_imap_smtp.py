"""PE-003 / PE-301: o correio da Lacatoni é IMAP e SMTP num servidor próprio. A fonte de ingestão lê por UID (o
cursor é UIDVALIDITY:último UID) e nunca marca nada como lido; o canal envia por SMTP com um Message-ID que
depende só da chave do envio."""
from __future__ import annotations

import pytest

from lacatoni_ops.comunicacao import AnexoSaida, CanalEmail, CanalIndisponivel, MensagemSaida
from lacatoni_ops.comunicacao.email import canal_email_do_ambiente
from lacatoni_ops.ingestao import CaixaIndisponivel, CursorExpirado, email_falso
from lacatoni_ops.ingestao.imap import FonteIMAP, fonte_imap_do_ambiente
from lacatoni_ops.platform.imap import LeitorIMAP
from tests.email_falso import ServidorIMAPFalso, ServidorSMTPFalso, corpos

CAIXA = "comercial@lacatoni.pt"


def fonte(s: ServidorIMAPFalso, por_lote: int = 200) -> FonteIMAP:
    return FonteIMAP(lambda caixa: s.ligar(), por_lote=por_lote)


def test_reads_in_batches_from_the_cursor_without_repeating() -> None:
    s = ServidorIMAPFalso()
    for i in range(5):
        s.entregar("INBOX", email_falso(mid=f"<m{i}@c>"))
    f = fonte(s, por_lote=2)
    lote = f.ler(CAIXA, "INBOX", None)
    assert len(lote.mensagens) == 2 and lote.ha_mais
    vistos = list(lote.mensagens)
    while lote.ha_mais:
        lote = f.ler(CAIXA, "INBOX", lote.cursor)
        vistos += lote.mensagens
    assert [b"<m%d@c>" % i in m.mime for i, m in enumerate(vistos)] == [True] * 5
    fim = f.ler(CAIXA, "INBOX", lote.cursor)
    assert fim.mensagens == () and fim.cursor == lote.cursor               # n:* devolve a última: não se repete
    s.entregar("INBOX", email_falso(mid="<nova@c>"))
    [nova] = f.ler(CAIXA, "INBOX", fim.cursor).mensagens
    assert b"<nova@c>" in nova.mime
    assert s.escritas == []                                                # só leitura: nada fica marcado como lido


def test_a_recreated_folder_expires_the_cursor() -> None:
    s = ServidorIMAPFalso()
    s.entregar("INBOX", email_falso())
    cursor = fonte(s).ler(CAIXA, "INBOX", None).cursor
    s.renumerar()
    with pytest.raises(CursorExpirado):
        fonte(s).ler(CAIXA, "INBOX", cursor)


def test_folder_names_are_quoted_and_failures_are_the_ports_exceptions() -> None:
    s = ServidorIMAPFalso()
    s.entregar('Clientes "VIP" 2026', email_falso(mid="<v@c>"))
    assert len(fonte(s).ler(CAIXA, 'Clientes "VIP" 2026', None).mensagens) == 1
    with pytest.raises(CaixaIndisponivel):
        fonte(s).ler(CAIXA, "Não existe", None)
    s.disponivel = False
    with pytest.raises(CaixaIndisponivel):
        fonte(s).ler(CAIXA, "INBOX", None)


def test_sending_builds_the_message_and_the_id_depends_only_on_the_key() -> None:
    smtp = ServidorSMTPFalso()
    c = CanalEmail(smtp=smtp.ligar, remetente=CAIXA)
    m = MensagemSaida("envio:7", "rui@clube.pt", "[LAC-P-2026-0001 v1] Proposta", "Segue a proposta.",
                      in_reply_to="<pedido@clube.pt>", anexos=(AnexoSaida("p.pdf", "application/pdf", b"%PDF-1.4 x"),))
    mid = c.enviar(m)
    assert mid.endswith("@lacatoni.pt>") and c.enviar(m) == mid
    assert c.enviar(MensagemSaida("envio:8", "rui@clube.pt", "x", "y")) != mid
    [e, *_] = smtp.enviadas
    assert (e["From"], e["To"], e["Message-ID"], e["In-Reply-To"]) == (CAIXA, "rui@clube.pt", mid, "<pedido@clube.pt>")
    assert e["References"] == "<pedido@clube.pt>" and corpos([e]) == ["Segue a proposta."]
    [anexo] = list(e.iter_attachments())
    assert anexo.get_filename() == "p.pdf" and anexo.get_content() == b"%PDF-1.4 x"
    smtp.recusar.add("x@nada.pt")
    with pytest.raises(CanalIndisponivel, match="x@nada.pt"):
        c.enviar(MensagemSaida("envio:9", "x@nada.pt", "x", "y"))
    with pytest.raises(CanalIndisponivel):
        CanalEmail(smtp=smtp.ligar, remetente=CAIXA).receber(None)            # sem IMAP não recebe


def test_receiving_reads_the_reply_headers() -> None:
    s = ServidorIMAPFalso()
    s.entregar("INBOX", email_falso(mid="<r@c>", de="Rui <rui@clube.pt>", assunto="Re: proposta", corpo="Aprovado",
                                    in_reply_to="<v1@lacatoni.pt>", referencias=["<a@x>", "<v1@lacatoni.pt>"]))
    c = CanalEmail(smtp=ServidorSMTPFalso().ligar, remetente=CAIXA, imap=LeitorIMAP(s.ligar))
    [m], cursor = c.receber(None)
    assert (m.id_externo, m.remetente, m.assunto, m.corpo.strip(), m.in_reply_to, m.references) == (
        "<r@c>", "rui@clube.pt", "Re: proposta", "Aprovado", "<v1@lacatoni.pt>", ("<a@x>", "<v1@lacatoni.pt>"))
    assert c.receber(cursor)[0] == ()


def test_configured_from_the_environment_without_connecting() -> None:
    env = {"LACATONI_IMAP_HOST": "mail.lacatoni.pt", "LACATONI_SMTP_HOST": "mail.lacatoni.pt",
           "LACATONI_EMAIL_REMETENTE": CAIXA, "LACATONI_EMAIL_SENHA": "segredo-de-teste"}
    assert isinstance(fonte_imap_do_ambiente(env), FonteIMAP)
    assert isinstance(canal_email_do_ambiente(env), CanalEmail)
    for falta in ("LACATONI_IMAP_HOST", "LACATONI_EMAIL_SENHA"):
        with pytest.raises(ValueError, match=falta):
            fonte_imap_do_ambiente({k: v for k, v in env.items() if k != falta})
    with pytest.raises(ValueError, match="LACATONI_SMTP_HOST"):
        canal_email_do_ambiente({k: v for k, v in env.items() if k != "LACATONI_SMTP_HOST"})


def test_the_app_sends_by_smtp_when_configured_and_never_fakes_it_in_production(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from lacatoni_ops.comunicacao import CanalClienteFake, EnvioFalhou
    from lacatoni_ops.web.app import canal_cliente

    for k in ("LACATONI_SMTP_HOST", "LACATONI_IMAP_HOST"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LACATONI_ENV", "dev")
    assert isinstance(canal_cliente(), CanalClienteFake)                       # desenvolvimento
    monkeypatch.setenv("LACATONI_ENV", "production")
    with pytest.raises(EnvioFalhou, match="servidor de email"):
        canal_cliente()
    monkeypatch.setenv("LACATONI_SMTP_HOST", "mail.lacatoni.pt")
    monkeypatch.setenv("LACATONI_EMAIL_REMETENTE", CAIXA)
    monkeypatch.setenv("LACATONI_EMAIL_SENHA", "segredo-de-teste")
    assert isinstance(canal_cliente(), CanalEmail)
