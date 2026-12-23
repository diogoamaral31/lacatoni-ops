"""PE-202: o que a Bridge faz à fila (arquitetura 4.3). Um comando entregue de cada vez, resultados
protegidos pelo `lease_token`, e um resultado desconhecido que só avança depois de uma leitura.

Ordem dos locks: primeiro as propostas, depois os comandos (a mesma de `sincronizar_comandos`)."""
from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

import psycopg

from lacatoni_ops.comercial import (
    Conflito,
    EstadoProposta,
    estado_proposta_db,
    marcar_erro_sage,
    registar_documento_sage,
)
from lacatoni_ops.platform.alertas import Alerta, Gravidade
from lacatoni_ops.platform.flags import is_enabled

from .comandos import FLAG_ESCRITA
from .dispositivos import registar_heartbeat

LOG = logging.getLogger("lacatoni.sage")
CONTRATO = "0.0.2-draft"                # igual a info.version em contracts/bridge.openapi.yaml
LEASE = timedelta(minutes=5)            # maior que o timeout de uma chamada COM; a Bridge renova-o
MAX_TENTATIVAS = 5
SILENCIO_MIN = 5
_LOCK_LEASE = 202


class LeaseRecusado(Conflito):
    """O `lease_token` já não é o atual, ou o comando não está no estado que o pedido supõe."""


@dataclass(frozen=True)
class ItemLido:
    referencia: str                     # código do artigo, ou proposta/versão de uma encomenda
    ref_sage: str | None = None
    total: Decimal | None = None


def expirar_leases(conn: psycopg.Connection) -> int:
    """Um lease que acaba antes de executar volta à fila; a meio da execução fica `INCERTO`."""
    return conn.execute("UPDATE sage_comando SET estado = CASE estado WHEN 'LEASED' THEN 'PENDENTE' ELSE 'INCERTO' END,"
                        " lease_ate = NULL WHERE estado IN ('LEASED', 'EXECUTANDO') AND lease_ate < now()").rowcount


def obter_comando(conn: psycopg.Connection) -> dict[str, Any] | None:
    """Entrega o próximo comando elegível, no envelope do contrato. None se não há nada a fazer."""
    if not is_enabled(conn, FLAG_ESCRITA):
        return None
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_LEASE,))
        expirar_leases(conn)
        if conn.execute("SELECT 1 FROM sage_comando WHERE estado IN ('LEASED', 'EXECUTANDO')").fetchone():
            return None
        row = conn.execute(
            """
            UPDATE sage_comando SET estado = 'LEASED', lease_token = lease_token + 1, lease_ate = now() + %s
            WHERE id = (
                SELECT c.id FROM sage_comando c JOIN proposta p ON p.id = c.proposta_id
                WHERE c.estado = 'PENDENTE' AND c.disponivel_em <= now()
                  -- uma encomenda que deixou de ser precisa nunca sai, mesmo que ninguém a tenha cancelado
                  AND (c.tipo <> 'CRIAR_ENCOMENDA'
                       OR (p.cancelada_em IS NULL AND p.versao_aprovada_id = c.versao_id))
                  AND NOT EXISTS (SELECT 1 FROM sage_comando_dependencia d JOIN sage_comando x ON x.id = d.depende_de
                                  WHERE d.comando_id = c.id AND x.estado <> 'CONFIRMADO')
                ORDER BY c.seq LIMIT 1 FOR UPDATE OF c SKIP LOCKED)
            RETURNING id, tipo, proposta_id, versao_id, seq, lease_token, idempotency_key, payload, payload_hash,
                      assinatura, nonce, criado_em
            """, (LEASE,)).fetchone()
        if row is None:
            return None
        ident = conn.execute("SELECT p.numero, v.n FROM proposta p JOIN proposta_versao v ON v.proposta_id = p.id"
                             " WHERE p.id = %s AND v.id = %s", (row[2], row[3])).fetchone()
        deps = [r[0] for r in conn.execute("SELECT depende_de FROM sage_comando_dependencia WHERE comando_id = %s"
                                           " ORDER BY depende_de", (row[0],))]
        if ident is None:
            raise RuntimeError("comando sem versão: violação do esquema")
        return {"id": row[0], "tipo": row[1], "proposta_numero": ident[0], "versao_n": ident[1], "seq": row[4],
                "depende_de": deps, "lease_token": row[5], "idempotency_key": row[6], "payload": row[7],
                "payload_hash": row[8], "assinatura": row[9], "nonce": row[10], "emitido_em": row[11].isoformat(),
                "contract_version": CONTRATO}


def renovar_lease(conn: psycopg.Connection, comando_id: int, lease_token: int) -> None:
    _com_lease(conn, comando_id, lease_token, None, ("LEASED", "EXECUTANDO"))


def marcar_executando(conn: psycopg.Connection, comando_id: int, lease_token: int) -> None:
    """Obrigatório antes de qualquer chamada ao Sage: é o que permite saber que o resultado é incerto."""
    _com_lease(conn, comando_id, lease_token, "EXECUTANDO", ("LEASED",))


def _com_lease(conn: psycopg.Connection, comando_id: int, lease_token: int, novo: str | None,
               estados: tuple[str, ...]) -> None:
    feito = conn.execute(
        "UPDATE sage_comando SET estado = coalesce(%s, estado), lease_ate = now() + %s WHERE id = %s"
        " AND lease_token = %s AND estado = ANY(%s) AND lease_ate >= now()",
        (novo, LEASE, comando_id, lease_token, list(estados))).rowcount
    if not feito:
        if conn.execute("SELECT 1 FROM sage_comando WHERE id = %s", (comando_id,)).fetchone() is None:
            raise LookupError(f"comando {comando_id} não existe")
        raise LeaseRecusado("o lease deste comando já não é teu")


@dataclass(frozen=True)
class _Comando:
    id: int
    tipo: str
    proposta_id: int
    versao_id: int
    referencia: str
    estado: str
    lease_token: int
    tentativas: int
    ref_sage: str | None
    payload: dict[str, Any]


def _ler(conn: psycopg.Connection, comando_id: int) -> _Comando:
    row = conn.execute("SELECT id, tipo, proposta_id, versao_id, referencia, estado, lease_token, tentativas, ref_sage,"
                       " payload FROM sage_comando WHERE id = %s FOR NO KEY UPDATE", (comando_id,)).fetchone()
    if row is None:
        raise LookupError(f"comando {comando_id} não existe")
    return _Comando(*row)


def _afetadas(conn: psycopg.Connection, comando_id: int) -> list[tuple[int, int]]:
    """(proposta, versão) do comando e de todos os que dependem dele, direta ou indiretamente. Só as
    propostas vivas: um artigo pode ter sido pedido por uma que entretanto se cancelou."""
    return [(int(a), int(b)) for a, b in conn.execute(
        "WITH RECURSIVE t AS (SELECT %s::bigint AS id UNION SELECT d.comando_id FROM sage_comando_dependencia d"
        " JOIN t ON d.depende_de = t.id) SELECT DISTINCT c.proposta_id, c.versao_id FROM sage_comando c"
        " JOIN t ON t.id = c.id JOIN proposta p ON p.id = c.proposta_id WHERE c.estado <> 'CANCELADO'"
        " AND p.cancelada_em IS NULL AND p.versao_aprovada_id = c.versao_id ORDER BY 1, 2", (comando_id,))]


def _bloquear_propostas(conn: psycopg.Connection, comando_id: int) -> None:
    conn.execute("SELECT 1 FROM proposta WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
                 ([p for p, _ in _afetadas(conn, comando_id)],))


def _falhar_de_vez(conn: psycopg.Connection, c: _Comando, mensagem: str) -> None:
    conn.execute("UPDATE sage_comando SET estado = 'FALHADO', lease_ate = NULL, erro = %s WHERE id = %s",
                 (mensagem, c.id))
    LOG.error("comando do Sage falhou", extra={"comando_id": c.id, "tipo": c.tipo})
    for pid, vid in _afetadas(conn, c.id):
        marcar_erro_sage(conn, proposta_id=pid, versao_id=vid, mensagem=f"{c.referencia}: {mensagem}")


def _confirmar(conn: psycopg.Connection, c: _Comando, ref_sage: str) -> None:
    conn.execute("UPDATE sage_comando SET estado = 'CONFIRMADO', lease_ate = NULL, ref_sage = %s, erro = NULL"
                 " WHERE id = %s", (ref_sage, c.id))


def confirmar_comando(conn: psycopg.Connection, comando_id: int, *, lease_token: int, referencia: str,
                      ref_sage: str) -> None:
    """A Bridge escreveu (ou encontrou igual). Uma confirmação tardia é aceite se a referência for a certa:
    o documento existe no Sage, e ignorá-lo levava a criar outro."""
    with conn.transaction():
        expirar_leases(conn)
        c = _ler(conn, comando_id)
        if c.estado == "CONFIRMADO" and c.referencia == referencia and c.ref_sage == ref_sage:
            return
        if lease_token > c.lease_token or referencia != c.referencia:
            raise LeaseRecusado("a referência ou o lease não são os deste comando")
        a_tempo = lease_token == c.lease_token and c.estado == "EXECUTANDO"
        tardia = c.estado in ("INCERTO", "PENDENTE") or (
            lease_token < c.lease_token and c.estado in ("LEASED", "EXECUTANDO"))
        if not a_tempo and not tardia:
            LOG.error("confirmação do Sage recusada", extra={"comando_id": c.id, "estado": c.estado})
            raise LeaseRecusado(f"o comando está {c.estado}: a confirmação não se aceita")
        _confirmar(conn, c, ref_sage)


def falhar_comando(conn: psycopg.Connection, comando_id: int, *, lease_token: int, classe: str, mensagem: str) -> None:
    """Transitório: volta à fila mais tarde, até ao limite. Definitivo: para e avisa. Desconhecido: `INCERTO`."""
    mensagem = mensagem.strip()[:500] or "sem mensagem"
    with conn.transaction():
        _bloquear_propostas(conn, comando_id)
        expirar_leases(conn)
        c = _ler(conn, comando_id)
        if lease_token != c.lease_token or c.estado not in ("LEASED", "EXECUTANDO"):
            raise LeaseRecusado("falha de um lease antigo: rejeitada")
        if classe == "resultado_desconhecido":
            conn.execute("UPDATE sage_comando SET estado = 'INCERTO', lease_ate = NULL, erro = %s WHERE id = %s",
                         (mensagem, c.id))
        elif classe == "transitorio" and c.tentativas + 1 < MAX_TENTATIVAS:
            conn.execute("UPDATE sage_comando SET estado = 'PENDENTE', lease_ate = NULL, erro = %s,"
                         " tentativas = tentativas + 1,"
                         " disponivel_em = now() + interval '1 minute' * power(2, tentativas) * (0.5 + random())"
                         " WHERE id = %s", (mensagem, c.id))
        elif classe in ("transitorio", "definitivo"):
            _falhar_de_vez(conn, c, mensagem)
        else:
            raise ValueError(f"classe de erro desconhecida: {classe}")


def registar_leitura(conn: psycopg.Connection, *, dispositivo_id: int, tipo: str, itens: Sequence[ItemLido],
                     nao_encontrados: Sequence[str] = ()) -> int:
    """O que a Bridge leu no Sage. Não se confia nela: só conta o que bate com um comando que a app emitiu,
    o resto fica como divergência. Devolve quantas divergências houve."""
    comando = {"artigos": "CRIAR_ARTIGO", "encomendas": "CRIAR_ENCOMENDA"}.get(tipo)
    divergencias = 0
    with conn.transaction():
        if comando:
            for item in itens:
                divergencias += not _conciliar(conn, comando, item)
            # não existe no Sage: a escrita incerta não chegou a acontecer e pode repetir-se
            conn.execute("UPDATE sage_comando SET estado = 'PENDENTE', disponivel_em = now() WHERE tipo = %s"
                         " AND estado = 'INCERTO' AND referencia = ANY(%s) AND NOT referencia = ANY(%s)",
                         (comando, list(nao_encontrados), [i.referencia for i in itens]))
        conn.execute("INSERT INTO sage_leitura (dispositivo_id, tipo, itens, divergencias) VALUES (%s, %s, %s, %s)",
                     (dispositivo_id, tipo, len(itens), divergencias))
    return divergencias


def _conciliar(conn: psycopg.Connection, tipo: str, item: ItemLido) -> bool:
    row = conn.execute("SELECT id FROM sage_comando WHERE tipo = %s AND referencia = %s AND estado <> 'CANCELADO'",
                       (tipo, item.referencia)).fetchone()
    encomenda = tipo == "CRIAR_ENCOMENDA"
    if row is None:                     # o Sage tem muitos artigos que a app nunca pediu
        return _registar_pela_referencia(conn, item) if encomenda else True
    _bloquear_propostas(conn, int(row[0]))
    c = _ler(conn, int(row[0]))
    ref_sage = item.ref_sage or ("" if encomenda else item.referencia)
    if c.estado == "INCERTO":
        if not ref_sage:
            return False
        if encomenda and item.total is not None and item.total != _total(c.payload):
            _falhar_de_vez(conn, c, f"a encomenda {ref_sage} existe no Sage com outro total ({item.total})")
            return False
        _confirmar(conn, c, ref_sage)
    elif not encomenda:
        return True
    elif c.estado != "CONFIRMADO" or c.ref_sage != ref_sage:
        return False
    if encomenda:                       # segunda confirmação: a leitura viu o documento
        registar_documento_sage(conn, proposta_id=c.proposta_id, versao_id=c.versao_id, ref_externa=c.referencia,
                                ref_sage=ref_sage)
    return True


def _total(payload: dict[str, Any]) -> Decimal:
    return sum((Decimal(x["preco_unit"]) * x["qtd"] for x in payload["linhas"] if "preco_unit" in x), Decimal(0))


def heartbeat(conn: psycopg.Connection, dispositivo_id: int) -> list[dict[str, str]]:
    """Regista que a Bridge está viva e devolve o que ela tem de ler para desfazer as incertezas."""
    registar_heartbeat(conn, dispositivo_id)
    expirar_leases(conn)
    return [{"tipo": "artigos" if t == "CRIAR_ARTIGO" else "encomendas", "referencia": r} for t, r in conn.execute(
        "SELECT tipo, referencia FROM sage_comando WHERE estado = 'INCERTO' ORDER BY seq")]


def alertas_da_bridge(conn: psycopg.Connection) -> list[Alerta]:
    """Silêncio, comandos falhados ou incertos, leituras que não batem e encomendas a anular à mão."""
    out: list[Alerta] = []
    if is_enabled(conn, FLAG_ESCRITA):
        row = conn.execute("SELECT nome, coalesce(heartbeat_em, criado_em) < now() - %s * interval '1 minute'"
                           " FROM sage_dispositivo WHERE revogado_em IS NULL", (SILENCIO_MIN,)).fetchone()
        if row and row[1]:
            out.append(Alerta("bridge_em_silencio", Gravidade.CRITICO,
                              f"a Bridge do Sage ({row[0]}) não dá sinal há mais de {SILENCIO_MIN} min"))
    falhados, incertos = conn.execute(
        "SELECT count(*) FILTER (WHERE estado = 'FALHADO'), count(*) FILTER (WHERE estado = 'INCERTO'"
        " AND atualizado_em < now() - interval '30 minutes') FROM sage_comando").fetchone() or (0, 0)
    if falhados:
        out.append(Alerta("sage_comandos_falhados", Gravidade.CRITICO, f"{falhados} comando(s) falhados no Sage"))
    if incertos:
        out.append(Alerta("sage_comandos_incertos", Gravidade.CRITICO,
                          f"{incertos} comando(s) do Sage sem resultado conhecido há mais de 30 min"))
    for tipo, n in conn.execute("SELECT DISTINCT ON (tipo) tipo, divergencias FROM sage_leitura ORDER BY tipo, id DESC"):
        if n:
            out.append(Alerta("sage_divergencia", Gravidade.AVISO,
                              f"a última leitura de {tipo} do Sage tem {n} diferença(s) em relação à app", tipo))
    # até existir a anulação automática (PE-206), as encomendas que sobram anulam-se à mão no Sage
    sobram = [str(r[0]) for r in conn.execute(
        "SELECT c.ref_sage FROM sage_comando c JOIN proposta p ON p.id = c.proposta_id"
        " WHERE c.tipo = 'CRIAR_ENCOMENDA' AND c.estado = 'CONFIRMADO'"
        " AND (p.cancelada_em IS NOT NULL OR (c.versao_id <> p.versao_aprovada_id AND EXISTS (SELECT 1"
        "      FROM sage_comando n WHERE n.versao_id = p.versao_aprovada_id AND n.tipo = 'CRIAR_ENCOMENDA'"
        "      AND n.estado = 'CONFIRMADO')))"
        " AND NOT EXISTS (SELECT 1 FROM proposta_sage_doc d WHERE d.ref_externa = c.referencia AND d.estado = 'ANULADO')"
        " ORDER BY c.seq")]
    if sobram:
        mais = f" e mais {len(sobram) - 10}" if len(sobram) > 10 else ""
        out.append(Alerta("sage_anular_a_mao", Gravidade.CRITICO,
                          f"encomendas a anular à mão no Sage: {', '.join(sobram[:10])}{mais}"))
    return out


def _registar_pela_referencia(conn: psycopg.Connection, item: ItemLido) -> bool:
    """Opção A do ADR-0006: a fatura foi criada no Sage por uma pessoa, com a referência da proposta. Só conta se a
    proposta estiver pronta a faturar (ou já registada com o mesmo documento)."""
    numero, _, n = item.referencia.rpartition("/")
    if not item.ref_sage or not n.isdigit():
        return False
    row = conn.execute("SELECT p.id, v.id FROM proposta p JOIN proposta_versao v ON v.id = p.versao_aprovada_id"
                       " WHERE p.numero = %s AND v.n = %s", (numero, int(n))).fetchone()
    if row is None:
        return False
    pid, vid = int(row[0]), int(row[1])
    if conn.execute("SELECT 1 FROM proposta_sage_doc WHERE versao_id = %s AND estado = 'ATIVO' AND ref_sage = %s",
                    (vid, item.ref_sage)).fetchone():
        return True
    if estado_proposta_db(conn, pid) != EstadoProposta.A_REGISTAR_SAGE:
        return False
    registar_documento_sage(conn, proposta_id=pid, versao_id=vid, ref_externa=item.referencia, ref_sage=item.ref_sage)
    return True
