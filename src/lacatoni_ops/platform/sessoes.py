"""PE-008: sessões no servidor e ligação da conta Microsoft a um utilizador da app.

Não se criam utilizadores no login: a administração cria-os antes. No primeiro login liga-se pelo
email; daí em diante só conta o identificador imutável da conta (`oid`)."""
from __future__ import annotations

import hashlib
from datetime import timedelta

import psycopg

from .auditoria import registar
from .oidc import Identidade, segredo_aleatorio

DURACAO = timedelta(hours=10)
PRAZO_LOGIN = timedelta(minutes=10)


def _hash(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


def iniciar_login(conn: psycopg.Connection) -> tuple[str, str, str]:
    """(state, nonce, verifier) de um login que começa; limpa os que expiraram."""
    state, nonce, verifier = segredo_aleatorio(), segredo_aleatorio(), segredo_aleatorio()
    conn.execute("DELETE FROM login_pendente WHERE criada_em < now() - %s", (PRAZO_LOGIN,))
    conn.execute("INSERT INTO login_pendente (state_hash, nonce, verifier) VALUES (%s, %s, %s)",
                 (_hash(state), nonce, verifier))
    return state, nonce, verifier


def consumir_login(conn: psycopg.Connection, state: str) -> tuple[str, str] | None:
    """(nonce, verifier), uma única vez e dentro do prazo."""
    row = conn.execute("DELETE FROM login_pendente WHERE state_hash = %s AND criada_em > now() - %s"
                       " RETURNING nonce, verifier", (_hash(state), PRAZO_LOGIN)).fetchone()
    return (str(row[0]), str(row[1])) if row else None


def ligar_identidade(conn: psycopg.Connection, identidade: Identidade) -> int | None:
    """O utilizador ativo desta conta Microsoft; None se não tem acesso."""
    with conn.transaction():
        row = conn.execute("SELECT id, ativo FROM utilizador WHERE entra_oid = %s FOR UPDATE",
                           (identidade.oid,)).fetchone()
        if row:
            return int(row[0]) if row[1] else None
        row = conn.execute("UPDATE utilizador SET entra_oid = %s WHERE lower(email) = lower(%s)"
                           " AND entra_oid IS NULL AND ativo RETURNING id",
                           (identidade.oid, identidade.email.strip())).fetchone()
        if row is None:
            return None
        registar(conn, utilizador_id=int(row[0]), acao="identidade_ligada", objeto_tipo="utilizador",
                 objeto_id=int(row[0]))
        return int(row[0])


def criar_sessao(conn: psycopg.Connection, utilizador_id: int) -> str:
    token = segredo_aleatorio()
    with conn.transaction():
        conn.execute("DELETE FROM sessao WHERE expira_em < now()")
        conn.execute("INSERT INTO sessao (token_hash, utilizador_id, expira_em) VALUES (%s, %s, now() + %s)",
                     (_hash(token), utilizador_id, DURACAO))
        registar(conn, utilizador_id=utilizador_id, acao="sessao_iniciada", objeto_tipo="utilizador",
                 objeto_id=utilizador_id)
    return token


def utilizador_da_sessao(conn: psycopg.Connection, token: str) -> int | None:
    row = conn.execute("SELECT utilizador_id FROM sessao WHERE token_hash = %s AND expira_em > now()",
                       (_hash(token),)).fetchone()
    return int(row[0]) if row else None


def terminar_sessao(conn: psycopg.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessao WHERE token_hash = %s", (_hash(token),))
