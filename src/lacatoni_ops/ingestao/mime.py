"""Leitura do MIME (PE-301). Tudo o que vem aqui é do cliente: não se confia em nada, o HTML é
reduzido a texto visível (C17, C21) e um cabeçalho estragado não pára a ingestão."""
from __future__ import annotations

import email
import hashlib
import re
from dataclasses import dataclass
from email import policy
from email.message import EmailMessage, MIMEPart
from html.parser import HTMLParser

CORPO_MAX = 100_000
ANEXOS_MAX = 30
_ID = re.compile(r"<[^<>\s]+>")
_ESCONDIDO = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])|opacity\s*:\s*0(?![.\d])",
                        re.I)
_SEM_FECHO = frozenset({"br", "img", "hr", "meta", "link", "input", "area", "base", "col", "embed", "source", "wbr"})
_BLOCO = frozenset({"br", "p", "div", "tr", "li", "table", "h1", "h2", "h3", "h4", "blockquote"})
_POR_EXTENSAO = {".csv": "text/csv", ".pdf": "application/pdf"}


@dataclass(frozen=True)
class AnexoLido:
    nome: str
    tipo: str
    conteudo: bytes


@dataclass(frozen=True)
class MensagemLida:
    message_id: str
    in_reply_to: str | None
    referencias: tuple[str, ...]
    remetente: str                          # "" se não houver exatamente um endereço no From
    assunto: str
    corpo: str
    cabecalhos: dict[str, list[str]]        # nomes em minúsculas, pela ordem em que aparecem
    anexos: tuple[AnexoLido, ...]


class _Visivel(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self._pilha: list[tuple[str, bool]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCO:
            self.partes.append("\n")
        if tag in _SEM_FECHO:
            return
        a = dict(attrs)
        escondido = (tag in ("script", "style", "head", "template", "noscript") or "hidden" in a
                     or bool(_ESCONDIDO.search(a.get("style") or "")))
        self._pilha.append((tag, escondido))

    def handle_endtag(self, tag: str) -> None:
        for i in range(len(self._pilha) - 1, -1, -1):
            if self._pilha[i][0] == tag:
                del self._pilha[i:]
                return

    def handle_data(self, data: str) -> None:
        if not any(escondido for _, escondido in self._pilha):
            self.partes.append(data)


def texto_de_html(html: str) -> str:
    p = _Visivel()
    p.feed(html)
    p.close()
    return re.sub(r"\n\s*\n+", "\n\n", "".join(p.partes)).strip()


def _cabecalhos(m: EmailMessage) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for nome, valor in m.raw_items():
        out.setdefault(nome.lower(), []).append(" ".join(str(valor).split()))
    return out


def _cabecalho(m: EmailMessage, nome: str) -> str:
    try:
        return str(m.get(nome, "") or "")
    except (ValueError, IndexError, TypeError):      # cabeçalho malformado
        return ""


def _remetente(m: EmailMessage) -> str:
    try:
        froms = m.get_all("From") or []
        enderecos = [a.addr_spec for f in froms for a in f.addresses]
    except (ValueError, IndexError, TypeError, AttributeError):
        return ""
    if len(froms) != 1 or len(enderecos) != 1 or "@" not in enderecos[0]:
        return ""
    return str(enderecos[0]).lower()


def _bytes(parte: MIMEPart) -> bytes:
    conteudo = parte.get_payload(decode=True)
    return conteudo if isinstance(conteudo, bytes) else b""


def _texto(parte: MIMEPart) -> str:
    try:
        return str(parte.get_content())
    except (LookupError, ValueError):                # charset desconhecido
        return _bytes(parte).decode("utf-8", "replace")


def _corpo(m: EmailMessage) -> str:
    try:
        parte = m.get_body(preferencelist=("plain", "html"))
    except (ValueError, KeyError):
        parte = None
    if parte is None:
        return ""
    texto = _texto(parte)
    return texto_de_html(texto) if parte.get_content_type() == "text/html" else texto


def _anexos(m: EmailMessage) -> tuple[AnexoLido, ...]:
    out: list[AnexoLido] = []
    for parte in m.walk():
        if parte.is_multipart() or len(out) >= ANEXOS_MAX:
            continue
        nome = parte.get_filename()
        if not nome and parte.get_content_disposition() != "attachment":
            continue
        nome = (nome or "anexo").replace("\x00", "")[:200]
        tipo = parte.get_content_type()
        for ext, certo in _POR_EXTENSAO.items():     # os clientes de email mandam CSV com tipos variados
            if nome.lower().endswith(ext):
                tipo = certo
        out.append(AnexoLido(nome, tipo, _bytes(parte)))
    return tuple(out)


def _limpo(texto: str) -> str:
    return texto.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def ler_mime(bruto: bytes) -> MensagemLida:
    m = email.message_from_bytes(bruto, policy=policy.default)
    if not isinstance(m, EmailMessage):
        raise TypeError("o parser devolveu um tipo inesperado")
    ids = _ID.findall(_cabecalho(m, "Message-ID"))
    mid = ids[0] if ids else f"<{hashlib.sha256(bruto).hexdigest()}@sem-id>"
    responde = _ID.findall(_cabecalho(m, "In-Reply-To"))
    return MensagemLida(
        message_id=_limpo(mid)[:500], in_reply_to=_limpo(responde[0])[:500] if responde else None,
        referencias=tuple(_limpo(x)[:500] for x in _ID.findall(_cabecalho(m, "References"))[-50:]),
        remetente=_limpo(_remetente(m))[:320], assunto=_limpo(_cabecalho(m, "Subject"))[:1000],
        corpo=_limpo(_corpo(m))[:CORPO_MAX], cabecalhos=_cabecalhos(m), anexos=_anexos(m))
