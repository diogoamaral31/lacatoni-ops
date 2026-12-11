"""PE-123: manutenção dos catálogos de codificação por quem tem permissão, com auditoria.

O código de um valor nunca muda nem se apaga (os SKUs já gerados dependem dele); só o nome, a
ordem e o processo padrão se editam, e os valores desativam-se. Um valor novo só entra em SKUs
futuros; os SKUs existentes não mudam, mas o `processo_padrao` de uma malha é lido ao vivo pela
produção, por isso alterá-lo muda o processo sugerido também para SKUs existentes dessa malha
(fica registado na auditoria com o valor anterior).
"""
from __future__ import annotations

import re
from typing import Any

import psycopg

from lacatoni_ops.platform import auditoria
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir

from .catalogos import CATALOGOS, PROCESSOS, adicionar_valor, definir_ativo


def _tabela(catalogo: str) -> str:
    if catalogo not in CATALOGOS:
        raise ValueError(f"catálogo desconhecido: {catalogo}")
    return catalogo


_FORMATO_CODIGO = {"molde": re.compile(r"^[0-9]{3}$")}
_FORMATO_PADRAO = re.compile(r"^[A-Z0-9]{2}$")


def _codigo_valido(catalogo: str, codigo: str) -> str:
    codigo = codigo.strip().upper()
    if not _FORMATO_CODIGO.get(catalogo, _FORMATO_PADRAO).match(codigo):
        esperado = "3 dígitos" if catalogo == "molde" else "2 caracteres (A-Z, 0-9)"
        raise ValueError(f"código inválido para {catalogo}: esperado {esperado}")
    return codigo


def criar_valor(conn: psycopg.Connection, *, autor: Utilizador, catalogo: str, codigo: str, nome: str,
                ordem: int | None = None, processo_padrao: str | None = None) -> int:
    exigir(autor, Acao.GERIR_CATALOGOS)
    _tabela(catalogo)
    codigo = _codigo_valido(catalogo, codigo)
    if not nome.strip():
        raise ValueError("o nome é obrigatório")
    with conn.transaction():
        vid = adicionar_valor(conn, catalogo, codigo, nome.strip(), ordem=ordem, processo_padrao=processo_padrao)
        auditoria.registar(conn, utilizador_id=autor.id, acao="criar", objeto_tipo=f"catalogo_{catalogo}",
                           objeto_id=codigo, dados={"nome": nome.strip(), "ordem": ordem,
                                                    "processo_padrao": processo_padrao})
        return vid


def atualizar_valor(conn: psycopg.Connection, *, autor: Utilizador, catalogo: str, codigo: str,
                    nome: str | None = None, ordem: int | None = None,
                    processo_padrao: str | None = None) -> None:
    """Muda só os campos dados. O código não se muda."""
    exigir(autor, Acao.GERIR_CATALOGOS)
    t = _tabela(catalogo)
    codigo = codigo.strip().upper()
    sets: list[str] = []
    vals: list[Any] = []
    if nome is not None:
        if not nome.strip():
            raise ValueError("o nome é obrigatório")
        sets.append(f"{CATALOGOS[t]} = %s")
        vals.append(nome.strip())
    if ordem is not None:
        if t != "tamanho":
            raise ValueError("só os tamanhos têm ordem")
        sets.append("ordem = %s")
        vals.append(ordem)
    if processo_padrao is not None:
        if t != "malha":
            raise ValueError("só as malhas têm processo padrão")
        if processo_padrao not in PROCESSOS:
            raise ValueError(f"processo_padrao inválido: {processo_padrao}")
        sets.append("processo_padrao = %s")
        vals.append(processo_padrao)
    if not sets:
        raise ValueError("nada para atualizar")
    extra = {"tamanho": "ordem", "malha": "processo_padrao"}.get(t, "NULL")
    with conn.transaction():
        antes = conn.execute(f"SELECT {CATALOGOS[t]}, {extra} FROM {t} WHERE codigo = %s FOR UPDATE",  # noqa: S608
                             (codigo,)).fetchone()
        if antes is None:
            raise LookupError(f"{catalogo} {codigo} não existe")
        conn.execute(f"UPDATE {t} SET {', '.join(sets)} WHERE codigo = %s", (*vals, codigo))  # noqa: S608
        auditoria.registar(conn, utilizador_id=autor.id, acao="atualizar", objeto_tipo=f"catalogo_{catalogo}",
                           objeto_id=codigo,
                           dados={"antes": {"nome": antes[0], "extra": antes[1]},
                                  "depois": {"nome": nome, "ordem": ordem, "processo_padrao": processo_padrao}})


def mudar_ativo(conn: psycopg.Connection, *, autor: Utilizador, catalogo: str, codigo: str, ativo: bool) -> None:
    exigir(autor, Acao.GERIR_CATALOGOS)
    _tabela(catalogo)
    codigo = codigo.strip().upper()
    with conn.transaction():
        definir_ativo(conn, catalogo, codigo, ativo)
        auditoria.registar(conn, utilizador_id=autor.id, acao="ativar" if ativo else "desativar",
                           objeto_tipo=f"catalogo_{catalogo}", objeto_id=codigo)


def listar_valores(conn: psycopg.Connection, catalogo: str) -> list[dict[str, Any]]:
    t = _tabela(catalogo)
    extra = {"tamanho": ", ordem", "malha": ", processo_padrao"}.get(t, "")
    cols = ["codigo", "nome", "ativo"] + ([extra.strip(", ")] if extra else [])
    ordem = "ordem" if t == "tamanho" else "codigo"
    return [dict(zip(cols, r, strict=True)) for r in conn.execute(
        f"SELECT codigo, {CATALOGOS[t]}, ativo{extra} FROM {t} ORDER BY {ordem}")]  # noqa: S608
