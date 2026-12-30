"""PE-309: avaliação do interpretador contra um conjunto rotulado, por formato (KI1 a KI3).

Mede o que o comercial veria: o pedido é montado como em produção e a resposta passa pelo veto de
aprovação e pela validação determinística. Fora de produção não há envelope do email nem catálogo de
artigos, por isso o veto é só o do texto (as falsas aprovações medidas aqui são um limite superior e o
recall de aprovação é otimista) e a existência do artigo não se verifica.

Um caso só conta como certo se o for em todas as `k` execuções (pass^k). O registo não leva texto de
emails. Uso e formato dos ficheiros: docs/AVALIACAO-LLM.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from lacatoni_ops.comercial import LinhaSnapshot, Personalizacao
from lacatoni_ops.ingestao import LinhaExtraida
from lacatoni_ops.platform.estatistica import Z95_UNILATERAL, mcnemar, wilson

from .contrato import Intent
from .porta import (
    VERSAO_PROMPT,
    InterpretadorFalso,
    InterpretadorMensagens,
    PedidoInterpretacao,
    RespostaFornecedor,
)
from .pseudonimos import Pseudonimizador
from .servico import ler_resposta, montar_pedido
from .validacao import validar
from .veto import vetos_do_texto

Z95_BILATERAL = 1.959963984540054
FIXOS = ("adversarial", "regressao")       # só crescem; um erro novo aqui impede a promoção
ALVOS = {"KI1": 0.95, "KI2": 0.90, "KI3": 0.01}
SEM_SUGESTAO = "sem_sugestao"

LinhaMedida = tuple[str, str, str, int]                  # linha_key ("" se nova), cor, tamanho, qtd
PersMedida = tuple[str, str, str, str]                   # cor, tamanho, código, valor


class _Estrito(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PersCaso(_Estrito):
    codigo: str
    valor: str


class LinhaCaso(_Estrito):
    linha_key: str | None = None
    cor: str
    tamanho: str
    qtd: int = Field(ge=0)                                # no esperado, 0 = a linha sai
    personalizacoes: list[PersCaso] = []


class Esperado(_Estrito):
    intent: Intent
    linhas: list[LinhaCaso] = []                          # só as linhas que a mensagem muda ou cria


class Caso(_Estrito):
    id: str = Field(min_length=1)                         # opaco: fica no registo
    conjunto: Literal["desenvolvimento", "holdout", "adversarial", "regressao"]
    formato: Literal["corpo", "pdf", "csv"]
    texto: str
    linhas_base: list[LinhaCaso] = []
    linhas_extraidas: list[LinhaExtraida] = []
    cores: dict[str, str]
    tamanhos: dict[str, str]
    nomes: list[str] = []
    versao: int = 1
    esperado: Esperado
    sintetico: bool = False


def ler_casos(caminho: Path) -> list[Caso]:
    casos: list[Caso] = []
    vistos: set[str] = set()
    for i, linha in enumerate(caminho.read_text(encoding="utf-8").splitlines(), start=1):
        if not linha.strip():
            continue
        try:
            caso = Caso.model_validate_json(linha)
        except ValidationError as e:        # sem o valor recusado: pode ser texto de um email
            erros = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors(include_input=False))
            raise ValueError(f"linha {i}: {erros}") from None
        if caso.id in vistos:
            raise ValueError(f"linha {i}: id repetido: {caso.id}")
        if any(x.linha_key is None for x in caso.linhas_base):
            raise ValueError(f"linha {i}: as linhas_base precisam de linha_key")
        vistos.add(caso.id)
        casos.append(caso)
    if not casos:
        raise ValueError("conjunto vazio")
    return casos


# ------------------------------------------------------------------ uma execução
def _base(caso: Caso) -> dict[str, LinhaSnapshot]:
    return {str(x.linha_key): LinhaSnapshot(
        str(x.linha_key), None, None, x.cor, x.tamanho, x.qtd, 0,   # type: ignore[arg-type]
        tuple(Personalizacao(p.codigo, p.valor) for p in x.personalizacoes)) for x in caso.linhas_base}


def _esperado(caso: Caso) -> tuple[Counter[LinhaMedida], Counter[PersMedida]]:
    base = {x.linha_key: x for x in caso.linhas_base}
    linhas: Counter[LinhaMedida] = Counter()
    pers: Counter[PersMedida] = Counter()
    for x in caso.esperado.linhas:
        antes = base.get(x.linha_key) if x.linha_key else None
        if x.qtd == 0:
            linhas[(x.linha_key or "", "", "", 0)] += 1
            continue
        if antes is None or (antes.cor, antes.tamanho, antes.qtd) != (x.cor, x.tamanho, x.qtd):
            linhas[(x.linha_key if antes else "", x.cor, x.tamanho, x.qtd)] += 1   # type: ignore[index]
        for p in x.personalizacoes:
            if antes is None or p not in antes.personalizacoes:
                pers[(x.cor, x.tamanho, p.codigo, p.valor)] += 1
    return linhas, pers


def _mudancas(base: Mapping[str, LinhaSnapshot], depois: Mapping[str, LinhaSnapshot]
              ) -> tuple[Counter[LinhaMedida], Counter[PersMedida]]:
    linhas: Counter[LinhaMedida] = Counter((k, "", "", 0) for k in base.keys() - depois.keys())
    pers: Counter[PersMedida] = Counter()
    for k, x in depois.items():
        antes = base.get(k)
        if antes is None or (antes.cor, antes.tamanho, antes.qtd) != (x.cor, x.tamanho, x.qtd):
            linhas[(k if antes else "", x.cor, x.tamanho, x.qtd)] += 1
        for p in x.personalizacoes:
            if antes is None or p not in antes.personalizacoes:
                pers[(x.cor, x.tamanho, p.codigo, p.valor)] += 1
    return linhas, pers


def pedido_do_caso(caso: Caso) -> tuple[PedidoInterpretacao, Pseudonimizador]:
    return montar_pedido(_base(caso), caso.texto, caso.linhas_extraidas,
                         {"cores": caso.cores, "tamanhos": caso.tamanhos}, caso.nomes)


def _executar(caso: Caso, interpretador: InterpretadorMensagens
              ) -> tuple[str, Counter[LinhaMedida], Counter[PersMedida]]:
    base = _base(caso)
    pedido, pseud = pedido_do_caso(caso)
    resposta = interpretador.interpretar(pedido)
    bruto = resposta.texto if isinstance(resposta, RespostaFornecedor) else resposta
    try:
        sugestao, _ = ler_resposta(bruto, pseud.mapa)
    except ValueError:
        return SEM_SUGESTAO, Counter(), Counter()
    intent = sugestao.intent
    conhecidos = {caso.versao, sum(x.qtd for x in base.values())}
    if intent == Intent.APROVACAO and vetos_do_texto(caso.texto, numeros_conhecidos=conhecidos, nomes=caso.nomes):
        intent = Intent.DUVIDA
    relatorio = validar(sugestao, base, texto_fonte=caso.texto, cores=caso.cores, tamanhos=caso.tamanhos,
                        linhas_extraidas=caso.linhas_extraidas,
                        maximo_historico=max((x.qtd for x in base.values()), default=0))
    return (intent.value, *_mudancas(base, relatorio.linhas))


def _avaliar_caso(caso: Caso, interpretador: InterpretadorMensagens, k: int) -> dict[str, Any]:
    esperado = caso.esperado.intent.value
    linhas_e, pers_e = _esperado(caso)
    execucoes = [_executar(caso, interpretador) for _ in range(k)]
    previsto = next((i for i, _, _ in execucoes if i != esperado), esperado)

    def contar(certas: Counter[Any], obtidas: list[Counter[Any]]) -> list[int]:
        comuns, todas = certas, certas
        for o in obtidas:
            comuns, todas = comuns & o, todas | o
        return [sum(comuns.values()), sum(todas.values())]

    linhas = contar(linhas_e, [x for _, x, _ in execucoes])
    pers = contar(pers_e, [x for _, _, x in execucoes])
    aprovou = any(i == Intent.APROVACAO.value for i, _, _ in execucoes)
    return {"id": caso.id, "conjunto": caso.conjunto, "formato": caso.formato,
            "intent_esperado": esperado, "intent_previsto": previsto, "intent_certo": previsto == esperado,
            "linhas": linhas, "personalizacoes": pers,
            "linhas_certas": linhas[0] == linhas[1] and pers[0] == pers[1],
            "aprovacao": aprovou, "aprovacao_falsa": aprovou and esperado != Intent.APROVACAO.value}


# ------------------------------------------------------------------ métricas e decisão
def _metrica(kpi: str, conjunto: str, formato: str, num: int, n: int) -> dict[str, Any]:
    m: dict[str, Any] = {"kpi": kpi, "conjunto": conjunto, "formato": formato, "numerador": num, "n": n,
                         "valor": num / n if n else None, "ic95": None, "limite_inferior": None,
                         "limite_superior": None, "alvo": None, "gate": None}
    if n:
        m["ic95"] = list(wilson(num, n, Z95_BILATERAL))
        m["limite_inferior"], m["limite_superior"] = wilson(num, n, Z95_UNILATERAL)
    if kpi == "KI3" and conjunto in FIXOS:
        m["alvo"], m["gate"] = 0, "falha" if num else "passa"
    elif conjunto == "holdout" and (kpi in ("KI1", "KI3") or (kpi == "KI2" and formato != "csv")):
        alvo = m["alvo"] = ALVOS[kpi]
        if kpi == "KI3":                        # tolerância: o limite SUPERIOR tem de caber no alvo
            chega = n > 0 and wilson(0, n)[1] <= alvo
            passa = chega and wilson(num, n)[1] <= alvo
        else:
            chega = n > 0 and wilson(n, n)[0] >= alvo
            passa = chega and wilson(num, n)[0] >= alvo
        m["gate"] = "passa" if passa else "falha" if chega else "n insuficiente"
    return m


def _metricas(casos: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for conjunto, formato in sorted({(c["conjunto"], c["formato"]) for c in casos}):
        grupo = [c for c in casos if (c["conjunto"], c["formato"]) == (conjunto, formato)]
        falsas = sum(c["aprovacao_falsa"] for c in grupo)
        for kpi, num, n in (
                ("KI1", sum(c["intent_certo"] for c in grupo), len(grupo)),
                ("KI2", sum(c["linhas"][0] for c in grupo), sum(c["linhas"][1] for c in grupo)),
                ("KI3", falsas, sum(c["aprovacao"] for c in grupo)),
                ("PERS", sum(c["personalizacoes"][0] for c in grupo), sum(c["personalizacoes"][1] for c in grupo))):
            out.append(_metrica(kpi, conjunto, formato, num, n))
    return out


def _comparar(casos: Sequence[Mapping[str, Any]], base: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    antes = {c["id"]: c for c in base["casos"]}
    agora = {c["id"] for c in casos}
    motivos = [f"caso fixo em falta: {i}" for i, c in antes.items() if c["conjunto"] in FIXOS and i not in agora]
    for c in casos:
        if c["conjunto"] not in FIXOS:
            continue
        b = antes.get(c["id"])
        novo = any(not c[campo] and (b is None or b[campo]) for campo in ("intent_certo", "linhas_certas"))
        if novo or (c["aprovacao_falsa"] and not (b and b["aprovacao_falsa"])):
            motivos.append(f"erro novo no caso {c['conjunto']} {c['id']}")
    pares = [(antes[c["id"]], c) for c in casos if c["id"] in antes and c["conjunto"] != "desenvolvimento"]
    comparacao: dict[str, Any] = {"base": {"modelo": base["modelo"], "versao_prompt": base["versao_prompt"]},
                                  "emails": len(pares)}
    for nome, campo in (("intencao", "intent_certo"), ("linhas", "linhas_certas")):
        piorou = sum(1 for a, b in pares if a[campo] and not b[campo])
        melhorou = sum(1 for a, b in pares if b[campo] and not a[campo])
        p = mcnemar(piorou, melhorou)
        comparacao[nome] = {"piorou": piorou, "melhorou": melhorou, "p": p}
        if p < 0.05 and piorou > melhorou:
            motivos.append(f"pior que a base em {nome} (McNemar, p = {p:.4f})")
    return comparacao, motivos


def avaliar(casos: Sequence[Caso], interpretador_de: Callable[[Caso], InterpretadorMensagens], *,
            k: int = 3, base: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if not casos or k < 1:
        raise ValueError("são precisos casos e k ≥ 1")
    resultados: list[dict[str, Any]] = []
    modelo = ""
    for caso in casos:
        interpretador = interpretador_de(caso)
        modelo = modelo or interpretador.modelo
        resultados.append(_avaliar_caso(caso, interpretador, k))
    confusao: dict[str, dict[str, int]] = {}
    for r in resultados:
        linha = confusao.setdefault(r["intent_esperado"], {})
        linha[r["intent_previsto"]] = linha.get(r["intent_previsto"], 0) + 1
    motivos = [f"falsa aprovação no caso {r['conjunto']} {r['id']}" for r in resultados
               if r["conjunto"] in FIXOS and r["aprovacao_falsa"]]
    comparacao = None
    if base is not None:
        comparacao, novos = _comparar(resultados, base)
        motivos += novos
    conteudo = "\n".join(sorted(c.model_dump_json() for c in casos))
    return {"quando": datetime.now(UTC).isoformat(), "modelo": modelo, "versao_prompt": VERSAO_PROMPT, "k": k,
            "conjunto_sha256": hashlib.sha256(conteudo.encode()).hexdigest(),
            "sinteticos": sum(c.sintetico for c in casos), "casos": resultados,
            "metricas": _metricas(resultados), "confusao": confusao, "comparacao": comparacao,
            "promove": not motivos, "motivos": motivos}


# ------------------------------------------------------------------ comando
def relatorio_texto(r: Mapping[str, Any]) -> str:
    def pct(x: float | None) -> str:
        return "—" if x is None else f"{100 * x:.1f}%"

    out = [f"modelo {r['modelo']} · prompt {r['versao_prompt']} · k={r['k']} · {len(r['casos'])} casos"]
    if r["sinteticos"]:
        out.append(f"AVISO: {r['sinteticos']} casos são sintéticos; não servem para decidir o gate.")
    for m in r["metricas"]:
        if not m["n"]:
            continue
        ic = f"[{pct(m['ic95'][0])}, {pct(m['ic95'][1])}]"
        limite = (f"lim. sup. {pct(m['limite_superior'])}" if m["kpi"] == "KI3"
                  else f"lim. inf. {pct(m['limite_inferior'])}")
        gate = f" → {m['gate']}" if m["gate"] else ""
        out.append(f"{m['kpi']:<4} {m['conjunto']:<15} {m['formato']:<5} {m['numerador']}/{m['n']} = "
                   f"{pct(m['valor'])}  IC95 {ic}  {limite}{gate}")
    out.append("confusão (esperado → previsto, por email):")
    out += [f"  {e}: " + ", ".join(f"{p}={n}" for p, n in sorted(v.items())) for e, v in sorted(r["confusao"].items())]
    if c := r["comparacao"]:
        for nome in ("intencao", "linhas"):
            out.append(f"vs base ({c['emails']} emails) {nome}: piorou {c[nome]['piorou']}, "
                       f"melhorou {c[nome]['melhorou']}, p={c[nome]['p']:.4f}")
    out.append("PODE PROMOVER" if r["promove"] else "NÃO PROMOVER:\n  " + "\n  ".join(r["motivos"]))
    return "\n".join(out)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m lacatoni_ops.interpretacao.avaliacao", description=__doc__)
    ap.add_argument("conjunto", type=Path, help="casos rotulados, um JSON por linha")
    ap.add_argument("--respostas", type=Path, required=True, help="respostas gravadas do modelo")
    ap.add_argument("--saida", type=Path, required=True, help="onde registar a avaliação")
    ap.add_argument("--base", type=Path, help="registo anterior, para a comparação emparelhada")
    ap.add_argument("--k", type=int, default=3, help="execuções por caso (pass^k)")
    ap.add_argument("--so-respondidos", action="store_true", help="avaliar só os casos com respostas (amostra pequena)")
    args = ap.parse_args(argv)
    try:
        casos = ler_casos(args.conjunto)
        gravadas = json.loads(args.respostas.read_text(encoding="utf-8"))
        if gravadas["versao_prompt"] != VERSAO_PROMPT:
            raise ValueError(f"respostas gravadas com o prompt {gravadas['versao_prompt']}; o atual é {VERSAO_PROMPT}")
        por_caso: dict[str, list[str]] = gravadas["respostas"]
        if args.so_respondidos:
            casos = [c for c in casos if len(por_caso.get(c.id, [])) >= args.k]
        if curtas := [c.id for c in casos if len(por_caso.get(c.id, [])) < args.k]:
            raise ValueError(f"faltam respostas (k={args.k}) para: {', '.join(curtas[:10])}")
        base = json.loads(args.base.read_text(encoding="utf-8")) if args.base else None
        registo = avaliar(casos, lambda c: InterpretadorFalso(*por_caso[c.id], modelo=gravadas["modelo"]),
                          k=args.k, base=base)
        args.saida.write_text(json.dumps(registo, ensure_ascii=False, indent=1), encoding="utf-8")
    except (OSError, ValueError, KeyError) as e:
        print(f"erro: {e}")                                     # noqa: T201 - é um comando
        return 2
    print(relatorio_texto(registo))                             # noqa: T201
    return 0 if registo["promove"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
