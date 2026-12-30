"""Funções que se ligam e desligam sem publicar código.

`python -m lacatoni_ops.platform.flags --listar | --desligar NOME --autor EMAIL | --ligar NOME --autor EMAIL`: o
interruptor de emergência (PE-214). Só para administradores, e fica na auditoria. Ligar a escrita no Sage é só do superadmin."""
from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

import psycopg

SUPERADMIN = "superadmin"      # papel ainda por criar: até lá ninguém liga a escrita no Sage por aqui
SO_SUPERADMIN_LIGA = frozenset({"sage.escrita", "sage.documento_pela_api"})     # desligar basta um administrador
SO_NA_APP = frozenset({"sku.aprovacao_humana"})      # tem critério próprio e duas pessoas (PE-115)


def is_enabled(conn: psycopg.Connection, nome: str) -> bool:
    """Flag desconhecida levanta erro: um nome errado nunca se confunde com "desligada"."""
    row = conn.execute("SELECT ativa FROM feature_flag WHERE nome = %s", (nome,)).fetchone()
    if row is None:
        raise KeyError(f"feature flag desconhecida: {nome}")
    return bool(row[0])


def set_flag(conn: psycopg.Connection, nome: str, ativa: bool, *, autor: str) -> None:
    """Alteração auditada: guarda quem alterou."""
    if not autor:
        raise ValueError("autor obrigatório")
    updated = conn.execute(
        "UPDATE feature_flag SET ativa = %s, atualizado_por = %s, atualizado_em = now()"
        " WHERE nome = %s",
        (ativa, autor, nome),
    ).rowcount
    if updated == 0:
        raise KeyError(f"feature flag desconhecida: {nome}")


def _autor(conn: psycopg.Connection, email: str, papeis: Sequence[str]) -> int:
    row = conn.execute("SELECT u.id FROM utilizador u JOIN utilizador_papel p ON p.utilizador_id = u.id"
                       " WHERE lower(u.email) = lower(%s) AND u.ativo AND p.papel = ANY(%s)",
                       (email.strip(), list(papeis))).fetchone()
    if row is None:
        raise ValueError(f"{email} não tem permissão: é preciso ser {' ou '.join(papeis)}, com a conta ativa")
    return int(row[0])


def _alterar(conn: psycopg.Connection, nome: str, ativa: bool, autor: str) -> None:
    from .auditoria import registar

    if nome in SO_NA_APP:
        raise ValueError(f"{nome} só se altera na app, com o seu critério")
    so_superadmin = ativa and nome in SO_SUPERADMIN_LIGA
    pessoa = _autor(conn, autor, [SUPERADMIN] if so_superadmin else ["administracao", SUPERADMIN])
    with conn.transaction():
        set_flag(conn, nome, ativa, autor=str(pessoa))
        registar(conn, utilizador_id=pessoa, acao="flag_alterada", objeto_tipo="feature_flag", objeto_id=nome,
                 dados={"ativa": ativa})


def correr(argv: Sequence[str] | None = None) -> int:
    from .db import database_url

    parser = argparse.ArgumentParser(prog="python -m lacatoni_ops.platform.flags", description=__doc__)
    modo = parser.add_mutually_exclusive_group(required=True)
    modo.add_argument("--listar", action="store_true")
    modo.add_argument("--desligar", metavar="NOME")
    modo.add_argument("--ligar", metavar="NOME")
    parser.add_argument("--autor", metavar="EMAIL", help="quem decide")
    a = parser.parse_args(argv)
    with psycopg.connect(database_url(), autocommit=True) as conn:
        if not a.listar:
            nome = a.ligar or a.desligar
            try:
                if not a.autor:
                    raise ValueError("falta --autor")
                _alterar(conn, nome, bool(a.ligar), a.autor)
            except (ValueError, KeyError) as exc:
                print(f"falhou: {exc.args[0]}", file=sys.stderr)
                return 1
        for nome, ativa, em in conn.execute("SELECT nome, ativa, atualizado_em FROM feature_flag ORDER BY nome"):
            print(f"{nome}: {'ligada' if ativa else 'desligada'} (desde {em:%Y-%m-%d %H:%M})")
    return 0


if __name__ == "__main__":
    sys.exit(correr())
