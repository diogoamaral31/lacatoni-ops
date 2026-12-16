"""Ligação ao Sage como a fazem o `sage_con` e o `lacatoni_sage`: `SAGE_CONN_STR` (ambiente, ficheiro
de segredo ou `.env`, que não vai para o Git) e pyodbc em modo de leitura.

Decisão de 2026-12-16: não se cria conta só de leitura; usa-se a que esses projetos usam. O
`readonly=True` é só uma indicação ao driver: quem impede escritas é `assert_read_only`, que corre
antes de cada query."""
from __future__ import annotations

import importlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from lacatoni_ops.platform.segredos import ler_segredo

from .leitura import LeitorSQL, SageError

NOME = "SAGE_CONN_STR"
TEMPO_LIMITE_S = 30


def _do_dotenv(ficheiro: Path) -> str | None:
    if not ficheiro.is_file():
        return None
    for linha in ficheiro.read_text(encoding="utf-8-sig").splitlines():
        chave, _, valor = linha.strip().partition("=")
        if chave.strip() != NOME:
            continue
        valor = valor.strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1]
        return valor or None
    return None


def cadeia_de_ligacao(env: Mapping[str, str] | None = None, ficheiro_env: Path = Path(".env")) -> str:
    """O ambiente (ou `SAGE_CONN_STR_FILE`) tem prioridade sobre o `.env`."""
    cadeia = ler_segredo(NOME, env) or _do_dotenv(ficheiro_env)
    if not cadeia:
        raise SageError(f"{NOME} em falta (ver .env.example)")
    return cadeia


def leitor_do_ambiente(env: Mapping[str, str] | None = None, ficheiro_env: Path = Path(".env")) -> LeitorSQL:
    cadeia = cadeia_de_ligacao(env, ficheiro_env)

    def abrir() -> Any:
        try:
            pyodbc = importlib.import_module("pyodbc")
        except ImportError:
            raise SageError('falta o pyodbc: pip install -e ".[sage]"') from None
        try:
            return pyodbc.connect(cadeia, timeout=TEMPO_LIMITE_S, readonly=True)
        except Exception as exc:  # noqa: BLE001 - a mensagem do driver pode repetir a cadeia
            raise SageError(f"não foi possível ligar ao Sage ({type(exc).__name__})") from None

    return LeitorSQL(abrir)
