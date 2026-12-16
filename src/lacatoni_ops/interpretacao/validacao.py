"""PE-308: validação determinística do que o interpretador devolve. Funções puras.

Nenhuma operação inválida é aplicável e cada uma diz porquê. Os números e os nomes têm de estar no
texto do cliente (ou nas linhas extraídas do anexo): o modelo não os pode inventar. O artigo (SKU
existente e tamanho no molde) verifica-se pela função que o serviço passa."""
from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal
from typing import Any

from lacatoni_ops.comercial import LinhaSnapshot, Personalizacao, validar_personalizacoes
from lacatoni_ops.ingestao import LinhaExtraida

from .contrato import OperacaoSugerida, Sugestao

# (linha_key ou None se for nova, cor, tamanho) -> motivo de recusa, ou ""
VerificadorArtigo = Callable[[str | None, str, str], str]
QUANTIDADE_MAX = 100_000
QUANTIDADE_ATIPICA = 500
_EXTENSO = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "três": 3, "quatro": 4, "cinco": 5, "seis": 6,
            "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "treze": 13, "catorze": 14,
            "quatorze": 14, "quinze": 15, "dezasseis": 16, "dezassete": 17, "dezoito": 18, "dezanove": 19,
            "vinte": 20}
_TOTAL = re.compile(r"\btotal\s*(?:de|:|=)?\s*(\d+)", re.I)


@dataclass(frozen=True)
class ResultadoOperacao:
    indice: int
    tipo: str
    linha_key: str | None
    valida: bool
    motivo: str = ""


@dataclass(frozen=True)
class Relatorio:
    operacoes: tuple[ResultadoOperacao, ...]
    problemas: tuple[str, ...]
    avisos: tuple[str, ...]
    operacoes_aplicaveis: tuple[OperacaoSugerida, ...]
    linhas: Mapping[str, LinhaSnapshot] = field(default_factory=dict)   # como ficariam (não se grava)

    @property
    def aplicavel(self) -> bool:
        return not self.problemas and all(o.valida for o in self.operacoes)

    def como_dict(self) -> dict[str, Any]:
        return {"aplicavel": self.aplicavel, "operacoes": [asdict(o) for o in self.operacoes],
                "problemas": list(self.problemas), "avisos": list(self.avisos)}


@dataclass
class _Estado:
    """As linhas como ficariam depois das operações válidas já vistas."""

    base: Mapping[str, LinhaSnapshot]
    linhas: dict[str, LinhaSnapshot]
    vistas: set[tuple[str, str]] = field(default_factory=set)
    removidas: set[str] = field(default_factory=set)
    alteradas: set[str] = field(default_factory=set)
    tocadas: set[str] = field(default_factory=set)


def _numeros_do_texto(texto: str) -> set[int]:
    valores = {int(x) for x in re.findall(r"\d+", texto)}
    valores |= {int(re.sub(r"[. ]", "", x)) for x in re.findall(r"\d{1,3}(?:[. ]\d{3})+", texto)}
    valores |= {_EXTENSO[p] for p in re.findall(r"\w+", texto.lower()) if p in _EXTENSO}
    return valores


def _no_texto(valor: str, texto: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(valor)}(?!\w)", texto, re.I) is not None


def _cor_conhecida(cor: str, cores: Collection[str]) -> bool:
    """A mesma regra do gerador de SKU: duas cores de 2 caracteres (principal e secundária)."""
    return len(cor) == 4 and cor[:2] in cores and cor[2:] in cores


def _motivo_da_linha(op: OperacaoSugerida, e: _Estado) -> str:
    key = op.linha_key
    if op.tipo == "acrescentar":
        return "a chave da linha nova já está usada" if key and key in e.linhas else ""
    if not key or key not in e.base:
        return "a linha não existe na versão"
    if (op.tipo, key) in e.vistas:
        return "operação repetida"
    if key in e.removidas:
        return "a linha já é removida por outra operação"
    if op.tipo == "remover" and key in e.alteradas:
        return "a linha é alterada e removida ao mesmo tempo"
    return ""


def _motivo_dos_valores(op: OperacaoSugerida, e: _Estado, cores: Collection[str], tamanhos: Collection[str],
                        numeros: set[int], artigo: VerificadorArtigo | None) -> str:
    nova = op.tipo == "acrescentar"
    if (nova or op.tipo == "alterar_tamanho") and not op.tamanho:
        return "falta o tamanho"
    if (nova or op.tipo == "alterar_tamanho") and (op.tamanho or "").upper() not in tamanhos:
        return "tamanho desconhecido no catálogo"
    if (nova or op.tipo == "alterar_cor") and not op.cor:
        return "falta a cor"
    if (nova or op.tipo == "alterar_cor") and not _cor_conhecida((op.cor or "").upper(), cores):
        return "cor desconhecida: são duas cores do catálogo (CCCC)"
    if nova or op.tipo == "alterar_quantidade":
        q = op.quantidade
        if q is None:
            return "falta a quantidade"
        if q != int(q) or not 0 < q <= QUANTIDADE_MAX:
            return "a quantidade tem de ser inteira e positiva"
        if int(q) not in numeros:
            return f"a quantidade {int(q)} não aparece no texto do cliente"
    if nova:
        chave = ((op.cor or "").upper(), (op.tamanho or "").upper())
        if repetida := next((k for k, x in e.linhas.items() if (x.cor, x.tamanho) == chave), None):
            return f"já existe a linha {repetida} com esta cor e tamanho"
    if artigo and op.tipo in ("acrescentar", "alterar_tamanho", "alterar_cor"):
        atual = None if nova else e.linhas[op.linha_key or ""]
        cor = (op.cor or (atual.cor if atual else "")).upper()
        tamanho = (op.tamanho or (atual.tamanho if atual else "")).upper()
        return artigo(None if nova else op.linha_key, cor, tamanho)
    return ""


def _aplicar(op: OperacaoSugerida, key: str, e: _Estado) -> None:
    qtd = int(op.quantidade or 0)
    cor, tamanho = (op.cor or "").upper(), (op.tamanho or "").upper()
    if op.tipo == "acrescentar":
        e.linhas[key] = LinhaSnapshot(key, None, None, cor, tamanho, qtd, Decimal(0))
        e.tocadas.add(key)
        return
    e.vistas.add((op.tipo, key))
    if op.tipo == "remover":
        e.removidas.add(key)
        del e.linhas[key]
        return
    e.alteradas.add(key)
    e.tocadas.add(key)
    if op.tipo == "alterar_quantidade":
        e.linhas[key] = replace(e.linhas[key], qtd=qtd)
    elif op.tipo == "alterar_tamanho":
        e.linhas[key] = replace(e.linhas[key], tamanho=tamanho)
    else:
        e.linhas[key] = replace(e.linhas[key], cor=cor)


def _personalizar(sugestao: Sugestao, e: _Estado, fonte: str) -> list[str]:
    problemas: list[str] = []
    novas: dict[str, list[Personalizacao]] = {}
    for p in sugestao.personalizacoes:
        if p.linha_key not in e.linhas:
            problemas.append(f"personalização para uma linha que não existe: {p.linha_key}")
        elif not _no_texto(p.valor, fonte):
            problemas.append(f"a personalização '{p.valor}' não aparece no texto do cliente")
        else:
            novas.setdefault(p.linha_key, []).append(Personalizacao(p.codigo.upper(), p.valor))
    for key, pers in novas.items():
        e.linhas[key] = replace(e.linhas[key], personalizacoes=tuple(pers))
        e.tocadas.add(key)
    tocadas = [e.linhas[k] for k in sorted(e.tocadas & set(e.linhas))]
    return problemas + [str(d) for d in validar_personalizacoes(tocadas).divergencias]


def _total(sugestao: Sugestao, e: _Estado, texto: str, numeros: set[int]) -> list[str]:
    declarado = sugestao.total_declarado
    if declarado is None and (m := _TOTAL.search(texto)):
        declarado = int(m.group(1))
    if declarado is None:
        return []
    if declarado not in numeros:
        return [f"o total {declarado} não aparece no texto do cliente"]
    soma = sum(x.qtd for x in e.linhas.values())
    if soma != declarado:
        return [f"a soma das quantidades ({soma}) não bate com o total declarado ({declarado})"]
    return []


def validar(sugestao: Sugestao, base: Mapping[str, LinhaSnapshot], *, texto_fonte: str,
            cores: Collection[str], tamanhos: Collection[str],
            linhas_extraidas: Sequence[LinhaExtraida] = (), maximo_historico: int = 0,
            artigo: VerificadorArtigo | None = None) -> Relatorio:
    anexo = " ".join(f"{x.tamanho} {x.cor} {x.quantidade} {x.nome} {x.numero}" for x in linhas_extraidas)
    fonte = f"{texto_fonte}\n{anexo}"
    numeros = _numeros_do_texto(fonte)
    estado = _Estado(base, dict(base))
    resultados: list[ResultadoOperacao] = []
    aplicaveis: list[OperacaoSugerida] = []
    avisos: list[str] = []
    for i, op in enumerate(sugestao.operacoes):
        motivo = _motivo_da_linha(op, estado) or _motivo_dos_valores(
            op, estado, cores, tamanhos, numeros, artigo)
        resultados.append(ResultadoOperacao(i, op.tipo, op.linha_key, not motivo, motivo))
        if motivo:
            continue
        key = op.linha_key or f"nova{i}"
        if op.quantidade is not None and op.quantidade > max(QUANTIDADE_ATIPICA, 10 * maximo_historico):
            avisos.append(f"{key}: quantidade {int(op.quantidade)} muito acima do habitual")
        aplicaveis.append(op)
        _aplicar(op, key, estado)
    problemas = _personalizar(sugestao, estado, fonte) + _total(sugestao, estado, texto_fonte, numeros)
    return Relatorio(tuple(resultados), tuple(problemas), tuple(avisos), tuple(aplicaveis), estado.linhas)
