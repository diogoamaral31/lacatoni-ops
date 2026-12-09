from __future__ import annotations

import psycopg


def is_enabled(conn: psycopg.Connection, nome: str) -> bool:
    """Flag desconhecida levanta erro: um nome errado nunca se confunde com "desligada"."""
    row = conn.execute("SELECT ativa FROM feature_flag WHERE nome = %s", (nome,)).fetchone()
    if row is None:
        raise KeyError(f"feature flag desconhecida: {nome}")
    return bool(row[0])


def set_flag(conn: psycopg.Connection, nome: str, ativa: bool, *, autor: str) -> None:
    """Alteração auditada: guarda quem alterou. (A regra de duas pessoas, PE-115, vem depois.)"""
    if not autor:
        raise ValueError("autor obrigatório")
    updated = conn.execute(
        "UPDATE feature_flag SET ativa = %s, atualizado_por = %s, atualizado_em = now()"
        " WHERE nome = %s",
        (ativa, autor, nome),
    ).rowcount
    if updated == 0:
        raise KeyError(f"feature flag desconhecida: {nome}")
