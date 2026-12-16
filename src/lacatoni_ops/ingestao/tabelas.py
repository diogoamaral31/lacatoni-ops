"""Linhas de pedido a partir de uma tabela (cabeçalho + linhas), venha de um CSV ou de um PDF.

Determinístico: os números vêm do ficheiro, nunca de um LLM. Uma linha de dados dá sempre uma linha
extraída ou um erro; nada é ignorado em silêncio. O preço, se vier, é ignorado (só conta a tabela)."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from lacatoni_ops.platform.storage import neutralizar_celula_csv

CAMPOS = ("artigo", "cor", "tamanho", "quantidade", "nome", "numero")
SINONIMOS: dict[str, frozenset[str]] = {
    "artigo": frozenset({"artigo", "referencia", "ref", "sku", "codigo", "produto", "descricao", "modelo"}),
    "cor": frozenset({"cor", "color", "colour"}),
    "tamanho": frozenset({"tamanho", "tam", "size"}),
    "quantidade": frozenset({"quantidade", "qtd", "qtde", "quant", "qty", "unidades", "un"}),
    "nome": frozenset({"nome", "nome a imprimir", "nome nas costas", "jogador", "atleta"}),
    "numero": frozenset({"numero", "num", "n", "no", "n.o", "dorsal"}),
}
QUANTIDADE_MAX = 100_000
CELULA_MAX = 200
_MILHARES = re.compile(r"^\d{1,3}(?:\.\d{3})+(?:,0+)?$")
_INTEIRO = re.compile(r"^(\d+)(?:[.,]0+)?$")


@dataclass(frozen=True)
class Mapeamento:
    colunas: Mapping[str, str]        # campo -> nome da coluna no ficheiro


@dataclass(frozen=True)
class LinhaExtraida:
    linha: int
    tamanho: str
    quantidade: int
    artigo: str = ""
    cor: str = ""
    nome: str = ""
    numero: str = ""


@dataclass(frozen=True)
class ErroLinha:
    linha: int
    motivo: str


@dataclass(frozen=True)
class Extracao:
    reconhecido: bool
    cabecalho: tuple[str, ...]
    linhas: tuple[LinhaExtraida, ...] = ()
    erros: tuple[ErroLinha, ...] = ()
    amostra: tuple[tuple[str, ...], ...] = field(default=())


def normalizar(texto: str) -> str:
    sem_acentos = unicodedata.normalize("NFKD", texto.replace("º", "o")).encode("ascii", "ignore").decode()
    return " ".join(sem_acentos.lower().strip(" .:").split())


def _suficiente(campos: Iterable[str]) -> bool:
    presentes = set(campos)
    return "tamanho" in presentes and bool(presentes & {"quantidade", "nome", "numero"})


def reconhecer(cabecalho: Sequence[str]) -> Mapeamento | None:
    colunas: dict[str, str] = {}
    for original in cabecalho:
        n = normalizar(original)
        for campo, sinonimos in SINONIMOS.items():
            if campo not in colunas and n in sinonimos:
                colunas[campo] = original
                break
    return Mapeamento(colunas) if _suficiente(colunas) else None


def validar_mapeamento(mapeamento: Mapeamento, cabecalho: Sequence[str]) -> None:
    if desconhecidos := set(mapeamento.colunas) - set(CAMPOS):
        raise ValueError(f"campos desconhecidos no mapeamento: {', '.join(sorted(desconhecidos))}")
    if em_falta := [c for c in mapeamento.colunas.values() if c not in cabecalho]:
        raise ValueError(f"colunas que o ficheiro não tem: {', '.join(em_falta)}")
    if not _suficiente(mapeamento.colunas):
        raise ValueError("o mapeamento precisa do tamanho e da quantidade (ou nome/número, uma peça por linha)")


def ler_quantidade(texto: str) -> int:
    t = texto.replace(" ", "").replace(" ", "")
    if _MILHARES.match(t):
        valor = int(t.split(",")[0].replace(".", ""))
    elif m := _INTEIRO.match(t):
        valor = int(m.group(1))
    else:
        raise ValueError(f"quantidade inválida: '{texto}'")
    if not 0 < valor <= QUANTIDADE_MAX:
        raise ValueError(f"quantidade fora dos limites (1 a {QUANTIDADE_MAX}): '{texto}'")
    return valor


def extrair_linhas(cabecalho: Sequence[str], linhas: Sequence[tuple[int, Sequence[str]]],
                   mapeamento: Mapeamento | None = None) -> Extracao:
    cab = tuple(c.strip() for c in cabecalho)
    if mapeamento is not None:
        validar_mapeamento(mapeamento, cab)
    m = mapeamento or reconhecer(cab)
    if m is None:
        return Extracao(False, cab, amostra=tuple(tuple(c) for _, c in linhas[:5]))
    indice = {campo: cab.index(coluna) for campo, coluna in m.colunas.items()}
    extraidas: list[LinhaExtraida] = []
    erros: list[ErroLinha] = []
    for numero_linha, celulas in linhas:
        v = {campo: (celulas[i].strip() if i < len(celulas) else "") for campo, i in indice.items()}
        if any(len(x) > CELULA_MAX for x in v.values()):
            erros.append(ErroLinha(numero_linha, f"célula com mais de {CELULA_MAX} caracteres"))
            continue
        if not v.get("tamanho"):
            erros.append(ErroLinha(numero_linha, "falta o tamanho"))
            continue
        try:
            qtd = ler_quantidade(v["quantidade"]) if "quantidade" in indice else 1
        except ValueError as e:
            erros.append(ErroLinha(numero_linha, str(e)))
            continue
        extraidas.append(LinhaExtraida(
            numero_linha, neutralizar_celula_csv(v["tamanho"]), qtd,
            **{c: neutralizar_celula_csv(v.get(c, "")) for c in ("artigo", "cor", "nome", "numero")}))
    return Extracao(True, cab, tuple(extraidas), tuple(erros))
