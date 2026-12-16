"""Dados pessoais fora do pedido ao LLM (5.D): nomes, contactos e assinatura.

Reversível: cada valor vira `[[Pn]]` e repõe-se na resposta. Além dos nomes conhecidos, esconde os
que só aparecem no texto livre, por heurística: palavra com maiúscula fora do vocabulário comum, nome
próprio conhecido (mesmo em minúsculas) ou o que vem depois de "nome:". Na dúvida esconde. Limites:
um nome invulgar em minúsculas e fora de contexto passa, tal como um apelido igual a uma palavra do
catálogo (ver TODO-BLOQUEADOS)."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping

from lacatoni_ops.platform.observabilidade import PADROES_PII

from .vocabulario import COMUNS, NOMES

_ASSINATURA = re.compile(r"^\s*(--\s*$|(com os )?(melhores )?cumprimentos\b|atenciosamente\b|com os melhores\b)", re.I)
_LINHAS_DE_ASSINATURA = 8
_TOKEN = re.compile(r"\[\[P\d+\]\]")
_PALAVRA = re.compile(r"\[\[P\d+\]\]|\w+(?:[-'’]\w+)*")
_DEPOIS_DE_NOME = re.compile(r"\bnomes?\b[^\n.!?;:=]*?(?::|=|\bé\b|\bsão\b)([^\n.!?;]*)", re.I)


def _simples(palavra: str) -> str:
    return unicodedata.normalize("NFKD", palavra).encode("ascii", "ignore").decode().lower()


def sem_assinatura(texto: str) -> str:
    linhas = texto.splitlines()
    for i, linha in enumerate(linhas):
        if _ASSINATURA.match(linha) and len(linhas) - i - 1 <= _LINHAS_DE_ASSINATURA:
            return "\n".join(linhas[:i]).rstrip()
    return texto


class Pseudonimizador:
    def __init__(self, nomes: Iterable[str], mantem: Iterable[str] = ()) -> None:
        """`mantem`: palavras do catálogo (cores, tamanhos) que nunca são nomes."""
        self._catalogo = {_simples(p) for texto in mantem for p in texto.split()}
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
        return self._esconder_desconhecidos(texto)

    def _do_catalogo(self, s: str) -> bool:
        cores = len(s) == 4 and s[:2] in self._catalogo and s[2:] in self._catalogo   # CCCC: duas cores
        return s in self._catalogo or cores

    def _comum(self, s: str) -> bool:
        return (s in COMUNS or (s.endswith("s") and s[:-1] in COMUNS) or self._do_catalogo(s)
                or all(parte in COMUNS for parte in s.split("-")))

    def _esconder_desconhecidos(self, texto: str) -> str:
        zonas = [m.span(1) for m in _DEPOIS_DE_NOME.finditer(texto)]
        saida: list[str] = []
        fim = 0
        nome_acaba_em = -1                 # onde acabou o último nome escondido, para apanhar o apelido
        for m in _PALAVRA.finditer(texto):
            palavra = m.group(0)
            if palavra.startswith("[["):
                nome_acaba_em = m.end()
                continue
            if len(palavra) < 2 or any(c.isdigit() for c in palavra):
                continue
            s = _simples(palavra)
            maiuscula = palavra[0].isupper()
            apelido = (maiuscula and nome_acaba_em >= 0 and texto[nome_acaba_em:m.start()].strip(" ") == ""
                       and not self._do_catalogo(s) and not s.startswith("x"))     # XL, XXL a seguir a um nome
            em_nome = any(a <= m.start() < b for a, b in zonas)
            if not ((s in NOMES and not self._do_catalogo(s)) or apelido
                    or ((maiuscula or em_nome) and not self._comum(s))):
                continue
            saida += [texto[fim:m.start()], self._token(palavra)]
            fim = nome_acaba_em = m.end()
        return "".join([*saida, texto[fim:]])


def repor(texto: str, mapa: Mapping[str, str]) -> str:
    return _TOKEN.sub(lambda m: mapa.get(m.group(0), m.group(0)), texto)


def pseudonimizar(texto: str, nomes: Iterable[str], mantem: Iterable[str] = ()) -> tuple[str, dict[str, str]]:
    p = Pseudonimizador(nomes, mantem)
    return p.aplicar(sem_assinatura(texto)), p.mapa
