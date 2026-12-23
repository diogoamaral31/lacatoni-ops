"""`python -m lacatoni_ops.sage [--dry-run | --diagnostico | --escrever [--uma-vez]]`: lê artigos e clientes do Sage
e atualiza o espelho na app. Com `--dry-run` só lê e conta, sem tocar na base da app. Com `--diagnostico` mostra o que
falta saber antes de escrever no Sage (ADR-0006). Só `--escrever` escreve no Sage: é o escritor de artigos, que corre
na rede da Lacatoni e fala com a app pela API (ver `escritor.py`)."""
from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import psycopg

from lacatoni_ops.platform.db import database_url

from .diagnostico import diagnosticar, relatorio
from .escritor import ApiHTTP, Escritor, escritor_do_ambiente, rodar_token
from .leitura import LeitorSage, SageError
from .ligacao import leitor_do_ambiente
from .sync import sincronizar_artigos, sincronizar_clientes

_LOCK = 122                   # uma sincronização de cada vez (o agendamento pode apanhar uma ainda a correr)
INTERVALO_S = 60              # um heartbeat por minuto (KS5)
RODAR_TOKEN_S = 24 * 3600     # o token dura 72 h


def escrever(escritor: Escritor, *, uma_vez: bool, ficheiro_token: Path | None = None) -> int:
    rodado = time.monotonic()
    while True:
        try:
            feitos = escritor.ciclo()
            ok = sum(f.startswith("CONFIRMADO:") for f in feitos)
            print(f"{ok} confirmado(s), {sum(f.startswith('FALHADO:') for f in feitos)} falhado(s)", flush=True)
            if ficheiro_token and isinstance(escritor.api, ApiHTTP) and time.monotonic() - rodado > RODAR_TOKEN_S:
                rodar_token(escritor.api, ficheiro_token)
                rodado = time.monotonic()
        except (SageError, OSError) as exc:      # a app ou a rede em baixo: tenta no minuto seguinte
            print(f"ciclo falhou: {exc}", file=sys.stderr, flush=True)
            if uma_vez:
                return 1
        if uma_vez:
            return 0
        time.sleep(INTERVALO_S)


def correr(argv: Sequence[str] | None = None, *, leitor: LeitorSage | None = None, escritor: Escritor | None = None,
           env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lacatoni_ops.sage", description=__doc__)
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument("--dry-run", action="store_true", help="lê e conta; não grava nada")
    modo.add_argument("--diagnostico", action="store_true",
                      help="colunas obrigatórias, documentos assinados e triggers; não grava nada")
    modo.add_argument("--escrever", action="store_true", help="escritor de artigos: o único modo que escreve no Sage")
    parser.add_argument("--uma-vez", action="store_true", help="com --escrever: um ciclo e sai")
    args = parser.parse_args(argv)
    if args.escrever:
        try:
            escritor = escritor or escritor_do_ambiente(env)
        except SageError as exc:
            print(f"falhou: {exc}", file=sys.stderr)
            return 1
        caminho = (env if env is not None else os.environ).get("SAGE_ESCRITOR_TOKEN_FILE")
        return escrever(escritor, uma_vez=args.uma_vez, ficheiro_token=Path(caminho) if caminho else None)
    try:
        leitor = leitor or leitor_do_ambiente()
        if args.diagnostico:
            consultar = getattr(leitor, "consultar", None)
            if consultar is None:
                raise SageError("este leitor não aceita queries de diagnóstico")
            print(relatorio(diagnosticar(consultar)))
            return 0
        if args.dry_run:
            print(f"artigos: {len(leitor.artigos())}")
            print(f"clientes: {len(leitor.clientes())}")
            return 0
        with psycopg.connect(database_url(), autocommit=True) as conn:
            row = conn.execute("SELECT pg_try_advisory_lock(%s)", (_LOCK,)).fetchone()
            if not row or not row[0]:                   # o lock solta-se ao fechar a ligação
                print("já há uma sincronização a correr; nada a fazer")
                return 0
            for tipo, sincronizar in (("artigos", sincronizar_artigos), ("clientes", sincronizar_clientes)):
                sid = sincronizar(conn, leitor)
                row = conn.execute("SELECT lidos, criados, desativados FROM sage_sync WHERE id = %s",
                                   (sid,)).fetchone()
                lidos, criados, desativados = row or (0, 0, 0)
                print(f"{tipo}: {lidos} lidos, {criados} criados, {desativados} desativados")
    except (SageError, ValueError) as exc:  # ValueError: leitura vazia, não se desativa nada
        print(f"falhou: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(correr())
