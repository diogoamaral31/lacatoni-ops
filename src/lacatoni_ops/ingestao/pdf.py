"""PE-306: extrator PDF (C07, C21). O parsing corre noutro processo, sem credenciais no ambiente, com
limite de tempo e de memória; um ficheiro mau nunca deita abaixo o worker: vai para revisão manual."""
from __future__ import annotations

import json
import os
import subprocess  # noqa: S404 - só se lança o nosso próprio worker, sem shell e com argumentos fixos
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from .tabelas import ErroLinha, Extracao, LinhaExtraida, Mapeamento, extrair_linhas

Tabela = tuple[tuple[str, ...], ...]
_AMBIENTE_PERMITIDO = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG", "LC_ALL")


@dataclass(frozen=True)
class LimitesPdf:
    bytes_max: int = 10 * 1024 * 1024
    paginas_max: int = 20
    segundos: float = 20.0
    memoria_mb: int = 768
    caracteres_max: int = 200_000


@dataclass(frozen=True)
class ResultadoPdf:
    estado: str                  # "ok" | "revisao_manual"
    motivo: str = ""
    texto: str = ""
    tabelas: tuple[Tabela, ...] = ()
    paginas: int = 0


def ambiente_isolado() -> dict[str, str]:
    """Só o mínimo para o Python arrancar: nada de URL da base, segredos ou tokens."""
    return {k: os.environ[k] for k in _AMBIENTE_PERMITIDO if k in os.environ}


def _manual(motivo: str) -> ResultadoPdf:
    return ResultadoPdf("revisao_manual", motivo)


def extrair_pdf(dados: bytes, *, limites: LimitesPdf | None = None) -> ResultadoPdf:
    lim = limites or LimitesPdf()
    if not dados.startswith(b"%PDF-"):
        return _manual("o ficheiro não é um PDF")
    if len(dados) > lim.bytes_max:
        return _manual("ficheiro demasiado grande")
    with tempfile.TemporaryDirectory() as pasta:
        try:
            r = subprocess.run(  # noqa: S603
                [sys.executable, "-I", "-m", "lacatoni_ops.ingestao._pdf_worker", json.dumps(asdict(lim))],
                input=dados, capture_output=True, timeout=lim.segundos, env=ambiente_isolado(), cwd=pasta,
                check=False)
        except subprocess.TimeoutExpired:
            return _manual("o PDF excedeu o tempo limite de processamento")
    if r.returncode != 0:
        return _manual("ficheiro corrompido ou demasiado pesado (o processamento terminou)")
    d = json.loads(r.stdout)
    if d["motivo"]:
        return _manual(d["motivo"])
    tabelas = tuple(tuple(tuple(c or "" for c in linha) for linha in t) for t in d["tabelas"])
    return ResultadoPdf("ok", texto=d["texto"], tabelas=tabelas, paginas=d["paginas"])


def linhas_de_tabelas(tabelas: Sequence[Tabela], mapeamento: Mapeamento | None = None) -> Extracao:
    """As tabelas do PDF passam pelas mesmas regras do CSV; a numeração das linhas é contínua."""
    linhas: list[LinhaExtraida] = []
    erros: list[ErroLinha] = []
    desconhecida: Extracao | None = None
    reconhecidas, base = 0, 0
    cabecalho: tuple[str, ...] = ()
    for t in tabelas:
        if not t:
            continue
        r = extrair_linhas(t[0], [(base + i, c) for i, c in enumerate(t[1:], start=2) if any(c)], mapeamento)
        base += len(t)
        if r.reconhecido:
            reconhecidas += 1
            cabecalho = cabecalho or r.cabecalho
            linhas += r.linhas
            erros += r.erros
        else:
            desconhecida = desconhecida or r
    if desconhecida is not None:       # uma tabela por mapear nunca passa despercebida
        return Extracao(False, desconhecida.cabecalho, tuple(linhas), tuple(erros), desconhecida.amostra)
    return Extracao(reconhecidas > 0, cabecalho, tuple(linhas), tuple(erros))
