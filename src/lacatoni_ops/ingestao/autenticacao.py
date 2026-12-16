"""PE-315: o remetente está autenticado? Lê `Authentication-Results`.

Só conta o **primeiro** cabeçalho: o servidor que recebe acrescenta o seu por cima, e um remetente
pode trazer um falso mais abaixo. Exige DMARC `pass` para o domínio do From (o DMARC já implica SPF
ou DKIM alinhados). Falha fechado: sem cabeçalho, não está autenticado.

Limite: se o servidor de correio não acrescentasse o seu cabeçalho, o primeiro seria o do remetente.
Confirmar com uma caixa real quando existir o adaptador (PE-003)."""
from __future__ import annotations

import re
from collections.abc import Sequence

_COMENTARIO = re.compile(r"\([^()]*\)")


def autenticar(cabecalhos: Sequence[str], remetente: str, *, authserv_id: str | None = None) -> tuple[bool, str]:
    if not remetente:
        return False, "From em falta ou ambíguo"
    if not cabecalhos:
        return False, "sem Authentication-Results"
    valor = cabecalhos[0]
    while (novo := _COMENTARIO.sub(" ", valor)) != valor:
        valor = novo
    partes = [p.strip().lower() for p in valor.split(";")]
    if authserv_id and partes[0].split()[:1] != [authserv_id.lower()]:
        return False, "Authentication-Results de um servidor desconhecido"
    dmarc = [p for p in partes if re.match(r"dmarc\s*=", p)]
    if len(dmarc) != 1 or not re.match(r"dmarc\s*=\s*pass\b", dmarc[0]):
        return False, "DMARC não passou"
    dominio = re.search(r"\bheader\.from\s*=\s*([^\s;]+)", dmarc[0])
    if not dominio or dominio.group(1) != remetente.rsplit("@", 1)[-1].lower():
        return False, "DMARC de um domínio diferente do From"
    return True, ""
