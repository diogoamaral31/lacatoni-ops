"""Leitura IMAP por UID, partilhada pela ingestão e pelo canal de email (o correio da Lacatoni é um servidor IMAP
próprio). Só leitura: a pasta abre-se com EXAMINE (`readonly=True`) e o corpo pede-se com `BODY.PEEK[]`, por isso
nada fica marcado como lido. O cursor é `UIDVALIDITY:último UID`: se a pasta for recriada, o UIDVALIDITY muda e o
cursor deixa de valer."""
from __future__ import annotations

import imaplib
import re
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .segredos import ler_segredo


class ImapIndisponivel(Exception):
    pass


class UidValidityMudou(Exception):
    pass


def citar(pasta: str) -> str:
    """O `imaplib` não põe aspas: uma pasta com espaços partia o comando."""
    return '"' + pasta.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _ok(resposta: tuple[str, Any], o_que: str) -> Any:
    tipo, dados = resposta
    if tipo != "OK":
        raise ImapIndisponivel(f"{o_que}: {tipo} {dados!r}"[:300])
    return dados


@dataclass
class LeitorIMAP:
    abrir: Callable[[], Any]              # ligação imaplib já autenticada

    def ler(self, pasta: str, cursor: str | None, limite: int = 200) -> tuple[list[bytes], str, bool]:
        """(mensagens MIME pela ordem dos UIDs, cursor seguinte, há mais)."""
        try:
            conn = self.abrir()
        except (imaplib.IMAP4.error, OSError) as exc:
            raise ImapIndisponivel(f"sem ligação IMAP ({type(exc).__name__})") from None
        try:
            estado = _ok(conn.status(citar(pasta), "(UIDVALIDITY)"), f"pasta {pasta}")
            m = re.search(rb"UIDVALIDITY (\d+)", estado[0] or b"")
            if not m:
                raise ImapIndisponivel(f"o servidor não deu o UIDVALIDITY de {pasta}")
            validade, ultimo = int(m.group(1)), 0
            if cursor:
                v, _, u = cursor.partition(":")
                if int(v) != validade:
                    raise UidValidityMudou(cursor)
                ultimo = int(u)
            _ok(conn.select(citar(pasta), readonly=True), f"pasta {pasta}")
            achados = _ok(conn.uid("SEARCH", None, f"UID {ultimo + 1}:*"), "pesquisa")
            uids = sorted(u for u in (int(x) for x in (achados[0] or b"").split()) if u > ultimo)
            lote = uids[:limite]
            msgs: list[bytes] = []
            if lote:
                por_uid: dict[int, bytes] = {}
                for parte in _ok(conn.uid("FETCH", ",".join(map(str, lote)), "(UID BODY.PEEK[])"), "leitura"):
                    if isinstance(parte, tuple):
                        achado = re.search(rb"UID (\d+)", parte[0])
                        if achado:
                            por_uid[int(achado.group(1))] = bytes(parte[1])
                msgs = [por_uid[u] for u in lote if u in por_uid]
            return msgs, f"{validade}:{lote[-1] if lote else ultimo}", len(uids) > limite
        except (imaplib.IMAP4.error, OSError) as exc:
            raise ImapIndisponivel(f"o servidor IMAP falhou ({type(exc).__name__}: {exc})"[:300]) from None
        finally:
            try:
                conn.logout()
            except (imaplib.IMAP4.error, OSError):
                pass


def _obrigatorio(env: Mapping[str, str], nome: str) -> str:
    valor = (env.get(nome) or "").strip()
    if not valor:
        raise ValueError(f"{nome} em falta")
    return valor


def senha_do_correio(env: Mapping[str, str], utilizador: str) -> str:
    """`LACATONI_EMAIL_SENHA_<CAIXA>` (uma por caixa: letras e números em maiúsculas) ou `LACATONI_EMAIL_SENHA`; do
    ambiente ou de `…_FILE`. Nunca de um ficheiro do repositório."""
    proprio = "LACATONI_EMAIL_SENHA_" + re.sub(r"[^A-Z0-9]", "_", utilizador.upper())
    senha = ler_segredo(proprio, env) or ler_segredo("LACATONI_EMAIL_SENHA", env)
    if not senha:
        raise ValueError("LACATONI_EMAIL_SENHA em falta")
    return senha


def imap_do_ambiente(env: Mapping[str, str]) -> Callable[[str], Callable[[], Any]]:
    """Para cada caixa (o endereço é o utilizador), uma função que abre a ligação IMAP por TLS e autentica.
    `LACATONI_IMAP_HOST`, `LACATONI_IMAP_PORTA` (993). Valida já a configuração; não liga."""
    host = _obrigatorio(env, "LACATONI_IMAP_HOST")
    porta = int(env.get("LACATONI_IMAP_PORTA") or 993)
    senha_do_correio(env, "")                     # falha já se não houver nenhuma

    def para(caixa: str) -> Callable[[], Any]:
        def abrir() -> Any:
            conn = imaplib.IMAP4_SSL(host, porta, ssl_context=ssl.create_default_context(), timeout=30)
            conn.login(caixa, senha_do_correio(env, caixa))
            return conn
        return abrir
    return para
