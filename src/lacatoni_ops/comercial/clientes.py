"""Clientes e contactos (PE-101): importação idempotente do Sage, contactos com papel e
"pode aprovar" (C18), e sugestão de cliente pelo remetente (C05: só sugere, nunca associa)."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import psycopg

PAPEIS_CONTACTO = ("comprador", "aprovador", "financeiro", "design", "outro")
# Domínios de serviços de email genéricos: não identificam um cliente.
DOMINIOS_GENERICOS = frozenset({
    "gmail.com", "hotmail.com", "outlook.com", "live.com", "yahoo.com", "icloud.com", "sapo.pt",
    "mail.pt", "netcabo.pt", "clix.pt", "msn.com", "protonmail.com", "googlemail.com",
})


@dataclass(frozen=True)
class ClienteSage:
    codigo: str
    nome: str


@dataclass(frozen=True)
class ResultadoImportacao:
    criados: int
    atualizados: int
    desativados: int
    reativados: int


def importar_clientes(conn: psycopg.Connection, clientes: Iterable[ClienteSage]) -> ResultadoImportacao:
    """Idempotente. Um cliente ausente do Sage fica inativo, nunca apagado. Uma leitura vazia
    é recusada: seria desativar todos por causa de uma falha de leitura."""
    lidos = {c.codigo.strip(): c.nome.strip() for c in clientes if c.codigo and c.codigo.strip()}
    if not lidos:
        raise ValueError("leitura do Sage vazia: não se desativa nada")
    criados = atualizados = reativados = 0
    with conn.transaction():
        existentes = {r[0]: (r[1], r[2]) for r in conn.execute(
            "SELECT codigo_sage, nome, ativo FROM cliente WHERE codigo_sage IS NOT NULL")}
        for codigo, nome in lidos.items():
            if codigo not in existentes:
                conn.execute("INSERT INTO cliente (nome, codigo_sage) VALUES (%s, %s)", (nome, codigo))
                criados += 1
                continue
            nome_atual, ativo = existentes[codigo]
            if nome_atual != nome or not ativo:
                conn.execute("UPDATE cliente SET nome = %s, ativo = true WHERE codigo_sage = %s",
                             (nome, codigo))
                atualizados += nome_atual != nome
                reativados += not ativo
        ausentes = [c for c, (_, ativo) in existentes.items() if ativo and c not in lidos]
        if ausentes:
            conn.execute("UPDATE cliente SET ativo = false WHERE codigo_sage = ANY(%s)", (ausentes,))
    return ResultadoImportacao(criados, atualizados, len(ausentes), reativados)


def adicionar_contacto(
    conn: psycopg.Connection, *, cliente_id: int, nome: str, email: str,
    papel: str = "outro", pode_aprovar: bool = False,
) -> int:
    if papel not in PAPEIS_CONTACTO:
        raise ValueError(f"papel inválido: {papel}")
    email = email.strip().lower()
    if not nome.strip():
        raise ValueError("nome obrigatório")
    row = conn.execute(
        "INSERT INTO contacto_cliente (cliente_id, nome, email, papel, pode_aprovar)"
        " VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (cliente_id, nome.strip(), email, papel, pode_aprovar)).fetchone()
    if row is None:
        raise RuntimeError("falha ao criar contacto")
    return int(row[0])


def adicionar_dominio(conn: psycopg.Connection, *, cliente_id: int, dominio: str) -> None:
    dominio = dominio.strip().lower().lstrip("@")
    if dominio in DOMINIOS_GENERICOS:
        raise ValueError(f"domínio genérico não identifica um cliente: {dominio}")
    conn.execute("INSERT INTO cliente_dominio (cliente_id, dominio) VALUES (%s, %s)"
                 " ON CONFLICT DO NOTHING", (cliente_id, dominio))


def cliente_sem_codigo_sage(conn: psycopg.Connection, cliente_id: int) -> bool:
    """Pode ter proposta, mas aparece assinalado e bloqueia o registo no Sage (A7)."""
    row = conn.execute("SELECT codigo_sage IS NULL FROM cliente WHERE id = %s", (cliente_id,)).fetchone()
    if row is None:
        raise LookupError(f"cliente {cliente_id} não existe")
    return bool(row[0])


def clientes_sem_codigo_sage(conn: psycopg.Connection) -> list[int]:
    return [int(r[0]) for r in conn.execute(
        "SELECT id FROM cliente WHERE codigo_sage IS NULL AND ativo ORDER BY id")]


def sugerir_clientes_por_email(conn: psycopg.Connection, email: str) -> list[int]:
    """Sugestões para triagem (C05): primeiro o contacto exato, depois o domínio do cliente.
    Só sugere: nunca associa sozinho. Domínios genéricos nunca sugerem."""
    email = email.strip().lower()
    if "@" not in email:
        return []
    dominio = email.rsplit("@", 1)[1]
    exatos = [int(r[0]) for r in conn.execute(
        "SELECT c.cliente_id FROM contacto_cliente c JOIN cliente k ON k.id = c.cliente_id"
        " WHERE c.email = %s AND c.ativo AND k.ativo ORDER BY c.cliente_id", (email,))]
    por_dominio: list[int] = []
    if dominio not in DOMINIOS_GENERICOS:
        por_dominio = [int(r[0]) for r in conn.execute(
            "SELECT d.cliente_id FROM cliente_dominio d JOIN cliente k ON k.id = d.cliente_id"
            " WHERE d.dominio = %s AND k.ativo ORDER BY d.cliente_id", (dominio,))]
    return exatos + [c for c in por_dominio if c not in exatos]


def contacto_pode_aprovar(conn: psycopg.Connection, cliente_id: int, email: str) -> bool:
    row = conn.execute(
        "SELECT pode_aprovar FROM contacto_cliente WHERE cliente_id = %s AND email = %s AND ativo",
        (cliente_id, email.strip().lower())).fetchone()
    return bool(row and row[0])


def contactos_do_cliente(conn: psycopg.Connection, cliente_id: int) -> list[tuple[int, str, str, bool]]:
    """(id, nome, email, pode_aprovar) dos contactos ativos."""
    return [(int(r[0]), str(r[1]), str(r[2]), bool(r[3])) for r in conn.execute(
        "SELECT id, nome, email, pode_aprovar FROM contacto_cliente WHERE cliente_id = %s AND ativo"
        " ORDER BY pode_aprovar DESC, nome", (cliente_id,))]
