"""PE-008 (ADR-0005): login próprio.

- Todos entram com email e palavra-passe. A palavra-passe define-se por um link de uso único (72 h) que a
  administração entrega à pessoa; a app nunca a vê nem a envia.
- A administração tem também um segundo fator: o código de 6 dígitos de uma app autenticadora. Configura-se no
  primeiro login e dá 10 códigos de recuperação, cada um de uso único.
- Ao fim de 5 falhas em 15 minutos o email fica bloqueado durante o resto da janela, exista ou não;
  um endereço com 30 falhas também.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from datetime import timedelta

import psycopg

from . import senhas, totp
from .auditoria import registar
from .authz import Acao, Papel, Recusado, Utilizador, exigir
from .segredos import obter_segredo
from .sessoes import criar_sessao

__all__ = ["Recusado"]

DURACAO_CONVITE = timedelta(hours=72)
PRAZO_DESAFIO = timedelta(minutes=5)
TENTATIVAS_2FA = 5
FALHAS_MAX = 5
FALHAS_MAX_IP = 30
JANELA_FALHAS = timedelta(minutes=15)
N_RECUPERACAO = 10


class AcessoRecusado(Exception):
    """Credenciais erradas. A mensagem é sempre a mesma: não revela se o email existe."""


class Bloqueado(Exception):
    pass


class ConviteInvalido(Exception):
    pass


@dataclass(frozen=True)
class Entrada:
    sessao: str | None = None          # login completo
    desafio: str | None = None         # falta o segundo fator
    configurar: bool = False           # falta configurar a app autenticadora
    segredo: str | None = None
    uri: str | None = None


def agora() -> float:
    return time.time()


def _hash(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


def _chave_2fa() -> bytes:
    return obter_segredo("LACATONI_2FA_SECRET", padrao_dev="dev-2fa-" + "y" * 40).encode()


def _segredo(utilizador_id: int, nonce: str) -> str:
    return totp.segredo_derivado(_chave_2fa(), f"{utilizador_id}:{nonce}")


def _recuperacao(codigo: str) -> str:
    return _hash(codigo.replace("-", "").replace(" ", "").upper())


def criar_convite(conn: psycopg.Connection, *, utilizador_id: int, autor: Utilizador | None) -> str:
    """Novo link para definir a palavra-passe; o anterior por usar deixa de servir. `autor=None`: linha de comandos."""
    if autor is not None:
        exigir(autor, Acao.GERIR_UTILIZADORES)
    token = secrets.token_urlsafe(32)
    with conn.transaction():
        if conn.execute("SELECT 1 FROM utilizador WHERE id = %s FOR UPDATE", (utilizador_id,)).fetchone() is None:
            raise LookupError(f"utilizador {utilizador_id} não existe")
        conn.execute("UPDATE convite SET usado_em = now() WHERE utilizador_id = %s AND usado_em IS NULL", (utilizador_id,))
        conn.execute("INSERT INTO convite (token_hash, utilizador_id, criado_por, expira_em) VALUES (%s, %s, %s, now() + %s)",
                     (_hash(token), utilizador_id, autor.id if autor else None, DURACAO_CONVITE))
        registar(conn, utilizador_id=autor.id if autor else None, acao="convite_criado", objeto_tipo="utilizador",
                 objeto_id=utilizador_id)
    return token


def definir_senha(conn: psycopg.Connection, *, token: str, senha: str) -> int:
    """Gasta o link e acaba as sessões abertas. Uma palavra-passe fraca não gasta o link."""
    with conn.transaction():
        row = conn.execute(
            "SELECT c.utilizador_id, u.email, u.ativo FROM convite c JOIN utilizador u ON u.id = c.utilizador_id"
            " WHERE c.token_hash = %s AND c.usado_em IS NULL AND c.expira_em > now() FOR UPDATE OF c",
            (_hash(token),)).fetchone()
        if row is None or not row[2]:
            raise ConviteInvalido("o link é inválido ou já expirou: pede um novo à administração")
        uid = int(row[0])
        senhas.validar(senha, email=str(row[1]))
        conn.execute("UPDATE convite SET usado_em = now() WHERE token_hash = %s", (_hash(token),))
        conn.execute("UPDATE utilizador SET senha_hash = %s, senha_definida_em = now() WHERE id = %s",
                     (senhas.gerar_hash(senha), uid))
        conn.execute("DELETE FROM sessao WHERE utilizador_id = %s", (uid,))
        conn.execute("DELETE FROM desafio_login WHERE utilizador_id = %s", (uid,))
        registar(conn, utilizador_id=uid, acao="senha_definida", objeto_tipo="utilizador", objeto_id=uid)
    return uid


def _bloqueado(conn: psycopg.Connection, email: str, ip: str) -> bool:
    row = conn.execute(
        "SELECT count(*) FILTER (WHERE email = %(e)s), count(*) FILTER (WHERE ip = %(i)s) FROM tentativa_login"
        " WHERE em > now() - %(j)s AND (email = %(e)s OR ip = %(i)s)", {"e": email, "i": ip, "j": JANELA_FALHAS}).fetchone()
    return bool(row and (row[0] >= FALHAS_MAX or row[1] >= FALHAS_MAX_IP))


def entrar(conn: psycopg.Connection, *, email: str, senha: str, ip: str) -> Entrada:
    email = email.strip().lower()
    if _bloqueado(conn, email, ip):
        raise Bloqueado("demasiadas tentativas: espera 15 minutos e tenta outra vez")
    row = conn.execute(
        "SELECT u.id, u.senha_hash, u.ativo, u.totp_nonce, EXISTS (SELECT 1 FROM utilizador_papel p"
        " WHERE p.utilizador_id = u.id AND p.papel = %s) FROM utilizador u WHERE lower(u.email) = %s",
        (Papel.ADMINISTRACAO.value, email)).fetchone()
    certa = senhas.verificar(senha, row[1]) if row else senhas.verificar_sem_conta(senha)
    if row is None or not certa or not row[2]:
        with conn.transaction():
            conn.execute("DELETE FROM tentativa_login WHERE em < now() - interval '1 day'")
            conn.execute("INSERT INTO tentativa_login (email, ip) VALUES (%s, %s)", (email, ip))
        raise AcessoRecusado("email ou palavra-passe errados")
    uid = int(row[0])
    conn.execute("DELETE FROM tentativa_login WHERE email = %s", (email,))
    if not row[4]:
        return Entrada(sessao=criar_sessao(conn, uid))
    configurar = row[3] is None
    nonce = secrets.token_hex(16) if configurar else str(row[3])
    desafio = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO desafio_login (token_hash, utilizador_id, totp_nonce, configurar) VALUES (%s, %s, %s, %s)",
                 (_hash(desafio), uid, nonce, configurar))
    if not configurar:
        return Entrada(desafio=desafio)
    segredo = _segredo(uid, nonce)
    return Entrada(desafio=desafio, configurar=True, segredo=segredo, uri=totp.uri(segredo, email))


def confirmar(conn: psycopg.Connection, *, desafio: str, codigo: str) -> tuple[str, list[str] | None]:
    """O segundo passo. Devolve a sessão e, na configuração, os códigos de recuperação (mostram-se uma vez)."""
    codigo = codigo.strip().replace(" ", "")
    sessao, codigos, falhou = "", None, False
    with conn.transaction():
        row = conn.execute(
            "SELECT d.utilizador_id, d.totp_nonce, d.configurar, u.totp_ultimo_passo, u.ativo"
            " FROM desafio_login d JOIN utilizador u ON u.id = d.utilizador_id WHERE d.token_hash = %s"
            " AND d.criado_em > now() - %s AND d.tentativas < %s FOR UPDATE OF d, u",
            (_hash(desafio), PRAZO_DESAFIO, TENTATIVAS_2FA)).fetchone()
        if row is None or not row[4]:
            raise AcessoRecusado("o código está errado ou expirou: volta a entrar")
        uid, nonce, configurar = int(row[0]), str(row[1]), bool(row[2])
        passo = totp.verificar(_segredo(uid, nonce), codigo, agora=agora(), ultimo_passo=row[3])
        recuperado = passo is None and not configurar and conn.execute(
            "UPDATE codigo_recuperacao SET usado_em = now() WHERE utilizador_id = %s AND codigo_hash = %s"
            " AND usado_em IS NULL RETURNING 1", (uid, _recuperacao(codigo))).fetchone() is not None
        if passo is None and not recuperado:
            conn.execute("UPDATE desafio_login SET tentativas = tentativas + 1 WHERE token_hash = %s", (_hash(desafio),))
            falhou = True
        else:
            conn.execute("DELETE FROM desafio_login WHERE token_hash = %s", (_hash(desafio),))
            if passo is not None:
                conn.execute("UPDATE utilizador SET totp_ultimo_passo = %s WHERE id = %s", (passo, uid))
            if configurar:
                codigos = [f"{c[:4]}-{c[4:]}" for c in (base64.b32encode(secrets.token_bytes(5)).decode()
                                                        for _ in range(N_RECUPERACAO))]
                conn.execute("UPDATE utilizador SET totp_nonce = %s WHERE id = %s", (nonce, uid))
                conn.execute("DELETE FROM codigo_recuperacao WHERE utilizador_id = %s", (uid,))
                for c in codigos:
                    conn.execute("INSERT INTO codigo_recuperacao (utilizador_id, codigo_hash) VALUES (%s, %s)",
                                 (uid, _recuperacao(c)))
                registar(conn, utilizador_id=uid, acao="segundo_fator_configurado", objeto_tipo="utilizador",
                         objeto_id=uid)
            elif recuperado:
                registar(conn, utilizador_id=uid, acao="codigo_recuperacao_usado", objeto_tipo="utilizador",
                         objeto_id=uid)
            sessao = criar_sessao(conn, uid)
    if falhou:              # a tentativa conta mesmo que se recuse: fica gravada antes da exceção
        raise AcessoRecusado("o código está errado ou expirou: volta a entrar")
    return sessao, codigos


def repor_segundo_fator(conn: psycopg.Connection, *, utilizador_id: int, autor: Utilizador | None) -> None:
    """Para quem perdeu o telemóvel: no próximo login configura outra vez. `autor=None`: linha de comandos."""
    if autor is not None:
        exigir(autor, Acao.GERIR_UTILIZADORES)
    with conn.transaction():
        if conn.execute("UPDATE utilizador SET totp_nonce = NULL, totp_ultimo_passo = NULL WHERE id = %s",
                        (utilizador_id,)).rowcount == 0:
            raise LookupError(f"utilizador {utilizador_id} não existe")
        for tabela in ("codigo_recuperacao", "desafio_login", "sessao"):
            conn.execute(f"DELETE FROM {tabela} WHERE utilizador_id = %s", (utilizador_id,))  # noqa: S608
        registar(conn, utilizador_id=autor.id if autor else None, acao="segundo_fator_reposto",
                 objeto_tipo="utilizador", objeto_id=utilizador_id)
