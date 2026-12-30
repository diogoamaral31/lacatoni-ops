"""Diff entre versões, por `linha_key` (PE-105). Funções puras."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class Personalizacao:
    codigo: str
    valor: str


@dataclass(frozen=True)
class LinhaSnapshot:
    """Conteúdo de uma linha. A ordem de apresentação NÃO faz parte do conteúdo; a das
    personalizações faz (a Bridge escreve-as por ordem)."""

    linha_key: str
    sku_id: int | None
    pedido_artigo_id: int | None
    cor: str
    tamanho: str
    qtd: int
    preco_unit: Decimal
    personalizacoes: tuple[Personalizacao, ...] = ()
    maquete_versao_id: int | None = None


Snapshot = Mapping[str, LinhaSnapshot]
_CAMPOS = tuple(f.name for f in fields(LinhaSnapshot) if f.name != "linha_key")


@dataclass(frozen=True)
class LinhaAlterada:
    linha_key: str
    campos: dict[str, tuple[Any, Any]]   # campo -> (antes, depois)
    linha: str = field(default="", compare=False)      # como uma pessoa a reconhece: cor e tamanho


@dataclass(frozen=True)
class Diff:
    acrescentadas: tuple[LinhaSnapshot, ...] = ()
    removidas: tuple[LinhaSnapshot, ...] = ()
    alteradas: tuple[LinhaAlterada, ...] = ()

    @property
    def vazio(self) -> bool:
        return not (self.acrescentadas or self.removidas or self.alteradas)


def diff(a: Snapshot, b: Snapshot) -> Diff:
    """Diferenças de `a` (versão N) para `b` (N+1), ordenadas por `linha_key`."""
    acrescentadas = tuple(b[k] for k in sorted(b.keys() - a.keys()))
    removidas = tuple(a[k] for k in sorted(a.keys() - b.keys()))
    alteradas: list[LinhaAlterada] = []
    for k in sorted(a.keys() & b.keys()):
        antes, depois = a[k], b[k]
        campos = {c: (getattr(antes, c), getattr(depois, c)) for c in _CAMPOS
                  if getattr(antes, c) != getattr(depois, c)}
        if campos:
            alteradas.append(LinhaAlterada(k, campos, f"{depois.cor} {depois.tamanho}"))
    return Diff(acrescentadas, removidas, tuple(alteradas))


def aplicar(d: Diff, base: Snapshot) -> dict[str, LinhaSnapshot]:
    """`aplicar(diff(N, N+1), N) == N+1`. Recusa um diff aplicado sobre a base errada."""
    resultado = dict(base)
    for linha in d.removidas:
        if linha.linha_key not in resultado:
            raise ValueError(f"linha removida não existe na base: {linha.linha_key}")
        del resultado[linha.linha_key]
    for linha in d.acrescentadas:
        if linha.linha_key in resultado:
            raise ValueError(f"linha acrescentada já existe na base: {linha.linha_key}")
        resultado[linha.linha_key] = linha
    for alt in d.alteradas:
        atual = resultado.get(alt.linha_key)
        if atual is None:
            raise ValueError(f"linha alterada não existe na base: {alt.linha_key}")
        for campo, (antes, _) in alt.campos.items():
            if getattr(atual, campo) != antes:
                raise ValueError(f"valor 'antes' de {alt.linha_key}.{campo} não bate com a base")
        resultado[alt.linha_key] = replace(atual, **{c: v[1] for c, v in alt.campos.items()})
    return resultado


def renderizar_texto(d: Diff) -> str:
    """Vista simples do diff (a interface usa a estrutura; isto serve logs e emails internos)."""
    if d.vazio:
        return "sem diferenças"
    linhas = [f"+ {x.linha_key}: {x.cor} {x.tamanho} x{x.qtd}" for x in d.acrescentadas]
    linhas += [f"- {x.linha_key}: {x.cor} {x.tamanho} x{x.qtd}" for x in d.removidas]
    for alt in d.alteradas:
        linhas.append(f"~ {alt.linha_key}")
        linhas += [f"    {c}: {a} -> {b}" for c, (a, b) in alt.campos.items()]
    return "\n".join(linhas)
