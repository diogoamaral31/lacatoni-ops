"""Mapeamento de colunas por cliente (PE-305): confirmado por uma pessoa uma vez, reutilizado depois."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence

import psycopg

from lacatoni_ops.platform import auditoria
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir

from .csv_extrator import extrair_csv
from .tabelas import Extracao, Mapeamento, normalizar, validar_mapeamento


def _assinatura(cabecalho: Sequence[str]) -> str:
    return hashlib.sha256("\x1f".join(normalizar(c) for c in cabecalho).encode()).hexdigest()


def guardar_mapeamento(conn: psycopg.Connection, *, cliente_id: int, cabecalho: Sequence[str],
                       mapeamento: Mapeamento, autor: Utilizador) -> None:
    exigir(autor, Acao.EDITAR_PROPOSTA)
    cab = [c.strip() for c in cabecalho]
    validar_mapeamento(mapeamento, cab)
    # guarda a posição: o nome da coluna pode mudar de maiúsculas ou espaços entre ficheiros
    colunas = {campo: cab.index(coluna) for campo, coluna in mapeamento.colunas.items()}
    with conn.transaction():
        conn.execute(
            "INSERT INTO mapeamento_csv (cliente_id, assinatura, colunas, confirmado_por) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (cliente_id, assinatura) DO UPDATE SET colunas = EXCLUDED.colunas,"
            " confirmado_por = EXCLUDED.confirmado_por, confirmado_em = now()",
            (cliente_id, _assinatura(cab), json.dumps(colunas), autor.id))
        auditoria.registar(conn, utilizador_id=autor.id, acao="confirmar_mapeamento", objeto_tipo="mapeamento_csv",
                           objeto_id=cliente_id, dados={"colunas": dict(mapeamento.colunas)})


def mapeamento_de(conn: psycopg.Connection, cliente_id: int, cabecalho: Sequence[str]) -> Mapeamento | None:
    row = conn.execute("SELECT colunas FROM mapeamento_csv WHERE cliente_id = %s AND assinatura = %s",
                       (cliente_id, _assinatura(cabecalho))).fetchone()
    if row is None:
        return None
    return Mapeamento({campo: cabecalho[i].strip() for campo, i in row[0].items()})


def extrair_csv_do_cliente(conn: psycopg.Connection, cliente_id: int, dados: bytes) -> Extracao:
    """Como `extrair_csv`, mas o mapeamento confirmado para este cliente tem prioridade."""
    r = extrair_csv(dados)
    guardado = mapeamento_de(conn, cliente_id, r.cabecalho)
    return extrair_csv(dados, mapeamento=guardado) if guardado else r
