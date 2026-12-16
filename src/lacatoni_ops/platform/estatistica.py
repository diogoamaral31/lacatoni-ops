"""Estatística dos KPIs (arquitetura 2.1): percentis, não médias; gates pelo limite do IC de Wilson."""
from __future__ import annotations

import math
from collections.abc import Sequence

Z95_UNILATERAL = 1.6448536269514722
AMOSTRA_MINIMA = 20


def percentil(valores: Sequence[float], p: float) -> float | None:
    """Percentil por interpolação linear (p em [0, 100]); None sem observações."""
    if not 0 <= p <= 100:
        raise ValueError("p fora de [0, 100]")
    if not valores:
        return None
    v = sorted(valores)
    k = (len(v) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def wilson(sucessos: int, n: int, z: float = Z95_UNILATERAL) -> tuple[float, float]:
    """Limites (inferior, superior) unilaterais a 95 % do intervalo de Wilson para uma proporção."""
    if n <= 0 or not 0 <= sucessos <= n:
        raise ValueError("n > 0 e 0 <= sucessos <= n")
    p = sucessos / n
    d = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / d
    margem = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, centro - margem), min(1.0, centro + margem)


def mcnemar(b: int, c: int) -> float:
    """p bilateral exato de McNemar para pares discordantes (b num sentido, c no outro)."""
    n = b + c
    if n == 0:
        return 1.0
    cauda = sum(math.comb(n, i) for i in range(min(b, c) + 1))
    return min(1.0, 2 * cauda / 2 ** n)


def n_minimo_zero_erros(limite: float) -> int:
    """Regra dos três: n para provar, com 95 %, uma taxa de erro ≤ `limite` com 0 erros (≈ 3/limite)."""
    if not 0 < limite < 1:
        raise ValueError("limite em (0, 1)")
    return math.ceil(math.log(0.05) / math.log(1 - limite))
