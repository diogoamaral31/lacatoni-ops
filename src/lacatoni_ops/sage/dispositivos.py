"""PE-202: a instalação da Bridge autorizada a falar com a app. Há uma ativa de cada vez (D22). O token
dura pouco, roda-se pela própria API e só se guarda o hash."""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

import psycopg

from lacatoni_ops.comercial import Conflito
from lacatoni_ops.platform.auditoria import registar
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir

VALIDADE = timedelta(hours=72)          # aguenta um fim de semana com o servidor do Sage desligado


@dataclass(frozen=True)
class Dispositivo:
    id: int
    nome: str
    criado_em: datetime
    expira_em: datetime
    heartbeat_em: datetime | None
    revogado_em: datetime | None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def criar_dispositivo(conn: psycopg.Connection, *, nome: str, autor: Utilizador) -> str:
    """Autoriza uma Bridge e devolve o token, que só se vê agora."""
    exigir(autor, Acao.GERIR_BRIDGE)
    if not nome.strip():
        raise ValueError("nome obrigatório")
    token = secrets.token_urlsafe(32)
    with conn.transaction():
        row = conn.execute("INSERT INTO sage_dispositivo (nome, token_hash, expira_em, criado_por)"
                           " VALUES (%s, %s, now() + %s, %s) ON CONFLICT DO NOTHING RETURNING id",
                           (nome.strip(), _hash(token), VALIDADE, autor.id)).fetchone()
        if row is None:
            raise Conflito("já há uma Bridge autorizada: revoga-a primeiro")
        registar(conn, utilizador_id=autor.id, acao="bridge.autorizada", objeto_tipo="sage_dispositivo",
                 objeto_id=int(row[0]), dados={"nome": nome.strip()})
    return token


def revogar_dispositivo(conn: psycopg.Connection, *, dispositivo_id: int, autor: Utilizador) -> None:
    exigir(autor, Acao.GERIR_BRIDGE)
    with conn.transaction():
        if not conn.execute("UPDATE sage_dispositivo SET revogado_em = now() WHERE id = %s AND revogado_em IS NULL",
                            (dispositivo_id,)).rowcount:
            raise LookupError("essa Bridge não existe ou já foi revogada")
        registar(conn, utilizador_id=autor.id, acao="bridge.revogada", objeto_tipo="sage_dispositivo",
                 objeto_id=dispositivo_id)


def listar_dispositivos(conn: psycopg.Connection, *, autor: Utilizador) -> list[Dispositivo]:
    exigir(autor, Acao.GERIR_BRIDGE)
    return [Dispositivo(*r) for r in conn.execute(
        "SELECT id, nome, criado_em, expira_em, heartbeat_em, revogado_em FROM sage_dispositivo ORDER BY id DESC")]


def autenticar_dispositivo(conn: psycopg.Connection, token: str) -> int | None:
    """O dispositivo deste token, ou None. O primeiro uso do token novo mata o anterior."""
    h = _hash(token)
    row = conn.execute("UPDATE sage_dispositivo SET anterior_hash = NULL, anterior_expira_em = NULL"
                       " WHERE token_hash = %s AND revogado_em IS NULL AND expira_em > now() RETURNING id",
                       (h,)).fetchone()
    row = row or conn.execute("SELECT id FROM sage_dispositivo WHERE anterior_hash = %s AND revogado_em IS NULL"
                              " AND anterior_expira_em > now()", (h,)).fetchone()
    return int(row[0]) if row else None


def rodar_token(conn: psycopg.Connection, dispositivo_id: int) -> str:
    """Token novo. O atual vale até o novo ser usado: se a resposta se perder, a Bridge não fica de fora."""
    token = secrets.token_urlsafe(32)
    conn.execute(
        "UPDATE sage_dispositivo SET anterior_hash = coalesce(anterior_hash, token_hash),"
        " anterior_expira_em = coalesce(anterior_expira_em, expira_em), token_hash = %s, expira_em = now() + %s"
        " WHERE id = %s", (_hash(token), VALIDADE, dispositivo_id))
    return token


def registar_heartbeat(conn: psycopg.Connection, dispositivo_id: int) -> None:
    conn.execute("UPDATE sage_dispositivo SET heartbeat_em = now() WHERE id = %s", (dispositivo_id,))
    conn.execute("INSERT INTO sage_heartbeat (dispositivo_id) VALUES (%s)", (dispositivo_id,))   # KS5, KS6
