"""Canal de email com o cliente sobre o correio próprio da Lacatoni (PE-003): envia por SMTP (STARTTLS) e recebe
por IMAP (só leitura). O Message-ID depende só da chave do envio: repetir o mesmo envio dá o mesmo id, e quem
recebe consegue reconhecer o duplicado se o SMTP chegou a entregar antes de uma falha."""
from __future__ import annotations

import hashlib
import os
import smtplib
import ssl
from collections.abc import Callable, Mapping, Sequence
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any

from lacatoni_ops.platform.imap import (
    ImapIndisponivel,
    LeitorIMAP,
    UidValidityMudou,
    imap_do_ambiente,
    senha_do_correio,
)

from .portas import CanalIndisponivel, MensagemEntrada, MensagemSaida


class CanalEmail:
    def __init__(self, *, smtp: Callable[[], Any], remetente: str, imap: LeitorIMAP | None = None,
                 pasta: str = "INBOX") -> None:
        self._smtp, self.remetente, self._imap, self._pasta = smtp, remetente, imap, pasta
        self._dominio = parseaddr(remetente)[1].rpartition("@")[2] or "lacatoni.local"

    def message_id(self, chave: str) -> str:
        return f"<{hashlib.sha256(chave.encode()).hexdigest()[:32]}@{self._dominio}>"

    def enviar(self, msg: MensagemSaida) -> str:
        e = EmailMessage()
        mid = self.message_id(msg.chave)
        e["From"], e["To"], e["Subject"], e["Message-ID"] = self.remetente, msg.para, msg.assunto, mid
        if msg.in_reply_to:
            e["In-Reply-To"] = e["References"] = msg.in_reply_to
        e.set_content(msg.corpo)
        for a in msg.anexos:
            principal, _, sub = a.tipo.partition("/")
            e.add_attachment(a.conteudo, maintype=principal, subtype=sub or "octet-stream", filename=a.nome)
        try:
            conn = self._smtp()
            try:
                conn.send_message(e)
            finally:
                conn.quit()
        except smtplib.SMTPRecipientsRefused as exc:
            raise CanalIndisponivel(f"o servidor recusou o destinatário {', '.join(exc.recipients)}") from None
        except (smtplib.SMTPException, OSError) as exc:
            raise CanalIndisponivel(f"o servidor de email falhou ({type(exc).__name__})") from None
        return mid

    def receber(self, cursor: str | None) -> tuple[Sequence[MensagemEntrada], str]:
        if self._imap is None:
            raise CanalIndisponivel("este canal não tem IMAP configurado")
        try:
            brutas, seguinte, _ = self._imap.ler(self._pasta, cursor)
        except UidValidityMudou:
            brutas, seguinte, _ = self._imap.ler(self._pasta, None)
        except ImapIndisponivel as exc:
            raise CanalIndisponivel(str(exc)) from None
        return tuple(_entrada(b) for b in brutas), seguinte


def _entrada(mime: bytes) -> MensagemEntrada:
    m = message_from_bytes(mime, policy=policy.default)
    corpo = m.get_body(("plain", "html"))
    return MensagemEntrada(
        id_externo=str(m.get("Message-ID", "")).strip(), remetente=parseaddr(str(m.get("From", "")))[1],
        assunto=str(m.get("Subject", "")), corpo=corpo.get_content() if corpo is not None else "",
        in_reply_to=str(m["In-Reply-To"]).strip() if m["In-Reply-To"] else None,
        references=tuple(str(m.get("References", "")).split()))


def canal_email_do_ambiente(env: Mapping[str, str] | None = None) -> CanalEmail:
    """`LACATONI_SMTP_HOST`, `LACATONI_SMTP_PORTA` (587, STARTTLS), `LACATONI_EMAIL_REMETENTE` (a caixa que envia e
    autentica) e a senha como na leitura. Com `LACATONI_IMAP_HOST`, também recebe. Valida já; não liga."""
    e = env if env is not None else os.environ
    host = (e.get("LACATONI_SMTP_HOST") or "").strip()
    if not host:
        raise ValueError("LACATONI_SMTP_HOST em falta")
    remetente = (e.get("LACATONI_EMAIL_REMETENTE") or "").strip()
    if "@" not in remetente:
        raise ValueError("LACATONI_EMAIL_REMETENTE em falta")
    porta = int(e.get("LACATONI_SMTP_PORTA") or 587)
    senha_do_correio(e, remetente)

    def smtp() -> smtplib.SMTP:
        conn = smtplib.SMTP(host, porta, timeout=30)
        conn.starttls(context=ssl.create_default_context())
        conn.login(remetente, senha_do_correio(e, remetente))
        return conn
    imap = LeitorIMAP(imap_do_ambiente(e)(remetente)) if e.get("LACATONI_IMAP_HOST") else None
    return CanalEmail(smtp=smtp, remetente=remetente, imap=imap)
