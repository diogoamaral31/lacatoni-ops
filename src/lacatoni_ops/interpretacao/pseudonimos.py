"""Dados pessoais fora do pedido ao LLM (5.D): nomes conhecidos, contactos e assinatura.

Reversível: cada valor vira `[[Pn]]` e repõe-se na resposta. Limite conhecido: um nome escrito só
no texto livre, que não venha nas linhas nem na versão, não é detetado (ver TODO-BLOQUEADOS)."""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from lacatoni_ops.platform.observabilidade import PADROES_PII

_ASSINATURA = re.compile(r"^\s*(--\s*$|(com os )?(melhores )?cumprimentos\b|atenciosamente\b|com os melhores\b)", re.I)
_LINHAS_DE_ASSINATURA = 8
_TOKEN = re.compile(r"\[\[P\d+\]\]")


def sem_assinatura(texto: str) -> str:
    linhas = texto.splitlines()
    for i, linha in enumerate(linhas):
        if _ASSINATURA.match(linha) and len(linhas) - i - 1 <= _LINHAS_DE_ASSINATURA:
            return "\n".join(linhas[:i]).rstrip()
    return texto


class Pseudonimizador:
    def __init__(self, nomes: Iterable[str]) -> None:
        completos = list(dict.fromkeys(n.strip() for n in nomes if len(n.strip()) >= 2))
        partes = [p for n in completos if " " in n for p in n.split() if len(p) >= 3]
        self.mapa: dict[str, str] = {}
        self._tokens: dict[str, str] = {}
        ordem = completos + [p for p in dict.fromkeys(partes) if p not in completos]
        for n in ordem:
            self._token(n)
        self._nomes = [(re.compile(rf"(?<!\w){re.escape(n)}(?!\w)", re.I), self._tokens[n.lower()])
                       for n in sorted(ordem, key=len, reverse=True)]

    def _token(self, valor: str) -> str:
        chave = valor.lower()
        if chave not in self._tokens:
            token = f"[[P{len(self._tokens) + 1}]]"
            self._tokens[chave] = token
            self.mapa[token] = valor
        return self._tokens[chave]

    def aplicar(self, texto: str) -> str:
        for padrao, _ in PADROES_PII:            # contactos primeiro: um email pode conter um nome
            texto = padrao.sub(lambda m: self._token(m.group(0)), texto)
        for nome, token in self._nomes:
            texto = nome.sub(token, texto)
        return texto


def repor(texto: str, mapa: Mapping[str, str]) -> str:
    return _TOKEN.sub(lambda m: mapa.get(m.group(0), m.group(0)), texto)


def pseudonimizar(texto: str, nomes: Iterable[str]) -> tuple[str, dict[str, str]]:
    p = Pseudonimizador(nomes)
    return p.aplicar(sem_assinatura(texto)), p.mapa
