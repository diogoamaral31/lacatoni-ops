"""PE-008: utilizadores e papéis. Só a administração os gere, ninguém se tira a si próprio a
administração e tudo fica na auditoria.

O primeiro administrador não se pode criar pela app (ninguém entraria para o fazer):
`python -m lacatoni_ops.platform.utilizadores --admin email nome`. A mesma linha de comandos dá um link novo
(`--convite email`) ou repõe o segundo fator (`--repor-2fa email`) se a única pessoa da administração perder o acesso."""
from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Collection, Sequence
from dataclasses import dataclass

import psycopg

from . import acesso
from .auditoria import registar
from .authz import Acao, Papel, Recusado, Utilizador, exigir
from .db import database_url

_LOCK = 8008      # serializa as alterações: dois administradores não se anulam um ao outro
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


@dataclass(frozen=True)
class Ficha:
    id: int
    email: str
    nome: str
    ativo: bool
    papeis: tuple[str, ...]
    senha: bool = False            # já definiu a palavra-passe
    dois_fatores: bool = False     # configurou a app autenticadora


def _email(valor: str) -> str:
    valor = valor.strip().lower()
    if len(valor) > 254 or not _EMAIL.fullmatch(valor):
        raise ValueError("email inválido")
    return valor


def _nome(valor: str) -> str:
    valor = valor.strip()
    if not valor or len(valor) > 120:
        raise ValueError("nome obrigatório (até 120 caracteres)")
    return valor


def _papeis(valores: Collection[str]) -> set[Papel]:
    try:
        return {Papel(p) for p in valores}
    except ValueError:
        raise ValueError(f"papel desconhecido; os papéis são: {', '.join(p.value for p in Papel)}") from None


def listar(conn: psycopg.Connection) -> list[Ficha]:
    return [Ficha(int(r[0]), str(r[1]), str(r[2]), bool(r[3]), tuple(r[4]), bool(r[5]), bool(r[6])) for r in conn.execute(
        "SELECT u.id, u.email, u.nome, u.ativo,"
        " coalesce(array_agg(p.papel ORDER BY p.papel) FILTER (WHERE p.papel IS NOT NULL), '{}'),"
        " u.senha_hash IS NOT NULL, u.totp_nonce IS NOT NULL"
        " FROM utilizador u LEFT JOIN utilizador_papel p ON p.utilizador_id = u.id"
        " GROUP BY u.id ORDER BY u.ativo DESC, u.nome, u.id")]


def _exigir_admin(conn: psycopg.Connection, autor: Utilizador) -> None:
    """A sessão pode ser antiga: o que conta é o que está na base, já dentro do lock."""
    exigir(autor, Acao.GERIR_UTILIZADORES)
    if conn.execute("SELECT 1 FROM utilizador u JOIN utilizador_papel p ON p.utilizador_id = u.id"
                    " WHERE u.id = %s AND u.ativo AND p.papel = %s",
                    (autor.id, Papel.ADMINISTRACAO.value)).fetchone() is None:
        raise Recusado(f"utilizador {autor.id} já não é administrador")


def _gravar_papeis(conn: psycopg.Connection, uid: int, papeis: set[Papel]) -> None:
    conn.execute("DELETE FROM utilizador_papel WHERE utilizador_id = %s", (uid,))
    for p in sorted(papeis):
        conn.execute("INSERT INTO utilizador_papel (utilizador_id, papel) VALUES (%s, %s)", (uid, p.value))


def _inserir(conn: psycopg.Connection, email: str, nome: str, papeis: set[Papel], autor: int | None) -> int:
    row = conn.execute("INSERT INTO utilizador (email, nome) VALUES (%s, %s) RETURNING id", (email, nome)).fetchone()
    if row is None:
        raise RuntimeError("falha ao criar utilizador")
    uid = int(row[0])
    _gravar_papeis(conn, uid, papeis)
    registar(conn, utilizador_id=autor, acao="utilizador_criado", objeto_tipo="utilizador", objeto_id=uid,
             dados={"papeis": sorted(p.value for p in papeis)})
    return uid


def criar(conn: psycopg.Connection, *, email: str, nome: str, papeis: Collection[str],
          autor: Utilizador) -> int:
    limpo_email, limpo_nome, limpos = _email(email), _nome(nome), _papeis(papeis)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK,))
        _exigir_admin(conn, autor)
        return _inserir(conn, limpo_email, limpo_nome, limpos, autor.id)


def atualizar(conn: psycopg.Connection, *, utilizador_id: int, autor: Utilizador, nome: str | None = None,
              papeis: Collection[str] | None = None, ativo: bool | None = None) -> None:
    """Muda só o que vier (None = não mexer)."""
    novo_nome = None if nome is None else _nome(nome)
    novos = None if papeis is None else _papeis(papeis)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK,))
        _exigir_admin(conn, autor)
        antes = next((f for f in listar(conn) if f.id == utilizador_id), None)
        if antes is None:
            raise LookupError(f"utilizador {utilizador_id} não existe")
        if utilizador_id == autor.id and (ativo is False or (novos is not None and Papel.ADMINISTRACAO not in novos)):
            raise Recusado("não te podes desativar nem retirar a ti próprio a administração")
        conn.execute("UPDATE utilizador SET nome = coalesce(%s, nome), ativo = coalesce(%s, ativo) WHERE id = %s",
                     (novo_nome, ativo, utilizador_id))
        if novos is not None:
            _gravar_papeis(conn, utilizador_id, novos)
        promovido = novos is not None and Papel.ADMINISTRACAO in novos and Papel.ADMINISTRACAO.value not in antes.papeis
        if ativo is False or promovido:     # quem passa a administrar volta a entrar, já com o segundo fator
            conn.execute("DELETE FROM sessao WHERE utilizador_id = %s", (utilizador_id,))
        registar(conn, utilizador_id=autor.id, acao="utilizador_alterado", objeto_tipo="utilizador",
                 objeto_id=utilizador_id,
                 dados={"antes": {"ativo": antes.ativo, "papeis": list(antes.papeis)},
                        "depois": {"ativo": antes.ativo if ativo is None else ativo,
                                   "papeis": list(antes.papeis) if novos is None
                                   else sorted(p.value for p in novos)},
                        "nome_alterado": novo_nome is not None and novo_nome != antes.nome})


def criar_primeiro_admin(conn: psycopg.Connection, *, email: str, nome: str) -> int:
    """Só quando não há nenhum administrador ativo. Se o email já existir, promove e reativa."""
    limpo_email, limpo_nome = _email(email), _nome(nome)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK,))
        if any(f.ativo and Papel.ADMINISTRACAO.value in f.papeis for f in listar(conn)):
            raise Recusado("já existe um administrador ativo: os outros criam-se na app")
        existente = next((f for f in listar(conn) if f.email.lower() == limpo_email), None)
        if existente is None:
            return _inserir(conn, limpo_email, limpo_nome, {Papel.ADMINISTRACAO}, None)
        conn.execute("UPDATE utilizador SET ativo = true WHERE id = %s", (existente.id,))
        _gravar_papeis(conn, existente.id, {*_papeis(existente.papeis), Papel.ADMINISTRACAO})
        registar(conn, utilizador_id=None, acao="utilizador_promovido", objeto_tipo="utilizador",
                 objeto_id=existente.id)
        return existente.id


def _por_email(conn: psycopg.Connection, email: str) -> int:
    row = conn.execute("SELECT id FROM utilizador WHERE lower(email) = %s AND ativo", (_email(email),)).fetchone()
    if row is None:
        raise LookupError(f"não há um utilizador ativo com o email {email}")
    return int(row[0])


def _link(token: str) -> str:
    return f"link para definir a palavra-passe (72 h, uso único): <endereço da app>/#/definir/{token}"


def correr(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lacatoni_ops.platform.utilizadores", description=__doc__)
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--admin", nargs=2, metavar=("EMAIL", "NOME"), help="cria o primeiro administrador")
    grupo.add_argument("--convite", metavar="EMAIL", help="novo link para definir a palavra-passe")
    grupo.add_argument("--repor-2fa", metavar="EMAIL", help="no próximo login configura outra vez a app autenticadora")
    args = parser.parse_args(argv)
    try:
        with psycopg.connect(database_url(), autocommit=True) as conn:
            if args.admin:
                uid = criar_primeiro_admin(conn, email=args.admin[0], nome=args.admin[1])
                print(f"administrador criado (utilizador {uid})")
                print(_link(acesso.criar_convite(conn, utilizador_id=uid, autor=None)))
            elif args.convite:
                print(_link(acesso.criar_convite(conn, utilizador_id=_por_email(conn, args.convite), autor=None)))
            else:
                acesso.repor_segundo_fator(conn, utilizador_id=_por_email(conn, args.repor_2fa), autor=None)
                print("segundo fator reposto: configura-se no próximo login")
    except (Recusado, ValueError, LookupError) as exc:
        print(f"falhou: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(correr())
