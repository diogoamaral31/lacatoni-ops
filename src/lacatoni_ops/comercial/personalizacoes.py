"""Validação de personalizações (PE-116, C09): nomes e números contra as quantidades por tamanho.

Uma divergência não impede gravar, mas impede enviar; só se levanta corrigindo. Números repetidos
na mesma proposta dão aviso, nunca bloqueio."""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from .diff import LinhaSnapshot

POR_PECA = ("NOME", "NUMC")   # uma por peça (NOME = nome, NUMC = número de cor); PUBC e afins não contam


@dataclass(frozen=True)
class Divergencia:
    linha_key: str
    codigo: str
    esperado: int
    encontrado: int

    def __str__(self) -> str:
        return f"{self.linha_key}: {self.codigo} {self.encontrado} != quantidade {self.esperado}"


@dataclass(frozen=True)
class Aviso:
    codigo: str
    valor: str
    linhas: tuple[str, ...]


@dataclass
class RelatorioPersonalizacoes:
    divergencias: list[Divergencia] = field(default_factory=list)
    avisos: list[Aviso] = field(default_factory=list)

    @property
    def bloqueia_envio(self) -> bool:
        return bool(self.divergencias)


def validar_personalizacoes(linhas: Iterable[LinhaSnapshot]) -> RelatorioPersonalizacoes:
    r = RelatorioPersonalizacoes()
    numeros: dict[str, list[str]] = {}
    for linha in sorted(linhas, key=lambda x: x.linha_key):
        contagem = Counter(p.codigo for p in linha.personalizacoes)
        for codigo in POR_PECA:
            # só se valida o código que a linha usa; sem NOME nem NUMC não há nada a comparar
            if contagem and any(contagem[c] for c in POR_PECA) and contagem[codigo] != linha.qtd:
                r.divergencias.append(Divergencia(linha.linha_key, codigo, linha.qtd, contagem[codigo]))
        for p in linha.personalizacoes:
            if p.codigo == "NUMC":
                numeros.setdefault(p.valor, []).append(linha.linha_key)
    for valor, onde in sorted(numeros.items()):
        if len(onde) > 1:
            r.avisos.append(Aviso("NUMC", valor, tuple(onde)))
    return r
