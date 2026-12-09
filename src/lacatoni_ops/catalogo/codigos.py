"""Estrutura dos códigos de artigo (arquitetura 3.3): `AA XX 012 MM CCCC TT` (15 caracteres).

Funções puras. Servem a engenharia reversa dos SKUs do Sage (PE-006), a carga dos catálogos
(PE-102) e o gerador (PE-114)."""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

COMPRIMENTO = 15
_ALNUM = re.compile(r"^[A-Z0-9]+$")


@dataclass(frozen=True)
class Segmentos:
    aa: str       # ano civil da encomenda (pos. 1-2)
    xx: str       # prefixo (cliente ou catálogo) (3-4)
    molde: str    # 3 dígitos (5-7)
    malha: str    # (8-9)
    cor: str      # CC + CC (10-13)
    tamanho: str  # (14-15)

    @property
    def cores(self) -> tuple[str, str]:
        return self.cor[:2], self.cor[2:]

    # os 4 níveis da hierarquia (D12)
    @property
    def pai(self) -> str:
        return f"{self.aa}{self.xx}{self.molde}"

    @property
    def nivel_malha(self) -> str:
        return self.pai + self.malha

    @property
    def nivel_cor(self) -> str:
        return self.nivel_malha + self.cor

    @property
    def sku(self) -> str:
        return self.nivel_cor + self.tamanho


def montar(aa: str, xx: str, molde: str, malha: str, cor: str, tamanho: str) -> str:
    codigo = f"{aa}{xx}{molde}{malha}{cor}{tamanho}"
    if len(codigo) != COMPRIMENTO:
        raise ValueError(f"código com {len(codigo)} caracteres (esperado {COMPRIMENTO})")
    return codigo


def decompor(codigo: str) -> Segmentos | None:
    """None se o código não tiver a forma de 15 caracteres alfanuméricos maiúsculos."""
    if len(codigo) != COMPRIMENTO or not _ALNUM.match(codigo):
        return None
    return Segmentos(codigo[0:2], codigo[2:4], codigo[4:7], codigo[7:9], codigo[9:13], codigo[13:15])


@dataclass(frozen=True)
class Classificacao:
    conforme: bool
    motivos: tuple[str, ...] = ()


def classificar(codigo: str, *, ano_max: int = 99) -> Classificacao:
    """Conforme = segue a regra 3.3. Os motivos explicam cada desvio (PE-006)."""
    codigo = codigo.strip()
    motivos: list[str] = []
    if len(codigo) != COMPRIMENTO:
        motivos.append(f"comprimento {len(codigo)} != {COMPRIMENTO}")
    if not codigo or not _ALNUM.match(codigo):
        motivos.append("caracteres fora de [A-Z0-9]")
    seg = decompor(codigo)
    if seg is not None:
        if not seg.aa.isdigit() or int(seg.aa) > ano_max:
            motivos.append("AA não é um ano")
        if not seg.molde.isdigit():
            motivos.append("molde não numérico")
    return Classificacao(not motivos, tuple(motivos))


@dataclass
class Analise:
    total: int = 0
    conformes: int = 0
    motivos: Counter[str] = field(default_factory=Counter)
    exemplos: dict[str, list[str]] = field(default_factory=dict)
    frequencias: dict[str, Counter[str]] = field(default_factory=lambda: {
        s: Counter() for s in ("aa", "xx", "molde", "malha", "cor", "tamanho")})

    @property
    def pct_conformes(self) -> float:
        return 100 * self.conformes / self.total if self.total else 0.0


def analisar(codigos: Iterable[str], *, max_exemplos: int = 5) -> Analise:
    """Classifica todos os artigos e conta os valores distintos de cada segmento (para revisão
    humana antes de carregar os catálogos)."""
    a = Analise()
    for bruto in codigos:
        codigo = bruto.strip()
        a.total += 1
        c = classificar(codigo)
        if c.conforme:
            a.conformes += 1
            seg = decompor(codigo)
            for nome in a.frequencias:
                a.frequencias[nome][getattr(seg, nome) if seg else ""] += 1
        for m in c.motivos:
            a.motivos[m] += 1
            ex = a.exemplos.setdefault(m, [])
            if len(ex) < max_exemplos:
                ex.append(codigo)
    return a
