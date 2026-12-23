"""Fonte de correio IMAP (PE-301): o correio da Lacatoni é um servidor próprio. Implementa a porta `FonteCorreio`
sobre o leitor IMAP partilhado; o worker não sabe que é IMAP."""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Any

from lacatoni_ops.platform.imap import ImapIndisponivel, LeitorIMAP, UidValidityMudou, imap_do_ambiente

from .fonte import CaixaIndisponivel, CursorExpirado, Lote, MensagemBruta


class FonteIMAP:
    def __init__(self, abrir: Callable[[str], Any], *, por_lote: int = 200) -> None:
        self._abrir = abrir                       # caixa -> ligação imaplib autenticada
        self._por_lote = por_lote

    def ler(self, caixa: str, pasta: str, cursor: str | None) -> Lote:
        try:
            msgs, seguinte, ha_mais = LeitorIMAP(lambda: self._abrir(caixa)).ler(pasta, cursor, self._por_lote)
        except UidValidityMudou as exc:
            raise CursorExpirado(str(exc)) from None
        except ImapIndisponivel as exc:
            raise CaixaIndisponivel(f"{caixa}: {exc}") from None
        return Lote(tuple(MensagemBruta(m) for m in msgs), seguinte, ha_mais)


def fonte_imap_do_ambiente(env: Mapping[str, str] | None = None) -> FonteIMAP:
    para = imap_do_ambiente(env if env is not None else os.environ)
    return FonteIMAP(lambda caixa: para(caixa)())
