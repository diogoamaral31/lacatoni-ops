"""Gerador de SKU (PE-114): função pura, sem acesso à base de dados.

Recebe as linhas de artigos novos de uma versão aprovada, os catálogos e o que já existe, e
devolve os níveis em falta (de cima para baixo: pai, malha, cor, SKU) ou uma lista de erros.
Gera apenas as combinações cor x tamanho pedidas. Nunca inventa sufixos nem sobrescreve."""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from .codigos import Segmentos, decompor, montar

LISBOA = ZoneInfo("Europe/Lisbon")
ORDEM_NIVEIS = {"pai": 0, "malha": 1, "cor": 2, "sku": 3}


def aa_da_aprovacao(quando: datetime) -> str:
    """AA = ano civil da encomenda definitiva (D11): o da data de aprovação, em hora de Lisboa.
    Grava-se na aprovação e nunca se recalcula (C14)."""
    if quando.tzinfo is None:
        raise ValueError("datetime sem fuso horário")
    return f"{quando.astimezone(LISBOA).year % 100:02d}"


@dataclass(frozen=True)
class EntradaSku:
    linha_key: str
    prefixo: str
    molde: str
    malha: str
    cor: str        # CCCC (duas cores de 2 caracteres)
    tamanho: str


@dataclass(frozen=True)
class Catalogos:
    prefixos: frozenset[str]
    moldes: frozenset[str]
    malhas: frozenset[str]
    cores: frozenset[str]
    tamanhos: frozenset[str]


@dataclass(frozen=True)
class Existente:
    """O que já existe com um código. `componentes` são os segmentos com que foi registado na app;
    None = só existe no Sage, sem registo na app (não se pode confirmar que é o mesmo artigo)."""
    componentes: tuple[str, ...] | None


@dataclass(frozen=True)
class NivelNovo:
    nivel: str       # pai | malha | cor | sku
    codigo: str
    pai: str | None  # código do nível acima


@dataclass(frozen=True)
class ErroGeracao:
    tipo: str        # catalogo | forma | colisao | sem_registo
    mensagem: str
    linha_key: str | None = None
    codigo: str | None = None


@dataclass(frozen=True)
class Resultado:
    novos: tuple[NivelNovo, ...] = ()
    reutilizados: tuple[str, ...] = ()
    skus: Mapping[str, str] | None = None     # linha_key -> código do SKU
    erros: tuple[ErroGeracao, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.erros


def _niveis(s: Segmentos) -> list[tuple[str, str, tuple[str, ...], str | None]]:
    base = (s.aa, s.xx, s.molde)
    return [
        ("pai", s.pai, base, None),
        ("malha", s.nivel_malha, (*base, s.malha), s.pai),
        ("cor", s.nivel_cor, (*base, s.malha, s.cor), s.nivel_malha),
        ("sku", s.sku, (*base, s.malha, s.cor, s.tamanho), s.nivel_cor),
    ]


def _validar_entrada(e: EntradaSku, aa: str, c: Catalogos) -> str | None:
    if not re.fullmatch(r"[0-9]{2}", aa):
        return f"AA inválido: {aa!r}"
    for nome, valor, conjunto in (("prefixo", e.prefixo, c.prefixos), ("molde", e.molde, c.moldes),
                                  ("malha", e.malha, c.malhas), ("tamanho", e.tamanho, c.tamanhos)):
        if valor not in conjunto:
            return f"{nome} {valor!r} não existe (ou está inativo) no catálogo"
    if len(e.cor) != 4 or e.cor[:2] not in c.cores or e.cor[2:] not in c.cores:
        return f"cor {e.cor!r} inválida: esperadas duas cores de 2 caracteres presentes no catálogo"
    return None


def gerar(entradas: Iterable[EntradaSku], *, aa: str, catalogos: Catalogos,
          existentes: Mapping[str, Existente]) -> Resultado:
    erros: list[ErroGeracao] = []
    novos: dict[str, NivelNovo] = {}
    reutilizados: set[str] = set()
    skus: dict[str, str] = {}
    for e in sorted(entradas, key=lambda x: x.linha_key):
        motivo = _validar_entrada(e, aa, catalogos)
        if motivo:
            erros.append(ErroGeracao("catalogo", motivo, linha_key=e.linha_key))
            continue
        try:
            seg = decompor(montar(aa, e.prefixo, e.molde, e.malha, e.cor, e.tamanho))
        except ValueError as exc:
            erros.append(ErroGeracao("forma", str(exc), linha_key=e.linha_key))
            continue
        if seg is None:
            erros.append(ErroGeracao("forma", "código fora de [A-Z0-9]", linha_key=e.linha_key))
            continue
        for nivel, codigo, comp, pai in _niveis(seg):
            if codigo in novos or codigo in reutilizados:
                continue
            ex = existentes.get(codigo)
            if ex is None:
                novos[codigo] = NivelNovo(nivel, codigo, pai)
            elif ex.componentes is None:
                erros.append(ErroGeracao("sem_registo", "o código já existe no Sage sem registo na app: "
                                         "confirmar à mão se é o mesmo artigo", e.linha_key, codigo))
            elif ex.componentes != comp:
                erros.append(ErroGeracao("colisao", f"o código já existe com outros componentes "
                                         f"{ex.componentes} != {comp}", e.linha_key, codigo))
            else:
                reutilizados.add(codigo)   # mesmos componentes: reutilização, não colisão (C13)
        skus[e.linha_key] = seg.sku
    if erros:
        return Resultado(erros=tuple(erros))
    ordenados = sorted(novos.values(), key=lambda n: (ORDEM_NIVEIS[n.nivel], n.codigo))
    return Resultado(novos=tuple(ordenados), reutilizados=tuple(sorted(reutilizados)), skus=skus)
