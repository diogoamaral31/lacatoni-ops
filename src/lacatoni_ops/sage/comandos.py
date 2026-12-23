"""PE-201: a fila de comandos para o Sage (outbox).

`sincronizar_comandos` põe a fila de acordo com a proposta e é idempotente: chama-se na mesma
transação que muda a proposta (A1) e, por segurança, também no worker. Nada aqui fala com o Sage.
Quem executa os comandos é a Bridge, pela API (ver `bridge`)."""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from lacatoni_ops.catalogo import codigo_existe_no_sage
from lacatoni_ops.comercial import (
    EstadoProposta,
    PoliticaComando,
    estado_proposta_db,
    politica_comando_em_voo,
)
from lacatoni_ops.platform.flags import is_enabled
from lacatoni_ops.platform.segredos import AssinadorIndisponivel, assinador_do_ambiente

LOG = logging.getLogger("lacatoni.sage")
FLAG_ESCRITA = "sage.escrita"
FLAG_DOCUMENTO = "sage.documento_pela_api"   # opção B do ADR-0006; desligada: só artigos (opção A)
_LOCK_FILA = 201                        # uma só proposta de cada vez a acrescentar à fila
_NIVEIS = (7, 9, 13, 15)                # pai, malha, cor e SKU: prefixos do código de 15 caracteres
_NOME_NIVEL = {7: "pai", 9: "malha", 13: "cor", 15: "sku"}


@dataclass(frozen=True)
class Sincronizacao:
    criados: int = 0
    cancelados: int = 0
    bloqueio: str | None = None         # porque é que a proposta não seguiu para o Sage


def hash_do_payload(payload: dict[str, Any]) -> str:
    """sha256 do JSON canónico: chaves ordenadas, sem espaços, UTF-8 (o mesmo cálculo na Bridge)."""
    texto = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(texto.encode()).hexdigest()


def sincronizar_comandos(conn: psycopg.Connection, proposta_id: int) -> Sincronizacao:
    """Cancela os comandos que já não fazem sentido e, se a proposta está pronta, cria os que faltam."""
    with conn.transaction():
        if conn.execute("SELECT 1 FROM proposta WHERE id = %s FOR UPDATE", (proposta_id,)).fetchone() is None:
            raise LookupError(f"proposta {proposta_id} não existe")
        cancelados = _cancelar_ultrapassados(conn, proposta_id)
        versao = _por_enfileirar(conn, proposta_id)
        if versao is None:
            return Sincronizacao(cancelados=cancelados)
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_FILA,))
        bloqueio = _bloqueio(conn, proposta_id, versao)
        if bloqueio:
            return Sincronizacao(cancelados=cancelados, bloqueio=bloqueio)
        try:
            with conn.transaction():
                return Sincronizacao(criados=_enfileirar(conn, proposta_id, versao), cancelados=cancelados)
        except AssinadorIndisponivel as exc:
            return Sincronizacao(cancelados=cancelados, bloqueio=str(exc))


def bloqueio_do_registo(conn: psycopg.Connection, proposta_id: int) -> str | None:
    """O que impede a proposta de seguir para o Sage, para mostrar a quem a acompanha. Só lê."""
    erro = conn.execute("SELECT e.mensagem FROM proposta_sage_erro e JOIN proposta p ON p.versao_aprovada_id = e.versao_id"
                        " WHERE p.id = %s", (proposta_id,)).fetchone()
    if erro:
        return f"erro no Sage: {erro[0]}"
    versao = _por_enfileirar(conn, proposta_id)
    return _bloqueio(conn, proposta_id, versao) if versao is not None else None


def sincronizar_pendentes(conn: psycopg.Connection) -> int:
    """Rede de segurança do worker: propostas prontas a faturar sem comandos e comandos de propostas que mudaram.
    Devolve quantos comandos criou."""
    ids = [int(r[0]) for r in conn.execute(
        "SELECT p.id FROM proposta p WHERE p.cancelada_em IS NULL AND p.versao_aprovada_id IS NOT NULL"
        " AND EXISTS (SELECT 1 FROM proposta_producao_concluida x WHERE x.versao_id = p.versao_aprovada_id)"
        " AND NOT EXISTS (SELECT 1 FROM sage_comando c WHERE c.versao_id = p.versao_aprovada_id"
        "                 AND c.tipo = 'CRIAR_ENCOMENDA')"
        " AND NOT EXISTS (SELECT 1 FROM proposta_sage_doc d WHERE d.versao_id = p.versao_aprovada_id"
        "                 AND d.estado = 'ATIVO')"
        " UNION SELECT c.proposta_id FROM sage_comando c JOIN proposta p ON p.id = c.proposta_id"
        " WHERE c.estado IN ('PENDENTE', 'LEASED')"
        " AND (p.cancelada_em IS NOT NULL OR c.versao_id IS DISTINCT FROM p.versao_aprovada_id)"
        " ORDER BY 1")]
    criados = 0
    for pid in ids:
        r = sincronizar_comandos(conn, pid)
        criados += r.criados
        if r.bloqueio:
            LOG.warning("proposta por registar no Sage", extra={"proposta_id": pid, "motivo": r.bloqueio})
    return criados


def _por_enfileirar(conn: psycopg.Connection, proposta_id: int) -> int | None:
    """A versão aprovada, se a proposta está em `a_registar_sage` (produção concluída, ADR-0006) e ainda não tem
    encomenda na fila. Na opção A nunca a tem: repete-se, e só cria os artigos que faltem."""
    if not is_enabled(conn, FLAG_ESCRITA) or estado_proposta_db(conn, proposta_id) != EstadoProposta.A_REGISTAR_SAGE:
        return None
    row = conn.execute("SELECT p.versao_aprovada_id FROM proposta p WHERE p.id = %s AND NOT EXISTS (SELECT 1"
                       " FROM sage_comando c WHERE c.versao_id = p.versao_aprovada_id AND c.tipo = 'CRIAR_ENCOMENDA')",
                       (proposta_id,)).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def _cancelar_ultrapassados(conn: psycopg.Connection, proposta_id: int) -> int:
    """Proposta cancelada ou versão substituída (C04, C23). Do último para o primeiro: um artigo de que
    outra proposta precisa fica na fila."""
    n = 0
    for cid, estado in conn.execute(
            "SELECT c.id, c.estado FROM sage_comando c JOIN proposta p ON p.id = c.proposta_id"
            " WHERE c.proposta_id = %s AND (p.cancelada_em IS NOT NULL OR c.versao_id IS DISTINCT FROM"
            " p.versao_aprovada_id) ORDER BY c.seq DESC", (proposta_id,)).fetchall():
        if politica_comando_em_voo(estado) != PoliticaComando.CANCELAR:
            continue
        n += conn.execute(
            "UPDATE sage_comando c SET estado = 'CANCELADO', lease_ate = NULL WHERE id = %s"
            " AND estado IN ('PENDENTE', 'LEASED') AND NOT EXISTS (SELECT 1 FROM sage_comando_dependencia d"
            " JOIN sage_comando x ON x.id = d.comando_id WHERE d.depende_de = c.id AND x.estado <> 'CANCELADO')",
            (cid,)).rowcount
    return n


def _skus(conn: psycopg.Connection, versao_id: int) -> list[str]:
    """Os SKUs da versão que o Sage ainda não tem."""
    codigos = [str(r[0]) for r in conn.execute(
        "SELECT DISTINCT s.codigo FROM proposta_linha l LEFT JOIN linha_sku ls ON ls.linha_id = l.id"
        " JOIN sku s ON s.id = coalesce(l.sku_id, ls.sku_id) WHERE l.versao_id = %s ORDER BY s.codigo", (versao_id,))]
    return [c for c in codigos if not codigo_existe_no_sage(conn, c)]


def _bloqueio(conn: psycopg.Connection, proposta_id: int, versao_id: int) -> str | None:
    cliente = conn.execute("SELECT c.nome, c.codigo_sage FROM proposta p JOIN cliente c ON c.id = p.cliente_id"
                           " WHERE p.id = %s", (proposta_id,)).fetchone()
    if cliente is None or not (cliente[1] or "").strip():
        return (f"o cliente {cliente[0] if cliente else ''} não tem código Sage:"
                " cria-o no Sage e espera pela sincronização")
    if conn.execute("SELECT 1 FROM sage_comando WHERE proposta_id = %s AND versao_id <> %s"
                    " AND estado IN ('EXECUTANDO', 'INCERTO') LIMIT 1", (proposta_id, versao_id)).fetchone():
        return "há comandos da versão anterior no Sage à espera de resultado"
    codigos = [s[:n] for s in _skus(conn, versao_id) for n in _NIVEIS]
    falhado = conn.execute("SELECT referencia, erro FROM sage_comando WHERE tipo = 'CRIAR_ARTIGO' AND estado = 'FALHADO'"
                           " AND referencia = ANY(%s) ORDER BY seq LIMIT 1", (codigos,)).fetchone()
    return f"o artigo {falhado[0]} falhou no Sage: {falhado[1]}" if falhado else None


def _enfileirar(conn: psycopg.Connection, proposta_id: int, versao_id: int) -> int:
    row = conn.execute("SELECT p.numero, v.n, c.codigo_sage FROM proposta p JOIN cliente c ON c.id = p.cliente_id"
                       " JOIN proposta_versao v ON v.proposta_id = p.id WHERE p.id = %s AND v.id = %s",
                       (proposta_id, versao_id)).fetchone()
    if row is None:
        raise LookupError(f"versão {versao_id} não existe")
    numero, n, cliente = str(row[0]), int(row[1]), str(row[2]).strip()
    assinador = assinador_do_ambiente()
    criados = 0

    def criar(tipo: str, referencia: str, payload: dict[str, Any], depende_de: list[int]) -> int:
        nonlocal criados
        resumo, nonce = hash_do_payload(payload), uuid4().hex
        novo = conn.execute(
            "INSERT INTO sage_comando (tipo, proposta_id, versao_id, referencia, payload, payload_hash, nonce,"
            " assinatura, idempotency_key) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (tipo, proposta_id, versao_id, referencia, Jsonb(payload), resumo, nonce,
             assinador.assinar(proposta_numero=numero, versao_n=n, payload_hash=resumo, nonce=nonce),
             f"{numero}/{n}/{tipo}/{referencia}")).fetchone()
        if novo is None:
            raise RuntimeError("falha ao criar comando")
        for d in depende_de:
            conn.execute("INSERT INTO sage_comando_dependencia (comando_id, depende_de) VALUES (%s, %s)", (novo[0], d))
        criados += 1
        return int(novo[0])

    em_falta = _skus(conn, versao_id)
    ids: dict[str, int] = {}
    for tamanho in _NIVEIS:                                # primeiro todos os pais, depois as malhas, ...
        for codigo in sorted({s[:tamanho] for s in em_falta}):
            # o mesmo artigo pode já ter sido pedido por outra proposta: espera-se por esse comando
            existente = conn.execute("SELECT id FROM sage_comando WHERE tipo = 'CRIAR_ARTIGO' AND referencia = %s"
                                     " AND estado <> 'CANCELADO'", (codigo,)).fetchone()
            acima = [ids[codigo[:t]] for t in _NIVEIS if t < tamanho][-1:]
            ids[codigo] = int(existente[0]) if existente else criar(
                "CRIAR_ARTIGO", codigo, {"codigo": codigo, "nivel": _NOME_NIVEL[tamanho]}, acima)
    if not is_enabled(conn, FLAG_DOCUMENTO):        # opção A: a fatura cria-a uma pessoa no Sage
        return criados
    ref = f"{numero}/{n}"
    criar("CRIAR_ENCOMENDA", ref, {"ref_externa": ref, "cliente_sage": cliente, "linhas": _linhas(conn, versao_id)},
          [ids[s] for s in em_falta])
    return criados


def _linhas(conn: psycopg.Connection, versao_id: int) -> list[dict[str, Any]]:
    """As linhas da versão aprovada, com as personalizações logo a seguir à peça (A5): cada uma é de uma
    unidade, porque a versão só se envia com tantos nomes como peças (C09)."""
    out: list[dict[str, Any]] = []
    for lid, codigo, qtd, preco in conn.execute(
            "SELECT l.id, s.codigo, l.qtd, l.preco_unit FROM proposta_linha l LEFT JOIN linha_sku ls"
            " ON ls.linha_id = l.id LEFT JOIN sku s ON s.id = coalesce(l.sku_id, ls.sku_id)"
            " WHERE l.versao_id = %s ORDER BY l.ordem, l.id", (versao_id,)).fetchall():
        if codigo is None:
            raise RuntimeError(f"a linha {lid} não tem SKU: a proposta não devia estar pronta para o Sage")
        out.append({"ordem": len(out) + 1, "tipo": "artigo", "codigo": codigo, "qtd": qtd, "preco_unit": str(preco)})
        for pcod, valor in conn.execute("SELECT codigo, valor FROM personalizacao WHERE linha_id = %s ORDER BY ordem",
                                        (lid,)).fetchall():
            out.append({"ordem": len(out) + 1, "tipo": "personalizacao", "codigo": pcod, "qtd": 1, "valor": valor})
    if not out:
        raise RuntimeError("versão aprovada sem linhas")
    return out
