"""PE-501: canal entre equipas dentro da app, e o canal que cada pessoa prefere. É mais um adaptador da
porta `CanalInterno`: `comercial` e `design` não mudam."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

import psycopg

from .portas import CanalIndisponivel, CanalInterno, Notificacao

CANAIS = ("app", "email")


@dataclass(frozen=True)
class ItemInbox:
    id: int
    assunto: str
    corpo: str
    criada_em: datetime
    lida: bool


def _utilizadores(conn: psycopg.Connection, destinatario: str) -> list[int]:
    """`utilizador:ID` ou `papel:X` -> pessoas ativas. Ninguém a quem dizer é uma falha, não um envio."""
    tipo, _, valor = destinatario.partition(":")
    if tipo == "utilizador":
        rows = conn.execute("SELECT id FROM utilizador WHERE id = %s AND ativo", (int(valor),)).fetchall()
    elif tipo == "papel":
        rows = conn.execute("SELECT u.id FROM utilizador u JOIN utilizador_papel p ON p.utilizador_id = u.id"
                            " WHERE p.papel = %s AND u.ativo ORDER BY u.id", (valor,)).fetchall()
    else:
        raise ValueError(f"destinatário desconhecido: {destinatario}")
    if not rows:
        raise CanalIndisponivel(f"ninguém ativo para {destinatario}")
    return [int(r[0]) for r in rows]


def preferencia_de(conn: psycopg.Connection, utilizador_id: int) -> str:
    row = conn.execute("SELECT canal FROM preferencia_canal WHERE utilizador_id = %s", (utilizador_id,)).fetchone()
    return str(row[0]) if row else "app"


def definir_preferencia(conn: psycopg.Connection, utilizador_id: int, canal: str) -> None:
    if canal not in CANAIS:
        raise ValueError(f"canal desconhecido: {canal}")
    conn.execute("INSERT INTO preferencia_canal (utilizador_id, canal) VALUES (%s, %s) ON CONFLICT (utilizador_id)"
                 " DO UPDATE SET canal = EXCLUDED.canal", (utilizador_id, canal))


class CanalInApp:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def entregar(self, utilizador_id: int, n: Notificacao) -> None:
        self._conn.execute(
            "INSERT INTO notificacao_inapp (chave, utilizador_id, assunto, corpo) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (chave) DO NOTHING", (f"{n.chave}:{utilizador_id}", utilizador_id, n.assunto, n.corpo))

    def notificar(self, n: Notificacao) -> None:
        try:
            with self._conn.transaction():
                for uid in _utilizadores(self._conn, n.destinatario):
                    self.entregar(uid, n)
        except psycopg.OperationalError as e:
            raise CanalIndisponivel("base de dados indisponível") from e


class CanalPorPreferencia:
    """Cada pessoa recebe no canal que escolheu. Sem adaptador de email (ainda não há), fica na app."""

    def __init__(self, conn: psycopg.Connection, *, email: CanalInterno | None = None) -> None:
        self._conn = conn
        self._app = CanalInApp(conn)
        self._email = email

    def notificar(self, n: Notificacao) -> None:
        try:
            for uid in _utilizadores(self._conn, n.destinatario):
                if self._email and preferencia_de(self._conn, uid) == "email":
                    self._email.notificar(replace(n, chave=f"{n.chave}:{uid}", destinatario=f"utilizador:{uid}"))
                else:
                    self._app.entregar(uid, n)
        except psycopg.OperationalError as e:
            raise CanalIndisponivel("base de dados indisponível") from e


def ler_inbox(conn: psycopg.Connection, utilizador_id: int, *, limite: int = 50) -> list[ItemInbox]:
    return [ItemInbox(int(r[0]), r[1], r[2], r[3], r[4] is not None) for r in conn.execute(
        "SELECT id, assunto, corpo, criada_em, lida_em FROM notificacao_inapp WHERE utilizador_id = %s"
        " ORDER BY id DESC LIMIT %s", (utilizador_id, limite))]


def marcar_lida(conn: psycopg.Connection, utilizador_id: int, item_id: int) -> None:
    n = conn.execute("UPDATE notificacao_inapp SET lida_em = coalesce(lida_em, now()) WHERE id = %s"
                     " AND utilizador_id = %s", (item_id, utilizador_id)).rowcount
    if not n:
        raise LookupError(f"notificação {item_id} não existe")
