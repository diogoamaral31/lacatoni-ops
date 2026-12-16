"""PE-212: passos a correr depois de restaurar a base para um ponto anterior.

    python -m lacatoni_ops.platform.restauro verificar
    python -m lacatoni_ops.platform.restauro avancar [--margem 1000]

`avancar` salta a numeração `LAC-P-AAAA-NNNN`: os números dados depois do ponto de restauro podem já
ter seguido por email, e o token identifica a proposta. `verificar` confirma que os ficheiros que a
base referencia existem e não foram alterados, e conta o que precisa de decisão humana (envios a
meio). A reconciliação com o Sage, nos dois sentidos, só existe com o PE-207."""
from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

from . import auditoria
from .db import database_url

MARGEM = 1000
NUMERO_MAX = 9999
# (tabela, coluna) com o sha256 de um ficheiro do armazém
REFERENCIAS = (("design_anexo", "hash"), ("maquete", "hash"), ("envio_versao", "pdf_hash"),
               ("mensagem", "raw_sha"), ("mensagem_anexo", "sha256"))


@dataclass(frozen=True)
class Problema:
    sha256: str
    origem: str
    problema: str          # "em falta" | "adulterado"


def avancar_sequencia(conn: psycopg.Connection, *, margem: int = MARGEM, ano_atual: int | None = None) -> dict[int, int]:
    """Soma `margem` ao último número de cada ano (e cria o ano atual, se ainda não existir)."""
    if not 0 < margem <= NUMERO_MAX:
        raise ValueError(f"a margem tem de estar entre 1 e {NUMERO_MAX}")
    ano = ano_atual or datetime.now(ZoneInfo("Europe/Lisbon")).year
    with conn.transaction():
        ultimos: dict[int, int] = dict(conn.execute("SELECT ano, ultimo FROM proposta_sequencia FOR UPDATE").fetchall())
        novos = {a: n + margem for a, n in ultimos.items() if a >= ano - 1}
        novos.setdefault(ano, margem)
        if estourados := [a for a, n in novos.items() if n > NUMERO_MAX]:
            raise ValueError(f"a margem ultrapassa {NUMERO_MAX} no(s) ano(s) {estourados}: use uma menor")
        for a, n in novos.items():
            conn.execute("INSERT INTO proposta_sequencia (ano, ultimo) VALUES (%s, %s)"
                         " ON CONFLICT (ano) DO UPDATE SET ultimo = EXCLUDED.ultimo", (a, n))
        auditoria.registar(conn, utilizador_id=None, acao="avancar_sequencia", objeto_tipo="proposta_sequencia",
                           objeto_id=ano, dados={"margem": margem, "novos": {str(a): n for a, n in novos.items()}})
    return novos


def verificar_objetos(conn: psycopg.Connection, armazem: Path) -> list[Problema]:
    problemas: list[Problema] = []
    for tabela, coluna in REFERENCIAS:
        for (sha,) in conn.execute(f"SELECT DISTINCT {coluna} FROM {tabela} WHERE {coluna} IS NOT NULL"):  # noqa: S608 - nomes fixos acima
            ficheiro = armazem / sha[:2] / sha
            if not ficheiro.is_file():
                problemas.append(Problema(sha, tabela, "em falta"))
            elif hashlib.sha256(ficheiro.read_bytes()).hexdigest() != sha:
                problemas.append(Problema(sha, tabela, "adulterado"))
    return problemas


def referenciado(conn: psycopg.Connection, sha: str) -> bool:
    """Algum registo ainda aponta para este ficheiro? (o armazém é endereçado por conteúdo)"""
    return any(conn.execute(f"SELECT 1 FROM {t} WHERE {c} = %s LIMIT 1", (sha,)).fetchone()  # noqa: S608
               for t, c in REFERENCIAS)


def envios_por_reconciliar(conn: psycopg.Connection) -> int:
    """Envios que ficaram a meio: podem já ter saído, por isso não se repetem sem confirmar."""
    row = conn.execute("SELECT count(*) FROM envio_versao WHERE estado IN ('a_enviar', 'enviado_canal')").fetchone()
    return int(row[0]) if row else 0


def trabalhos_por_rever(conn: psycopg.Connection) -> int:
    """Trabalhos da fila que voltariam a correr e podem repetir efeitos já produzidos."""
    row = conn.execute("SELECT count(*) FROM job WHERE estado IN ('pendente', 'a_correr')").fetchone()
    return int(row[0]) if row else 0


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    comando = args[0] if args else ""
    if comando not in ("verificar", "avancar"):
        print("uso: restauro verificar | restauro avancar [--margem N]")
        return 2
    with psycopg.connect(database_url(), autocommit=True) as conn:
        if comando == "avancar":
            margem = int(args[args.index("--margem") + 1]) if "--margem" in args else MARGEM
            print(f"numeração avançada: {avancar_sequencia(conn, margem=margem)}")
            return 0
        problemas = verificar_objetos(conn, Path(os.environ.get("LACATONI_STORAGE_DIR", "var/storage")))
        for p in problemas:
            print(f"{p.problema}: {p.sha256} ({p.origem})")
        print(f"ficheiros com problemas: {len(problemas)}")
        print(f"envios por reconciliar: {envios_por_reconciliar(conn)}")
        print(f"trabalhos por rever: {trabalhos_por_rever(conn)}")
        return 1 if problemas else 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
