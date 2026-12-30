"""PE-309: grava as respostas do modelo real aos casos inventados, para `avaliacao` as medir.

`python -m lacatoni_ops.interpretacao.gravar CONJUNTO --saida golden/respostas.json [--modelo NOME] [--k 3] [--limite N]`

Grava a cada resposta e continua onde parou: se a quota do dia acabar, corre-se outra vez no dia seguinte."""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from .avaliacao import Caso, ler_casos, pedido_do_caso
from .gemini import gemini_do_ambiente
from .porta import (
    VERSAO_PROMPT,
    ErroDoFornecedor,
    FornecedorIndisponivel,
    InterpretadorMensagens,
    LimitadorConcorrencia,
    QuotaDiariaEsgotada,
    RespostaFornecedor,
)
from .servico import chamar


def gravar(casos: Sequence[Caso], interpretador: InterpretadorMensagens, saida: Path, *, k: int = 3,
           dormir: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    if reais := [c.id for c in casos if not c.sintetico]:
        raise ValueError(f"só saem emails inventados (sintetico: true); recusados: {', '.join(reais[:10])}")
    registo: dict[str, Any] = {"modelo": interpretador.modelo, "versao_prompt": VERSAO_PROMPT,
                               "tokens": {"entrada": 0, "saida": 0}, "respostas": {}}
    if saida.exists():
        anterior = json.loads(saida.read_text(encoding="utf-8"))
        if (anterior["modelo"], anterior["versao_prompt"]) != (interpretador.modelo, VERSAO_PROMPT):
            raise ValueError(f"{saida} tem respostas de outro modelo ou prompt: usar outro ficheiro")
        registo = anterior
    limitador = LimitadorConcorrencia(1)
    for caso in casos:
        respostas = registo["respostas"].setdefault(caso.id, [])
        while len(respostas) < k:
            r = chamar(interpretador, pedido_do_caso(caso)[0], limitador, dormir)
            if isinstance(r, RespostaFornecedor):
                registo["tokens"]["entrada"] += r.tokens_entrada
                registo["tokens"]["saida"] += r.tokens_saida
                r = r.texto
            respostas.append(r)
            saida.parent.mkdir(parents=True, exist_ok=True)
            saida.write_text(json.dumps(registo, ensure_ascii=False, indent=1), encoding="utf-8")
    return registo


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m lacatoni_ops.interpretacao.gravar", description=__doc__)
    ap.add_argument("conjunto", type=Path, help="casos rotulados, todos inventados")
    ap.add_argument("--saida", type=Path, required=True)
    ap.add_argument("--modelo", help="por omissão, LACATONI_LLM_MODELO ou o flash-lite")
    ap.add_argument("--k", type=int, default=3, help="respostas por caso")
    ap.add_argument("--limite", type=int, help="só os primeiros N casos (para um modelo com pouca quota)")
    a = ap.parse_args(argv)
    try:
        casos = ler_casos(a.conjunto)[:a.limite]
        interpretador = gemini_do_ambiente(modelo=a.modelo, ficheiro_quota=a.saida.parent / "quota-gemini.json")
        registo = gravar(casos, interpretador, a.saida, k=a.k)
    except QuotaDiariaEsgotada:
        print("a quota de hoje acabou; o que foi gravado fica. Repetir amanhã, depois das 8h", file=sys.stderr)
        return 3
    except (OSError, ValueError, KeyError, ErroDoFornecedor, FornecedorIndisponivel) as e:
        print(f"erro: {e}", file=sys.stderr)
        return 2
    print(f"{registo['modelo']}: {sum(map(len, registo['respostas'].values()))} respostas em {a.saida}; "
          f"tokens {registo['tokens']['entrada']} + {registo['tokens']['saida']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
