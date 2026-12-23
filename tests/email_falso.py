"""Servidores IMAP e SMTP falsos com a mesma superfície do `imaplib` e do `smtplib` (respostas no mesmo formato).
Nada aqui fala com a rede."""
from __future__ import annotations

import imaplib
import re
from collections.abc import Sequence
from email import message_from_bytes, policy
from email.message import EmailMessage
from typing import Any

from lacatoni_ops.comunicacao import CanalEmail, MensagemEntrada
from lacatoni_ops.platform.imap import LeitorIMAP


def _pasta(mailbox: str) -> str:
    m = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', mailbox)
    if not m:
        raise imaplib.IMAP4.error(f"BAD nome de pasta sem aspas: {mailbox}")
    return re.sub(r"\\(.)", r"\1", m.group(1))


class ServidorIMAPFalso:
    def __init__(self) -> None:
        self.pastas: dict[str, list[tuple[int, bytes]]] = {"INBOX": []}
        self.validade = 1
        self.proximo = 1
        self.disponivel = True
        self.escritas: list[str] = []

    def entregar(self, pasta: str, mime: bytes) -> int:
        uid = self.proximo
        self.proximo += 1
        self.pastas.setdefault(pasta, []).append((uid, mime))
        return uid

    def renumerar(self) -> None:
        """A pasta foi recriada: UIDVALIDITY muda e os UIDs antigos deixam de valer."""
        self.validade += 1

    def ligar(self) -> LigacaoIMAPFalsa:
        if not self.disponivel:
            raise ConnectionRefusedError("servidor IMAP em baixo")
        return LigacaoIMAPFalsa(self)


class LigacaoIMAPFalsa:
    def __init__(self, s: ServidorIMAPFalso) -> None:
        self.s = s
        self.atual: str | None = None

    def status(self, mailbox: str, itens: str) -> tuple[str, list[bytes]]:
        nome = _pasta(mailbox)
        if nome not in self.s.pastas:
            return "NO", [b"pasta inexistente"]
        return "OK", [f'"{nome}" (UIDVALIDITY {self.s.validade})'.encode()]

    def select(self, mailbox: str = "INBOX", readonly: bool = False) -> tuple[str, list[bytes]]:
        nome = _pasta(mailbox)
        if not readonly:
            self.s.escritas.append(f"SELECT {nome}")           # o adaptador só deve abrir só para leitura
        self.atual = nome
        return "OK", [str(len(self.s.pastas[nome])).encode()]

    def uid(self, comando: str, *args: Any) -> tuple[str, list[Any]]:
        assert self.atual is not None
        msgs = self.s.pastas[self.atual]
        if comando.upper() == "SEARCH":
            m = re.fullmatch(r"UID (\d+):\*", args[-1])
            assert m, args
            uids = [u for u, _ in msgs if u >= int(m.group(1))]
            if not uids and msgs:
                uids = [msgs[-1][0]]                             # RFC 3501: n:* inclui sempre a última
            return "OK", [" ".join(map(str, uids)).encode()]
        if comando.upper() == "FETCH":
            pedidos = {int(x) for x in args[0].split(",")}
            assert args[1] == "(UID BODY.PEEK[])", args
            out: list[Any] = []
            for i, (u, mime) in enumerate(msgs, start=1):
                if u in pedidos:
                    out += [(f"{i} (UID {u} BODY[] {{{len(mime)}}}".encode(), mime), b")"]
            return "OK", out
        self.s.escritas.append(comando)
        return "NO", [b"comando nao suportado"]

    def logout(self) -> tuple[str, list[bytes]]:
        return "BYE", [b""]


class ServidorSMTPFalso:
    def __init__(self) -> None:
        self.enviadas: list[EmailMessage] = []
        self.disponivel = True
        self.recusar: set[str] = set()

    def ligar(self) -> LigacaoSMTPFalsa:
        if not self.disponivel:
            raise ConnectionRefusedError("servidor SMTP em baixo")
        return LigacaoSMTPFalsa(self)


class LigacaoSMTPFalsa:
    def __init__(self, s: ServidorSMTPFalso) -> None:
        self.s = s

    def send_message(self, msg: EmailMessage) -> dict[str, Any]:
        import smtplib
        para = str(msg["To"])
        if para in self.s.recusar:
            raise smtplib.SMTPRecipientsRefused({para: (550, b"no such user")})
        self.s.enviadas.append(message_from_bytes(bytes(msg), policy=policy.default))  # type: ignore[arg-type]
        return {}

    def quit(self) -> tuple[int, bytes]:
        return 221, b"bye"


class CanalEmailFalso(CanalEmail):
    """O canal real sobre os servidores falsos, com a mesma superfície que o teste de contrato usa no falso em
    memória (`caixa`, `disponivel`)."""

    def __init__(self) -> None:
        self.imap, self.smtp = ServidorIMAPFalso(), ServidorSMTPFalso()
        super().__init__(smtp=self.smtp.ligar, remetente="comercial@lacatoni.pt",
                         imap=LeitorIMAP(self.imap.ligar))
        self.caixa = _Caixa(self.imap)

    @property
    def disponivel(self) -> bool:
        return self.imap.disponivel

    @disponivel.setter
    def disponivel(self, v: bool) -> None:
        self.imap.disponivel = self.smtp.disponivel = v


class _Caixa:
    def __init__(self, s: ServidorIMAPFalso) -> None:
        self.s = s

    def append(self, m: MensagemEntrada) -> None:
        e = EmailMessage()
        e["Message-ID"], e["From"], e["To"], e["Subject"] = m.id_externo, m.remetente, "comercial@lacatoni.pt", m.assunto
        if m.in_reply_to:
            e["In-Reply-To"] = m.in_reply_to
        if m.references:
            e["References"] = " ".join(m.references)
        e.set_content(m.corpo)
        self.s.entregar("INBOX", bytes(e))


def corpos(msgs: Sequence[EmailMessage]) -> list[str]:
    return [m.get_body(("plain",)).get_content().strip() for m in msgs]  # type: ignore[union-attr]
