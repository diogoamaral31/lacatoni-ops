"""PE-304: pré-filtro por regras. O filtrado não vai ao LLM mas continua visível e recuperável.

Os sinais fortes (resposta automática, relatório de entrega) filtram sempre. Os fracos (cabeçalhos
de lista) só filtram quem não conhecemos: um cliente cujo servidor os acrescenta nunca é filtrado."""
from __future__ import annotations

from collections.abc import Mapping, Sequence


def motivo_de_filtro(cabecalhos: Mapping[str, Sequence[str]], remetente: str, *, conhecido: bool) -> str:
    def v(nome: str) -> str:
        return " ".join(cabecalhos.get(nome, ())).strip().lower()

    if (auto := v("auto-submitted")) and not auto.startswith("no"):
        return "resposta automática"
    if v("x-autoreply") or v("x-autorespond") or v("precedence") == "auto_reply":
        return "resposta automática"
    if v("content-type").startswith("multipart/report") or remetente.split("@")[0] in ("mailer-daemon", "postmaster"):
        return "relatório de entrega"
    if not conhecido and (v("precedence") in ("bulk", "list", "junk") or v("list-id") or v("list-unsubscribe")):
        return "lista de distribuição ou newsletter"
    return ""
