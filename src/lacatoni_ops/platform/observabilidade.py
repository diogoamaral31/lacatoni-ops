"""PE-126: logs estruturados sem dados pessoais e métricas em formato Prometheus.

Os logs são uma linha JSON por evento. Tudo o que for texto livre passa por `ocultar_pii`
(emails, telefones, IBAN, NIF); os pedidos HTTP registam o *template* da rota, nunca a query
string nem os valores do caminho. Sem dependências externas: o endpoint `/metrics` renderiza o
formato de texto do Prometheus.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?\d{4}){4,7}(?:[ ]?\d{1,4})?\b")
_TELEFONE = re.compile(r"(?<![\w])\+\d{2,3}[ ]?\d{2,3}[ .-]?\d{3}[ .-]?\d{3}(?!\d)|(?<!\d)[29]\d{2}[ .-]?\d{3}[ .-]?\d{3}(?!\d)")
_NIF = re.compile(r"(?<!\d)\d{3}[ .-]?\d{3}[ .-]?\d{3}(?!\d)")
_CAMPOS_RESERVADOS = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}


# (padrão, marca) por ordem de aplicação: IBAN e email antes dos números soltos
PADROES_PII: tuple[tuple[re.Pattern[str], str], ...] = (
    (_EMAIL, "[email]"), (_IBAN, "[iban]"), (_TELEFONE, "[telefone]"), (_NIF, "[nif]"))


def ocultar_pii(texto: str) -> str:
    """Substitui dados pessoais por marcadores. Ordem importa: IBAN e email antes dos números soltos."""
    for padrao, marca in PADROES_PII:
        texto = padrao.sub(marca, texto)
    return texto


class FormatoJson(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        linha: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "nivel": record.levelname, "logger": record.name, "msg": ocultar_pii(record.getMessage()),
        }
        for k, v in record.__dict__.items():
            if k not in _CAMPOS_RESERVADOS and not k.startswith("_"):
                linha[k] = ocultar_pii(v) if isinstance(v, str) else (
                    v if isinstance(v, int | float | bool) or v is None else ocultar_pii(str(v)))
        if record.exc_info and record.exc_info[0] is not None:
            # só o tipo: a mensagem da exceção pode conter dados pessoais
            linha["excecao"] = record.exc_info[0].__name__
        return json.dumps(linha, ensure_ascii=False, default=str)


def configurar_logging(nivel: int = logging.INFO) -> None:
    """Um só formato (JSON sem PII) para tudo, incluindo o uvicorn. O log de acesso do uvicorn fica
    desligado: traz a query string, que pode conter dados pessoais (o middleware regista o modelo da rota)."""
    for nome in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(nome)
        lg.handlers.clear()
        lg.propagate = True
    acesso = logging.getLogger("uvicorn.access")
    acesso.handlers.clear()
    acesso.propagate = False
    acesso.disabled = True
    raiz = logging.getLogger()
    for h in list(raiz.handlers):
        if getattr(h, "_lacatoni", False):
            raiz.removeHandler(h)
    h = logging.StreamHandler()
    h._lacatoni = True  # type: ignore[attr-defined]
    h.setFormatter(FormatoJson())
    raiz.addHandler(h)
    raiz.setLevel(nivel)


def _escapar(valor: str) -> str:
    return valor.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _num(v: float) -> str:
    """Sem perder precisão (o `:g` corta a 6 algarismos e estraga o rate() dos contadores)."""
    return str(int(v)) if float(v).is_integer() else repr(float(v))


class Metricas:
    """Contadores e somas com etiquetas, seguros entre threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._contadores: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
        self._ajuda: dict[str, str] = {}
        self._recentes: dict[str, deque[float]] = defaultdict(deque)

    def registar_evento(self, nome: str, agora: float | None = None) -> None:
        """Guarda o instante de um evento para contar numa janela deslizante (alertas)."""
        t = time.time() if agora is None else agora
        with self._lock:
            fila = self._recentes[nome]
            fila.append(t)
            while len(fila) > 1000:
                fila.popleft()

    def eventos_na_janela(self, nome: str, segundos: float, agora: float | None = None) -> int:
        t = time.time() if agora is None else agora
        with self._lock:
            return sum(1 for x in self._recentes.get(nome, ()) if x >= t - segundos)

    def contar(self, nome: str, valor: float = 1.0, ajuda: str = "", **etiquetas: str) -> None:
        with self._lock:
            self._contadores[(nome, tuple(sorted(etiquetas.items())))] += valor
            if ajuda:
                self._ajuda.setdefault(nome, ajuda)

    def valor(self, nome: str, **etiquetas: str) -> float:
        with self._lock:
            return self._contadores.get((nome, tuple(sorted(etiquetas.items()))), 0.0)

    def total(self, nome: str, **filtro: str) -> float:
        with self._lock:
            return sum(v for (n, et), v in self._contadores.items()
                       if n == nome and all(dict(et).get(k) == x for k, x in filtro.items()))

    def renderizar(self, extra: dict[str, float] | None = None) -> str:
        with self._lock:
            linhas: list[str] = []
            nomes = sorted({n for n, _ in self._contadores})
            for n in nomes:
                if n in self._ajuda:
                    linhas.append(f"# HELP {n} {self._ajuda[n]}")
                linhas.append(f"# TYPE {n} counter")
                for (nome, et), v in sorted(self._contadores.items()):
                    if nome == n:
                        rotulo = ",".join(f'{k}="{_escapar(x)}"' for k, x in et)
                        linhas.append(f"{n}{{{rotulo}}} {_num(v)}" if rotulo else f"{n} {_num(v)}")
        for nome, valor in sorted((extra or {}).items()):
            linhas += [f"# TYPE {nome} gauge", f"{nome} {_num(valor)}"]
        return "\n".join(linhas) + "\n"


METRICAS = Metricas()
