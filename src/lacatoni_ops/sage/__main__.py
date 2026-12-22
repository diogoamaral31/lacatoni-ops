"""`python -m lacatoni_ops.sage [--dry-run | --diagnostico]`: lê artigos e clientes do Sage e atualiza o espelho
na app. Com `--dry-run` só lê e conta, sem tocar na base da app. Com `--diagnostico` mostra o que falta saber antes de
escrever no Sage (ADR-0006). No Sage nunca escreve."""
from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

import psycopg

from lacatoni_ops.platform.db import database_url

from .diagnostico import diagnosticar, relatorio
from .leitura import LeitorSage, SageError
from .ligacao import leitor_do_ambiente
from .sync import sincronizar_artigos, sincronizar_clientes

_LOCK = 122                   # uma sincronização de cada vez (o agendamento pode apanhar uma ainda a correr)


def correr(argv: Sequence[str] | None = None, *, leitor: LeitorSage | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lacatoni_ops.sage", description=__doc__)
    modo = parser.add_mutually_exclusive_group()
    modo.add_argument("--dry-run", action="store_true", help="lê e conta; não grava nada")
    modo.add_argument("--diagnostico", action="store_true",
                      help="colunas obrigatórias, documentos assinados e triggers; não grava nada")
    args = parser.parse_args(argv)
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
