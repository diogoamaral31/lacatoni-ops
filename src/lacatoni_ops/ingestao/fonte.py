"""Porta de leitura do correio (PE-301). O worker fala com a porta, nunca com o Graph: o
`delta_cursor` e as credenciais ficam no adaptador. Só existe o adaptador falso."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Protocol


class CursorExpirado(Exception):
    """O fornecedor já não aceita o cursor: é preciso voltar a ler a pasta toda."""


class CaixaIndisponivel(Exception):
    pass


@dataclass(frozen=True)
class MensagemBruta:
    mime: bytes
    thread_ref: str | None = None


@dataclass(frozen=True)
class Lote:
    mensagens: tuple[MensagemBruta, ...]
    cursor: str
    ha_mais: bool = False


class FonteCorreio(Protocol):
    def ler(self, caixa: str, pasta: str, cursor: str | None) -> Lote:
        """Mensagens da pasta desde `cursor` (opaco; None = tudo)."""
        ...


class FonteFalsa:
    def __init__(self, por_lote: int = 200) -> None:
        self._pastas: dict[tuple[str, str], list[MensagemBruta]] = {}
        self._avariadas: set[str] = set()
        self._geracao = 0
        self._por_lote = por_lote

    def entregar(self, caixa: str, pasta: str, mime: bytes, *, thread: str | None = None) -> None:
        self._pastas.setdefault((caixa, pasta), []).append(MensagemBruta(mime, thread))

    def avariar(self, caixa: str) -> None:
        self._avariadas.add(caixa)

    def expirar_cursores(self) -> None:
        self._geracao += 1

    def ler(self, caixa: str, pasta: str, cursor: str | None) -> Lote:
        if caixa in self._avariadas:
            raise CaixaIndisponivel(f"{caixa} indisponível")
        inicio = 0
        if cursor is not None:
            geracao, inicio = (int(x) for x in cursor.split(":"))
            if geracao != self._geracao:
                raise CursorExpirado(cursor)
        todas = self._pastas.get((caixa, pasta), [])
        fim = min(len(todas), inicio + self._por_lote)
        return Lote(tuple(todas[inicio:fim]), f"{self._geracao}:{fim}", fim < len(todas))


def email_falso(*, mid: str = "<m@clube>", de: str = "carla@clube.pt", para: str = "comercial@lacatoni.pt",
                assunto: str = "Pedido", corpo: str = "Bom dia", in_reply_to: str | None = None,
                referencias: Sequence[str] = (), anexos: Sequence[tuple[str, str, bytes]] = (),
                auth: str | None = "", auth_injetado: str | None = None, html: str | None = None,
                extra: Mapping[str, str] | None = None) -> bytes:
    """MIME de teste e de demonstração. `auth=""` dá um DMARC válido; `auth=None` não põe o cabeçalho."""
    m = EmailMessage()
    m["From"] = de
    m["To"] = para
    m["Subject"] = assunto
    if mid:
        m["Message-ID"] = mid
    if in_reply_to:
        m["In-Reply-To"] = in_reply_to
    if referencias:
        m["References"] = " ".join(referencias)
    if auth == "":
        auth = f"mx.lacatoni.pt; spf=pass; dkim=pass; dmarc=pass header.from={parseaddr(de)[1].rsplit('@', 1)[-1]}"
    if auth is not None:
        m["Authentication-Results"] = auth
    if auth_injetado:
        m["Authentication-Results"] = auth_injetado
    for chave, valor in (extra or {}).items():
        m[chave] = valor
    if html is not None:
        m.set_content(html, subtype="html")
    else:
        m.set_content(corpo)
    for nome, tipo, conteudo in anexos:
        principal, _, sub = tipo.partition("/")
        m.add_attachment(conteudo, maintype=principal, subtype=sub, filename=nome)
    return bytes(m)
