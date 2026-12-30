"""`python -m lacatoni_ops.agente.simular [--ids ID ...]`: entrega os emails simulados (PE-615) na caixa sintética
simulados@lacatoni.local, pela ingestão a sério. Só em desenvolvimento e testes.

O agente só lê o que chega depois de ser ligado: liga-se primeiro (`platform.flags --ligar`), depois injeta-se."""
from __future__ import annotations

import argparse

import psycopg

from lacatoni_ops.platform.db import database_url
from lacatoni_ops.platform.flags import is_enabled
from lacatoni_ops.platform.storage import armazem_do_ambiente

from .simulador import CAIXA_SIMULADOS, casos, injetar_simulados

FLAGS = ("llm.assistido", "agente.pedidos")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m lacatoni_ops.agente.simular", description=__doc__)
    parser.add_argument("--ids", nargs="+", choices=[c["id"] for c in casos()], help="só estes (por omissão, todos)")
    a = parser.parse_args(argv)
    with psycopg.connect(database_url(), autocommit=True) as conn:
        if desligadas := [f for f in FLAGS if not is_enabled(conn, f)]:
            raise SystemExit("o agente está desligado. Liga primeiro: " + "; ".join(
                f"python -m lacatoni_ops.platform.flags --ligar {f} --autor <o teu email>" for f in desligadas))
        try:
            n = injetar_simulados(conn, armazem_do_ambiente(), ids=a.ids)
        except (PermissionError, ValueError) as erro:
            raise SystemExit(str(erro)) from erro
    print(f"{n} emails simulados entregues em {CAIXA_SIMULADOS}. O agente trata-os na próxima volta.")


if __name__ == "__main__":
    main()
