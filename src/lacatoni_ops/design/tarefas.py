"""Tarefas de Design e maquetes (PE-110). O Design trabalha com o número da proposta e não fala
com o cliente. Cada entrega é uma maquete nova e imutável; a versão da proposta fixa uma delas."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime

import psycopg

from lacatoni_ops.comercial import (
    Conflito,
    EstadoProposta,
    FactosExternos,
    carregar_factos_em_lote,
    emitir_evento,
    enviar_versao,
    estado_proposta_db,
)
from lacatoni_ops.comercial import estado_proposta as estado_de_factos
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir, exigir_dono
from lacatoni_ops.platform.calendario import horas_uteis_entre

_HASH = re.compile(r"[0-9a-f]{64}")


class MaquetePendente(Conflito):
    """Há artigos novos sem maquete entregue: a versão não se envia."""


@dataclass(frozen=True)
class Anexo:
    hash: str
    nome: str


def _comercial_da_proposta(conn: psycopg.Connection, proposta_id: int) -> int:
    row = conn.execute("SELECT comercial_id FROM proposta WHERE id = %s", (proposta_id,)).fetchone()
    if row is None:
        raise LookupError(f"proposta {proposta_id} não existe")
    return int(row[0])


def _tarefa(conn: psycopg.Connection, tarefa_id: int) -> tuple[int, int, str]:
    row = conn.execute("SELECT proposta_id, pedido_artigo_id, estado FROM design_tarefa"
                       " WHERE id = %s FOR UPDATE", (tarefa_id,)).fetchone()
    if row is None:
        raise LookupError(f"tarefa {tarefa_id} não existe")
    return int(row[0]), int(row[1]), str(row[2])


def criar_tarefa(conn: psycopg.Connection, *, proposta_id: int, pedido_artigo_id: int, briefing: str,
                 autor: Utilizador, prazo: datetime | None = None, responsavel_id: int | None = None,
                 anexos: Sequence[Anexo] = ()) -> int:
    """O comercial dono da proposta pede a maquete de um artigo novo."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    exigir_dono(autor, _comercial_da_proposta(conn, proposta_id))
    if not briefing.strip():
        raise ValueError("briefing obrigatório")
    for a in anexos:
        if not _HASH.fullmatch(a.hash):
            raise ValueError(f"hash de anexo inválido: {a.hash!r}")
    with conn.transaction():
        if conn.execute(
                "SELECT 1 FROM proposta_linha l JOIN proposta_versao v ON v.id = l.versao_id"
                " WHERE v.proposta_id = %s AND l.pedido_artigo_id = %s LIMIT 1",
                (proposta_id, pedido_artigo_id)).fetchone() is None:
            raise ValueError("o artigo novo não consta de nenhuma versão desta proposta")
        row = conn.execute(
            "INSERT INTO design_tarefa (proposta_id, pedido_artigo_id, briefing, prazo, responsavel_id,"
            " criada_por) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
            (proposta_id, pedido_artigo_id, briefing.strip(), prazo, responsavel_id, autor.id)).fetchone()
        if row is None:
            raise RuntimeError("falha ao criar tarefa")
        tid = int(row[0])
        for a in anexos:
            conn.execute("INSERT INTO design_anexo (tarefa_id, hash, nome) VALUES (%s, %s, %s)",
                         (tid, a.hash, a.nome))
        emitir_evento(conn, tipo="maquete_pedida", chave=f"{tid}:1", proposta_id=proposta_id,
                      autor=autor.id, dados={"tarefa_id": tid, "pedido_artigo_id": pedido_artigo_id})
        return tid


def atribuir_responsavel(conn: psycopg.Connection, *, tarefa_id: int, responsavel_id: int,
                         autor: Utilizador) -> None:
    exigir(autor, Acao.GERIR_TAREFA_DESIGN)
    with conn.transaction():
        _tarefa(conn, tarefa_id)
        conn.execute("UPDATE design_tarefa SET responsavel_id = %s WHERE id = %s",
                     (responsavel_id, tarefa_id))


def entregar_maquete(conn: psycopg.Connection, *, tarefa_id: int, ficheiro_hash: str, nome: str,
                     autor: Utilizador) -> int:
    """O Design entrega uma maquete (a primeira ou a seguinte a um pedido de alteração)."""
    exigir(autor, Acao.GERIR_TAREFA_DESIGN)
    if not _HASH.fullmatch(ficheiro_hash):
        raise ValueError("hash inválido (sha256 em hexadecimal minúsculo)")
    with conn.transaction():
        pid, _, estado = _tarefa(conn, tarefa_id)
        if estado != "pedida":
            raise Conflito(f"tarefa {estado}: não aguarda maquete")
        row = conn.execute("SELECT coalesce(max(n), 0) + 1 FROM maquete WHERE tarefa_id = %s",
                           (tarefa_id,)).fetchone()
        n = int(row[0]) if row else 1
        mid = conn.execute(
            "INSERT INTO maquete (tarefa_id, n, hash, nome, entregue_por) VALUES (%s, %s, %s, %s, %s)"
            " RETURNING id", (tarefa_id, n, ficheiro_hash, nome, autor.id)).fetchone()
        conn.execute("UPDATE design_tarefa SET estado = 'entregue' WHERE id = %s", (tarefa_id,))
        emitir_evento(conn, tipo="maquete_entregue", chave=f"{tarefa_id}:{n}", proposta_id=pid,
                      autor=autor.id, dados={"tarefa_id": tarefa_id, "n": n})
        return int(mid[0]) if mid else 0


def pedir_alteracao_maquete(conn: psycopg.Connection, *, tarefa_id: int, motivo: str,
                            autor: Utilizador) -> None:
    """C10: a maquete já entregue não se altera; o Design entrega a n+1. As versões já enviadas
    continuam a apontar para a maquete que o cliente viu."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    if not motivo.strip():
        raise ValueError("motivo obrigatório")
    with conn.transaction():
        pid, _, estado = _tarefa(conn, tarefa_id)
        exigir_dono(autor, _comercial_da_proposta(conn, pid))
        if estado != "entregue":
            raise Conflito(f"tarefa {estado}: não há maquete entregue para alterar")
        row = conn.execute("SELECT max(n) FROM maquete WHERE tarefa_id = %s", (tarefa_id,)).fetchone()
        n = int(row[0]) if row and row[0] else 0
        conn.execute("INSERT INTO maquete_alteracao (tarefa_id, apos_n, motivo, pedida_por)"
                     " VALUES (%s, %s, %s, %s)", (tarefa_id, n, motivo.strip(), autor.id))
        conn.execute("UPDATE design_tarefa SET estado = 'pedida' WHERE id = %s", (tarefa_id,))
        emitir_evento(conn, tipo="maquete_pedida", chave=f"{tarefa_id}:{n + 1}", proposta_id=pid,
                      autor=autor.id, dados={"tarefa_id": tarefa_id, "alteracao_a": n})


def maquete_vigente(conn: psycopg.Connection, proposta_id: int, pedido_artigo_id: int) -> int | None:
    """A maquete mais recente da tarefa viva, só se a tarefa estiver `entregue`."""
    row = conn.execute(
        "SELECT m.id FROM design_tarefa t JOIN maquete m ON m.tarefa_id = t.id"
        " WHERE t.proposta_id = %s AND t.pedido_artigo_id = %s AND t.estado = 'entregue'"
        " ORDER BY m.n DESC LIMIT 1", (proposta_id, pedido_artigo_id)).fetchone()
    return int(row[0]) if row else None


def _artigos_novos_da_versao(conn: psycopg.Connection, versao_id: int) -> list[int]:
    return [int(r[0]) for r in conn.execute(
        "SELECT DISTINCT pedido_artigo_id FROM proposta_linha WHERE versao_id = %s"
        " AND pedido_artigo_id IS NOT NULL ORDER BY 1", (versao_id,))]


def maquetes_da_versao(conn: psycopg.Connection, versao_id: int) -> dict[int, int]:
    """pedido_artigo_id -> maquete_id fixada no envio."""
    return {int(a): int(m) for a, m in conn.execute(
        "SELECT pedido_artigo_id, maquete_id FROM versao_maquete WHERE versao_id = %s", (versao_id,))}


def enviar_versao_com_maquetes(conn: psycopg.Connection, *, versao_id: int, autor: Utilizador,
                               email_envio_id: str) -> None:
    """Envia a versão fixando a maquete vigente de cada artigo novo. Sem maquete entregue,
    recusa e não muda nada. Este é o caminho de envio para versões com artigos novos."""
    with conn.transaction():
        row = conn.execute("SELECT proposta_id FROM proposta_versao WHERE id = %s", (versao_id,)).fetchone()
        if row is None:
            raise LookupError(f"versão {versao_id} não existe")
        pid = int(row[0])
        em_falta: list[int] = []
        fixar: dict[int, int] = {}
        for pedido in _artigos_novos_da_versao(conn, versao_id):
            mid = maquete_vigente(conn, pid, pedido)
            if mid is None:
                em_falta.append(pedido)
            else:
                fixar[pedido] = mid
        if em_falta:
            raise MaquetePendente(f"artigos novos sem maquete entregue: {em_falta}")
        enviar_versao(conn, versao_id=versao_id, autor=autor, email_envio_id=email_envio_id)
        for pedido, mid in fixar.items():
            conn.execute("INSERT INTO versao_maquete (versao_id, pedido_artigo_id, maquete_id)"
                         " VALUES (%s, %s, %s)", (versao_id, pedido, mid))


@dataclass(frozen=True)
class MaqueteInfo:
    pedido_artigo_id: int
    artigo: str
    n: int
    hash: str
    nome: str


def maquetes_vigentes(conn: psycopg.Connection, versao_id: int) -> list[MaqueteInfo]:
    """A maquete vigente (entregue, a mais recente) de cada artigo novo da versão."""
    row = conn.execute("SELECT proposta_id FROM proposta_versao WHERE id = %s", (versao_id,)).fetchone()
    if row is None:
        raise LookupError(f"versão {versao_id} não existe")
    out: list[MaqueteInfo] = []
    for pedido in _artigos_novos_da_versao(conn, versao_id):
        m = conn.execute(
            "SELECT pa.descricao, m.n, m.hash, m.nome FROM design_tarefa t JOIN maquete m ON m.tarefa_id = t.id"
            " JOIN pedido_artigo pa ON pa.id = t.pedido_artigo_id WHERE t.proposta_id = %s"
            " AND t.pedido_artigo_id = %s AND t.estado = 'entregue' ORDER BY m.n DESC LIMIT 1",
            (int(row[0]), pedido)).fetchone()
        if m:
            out.append(MaqueteInfo(pedido, str(m[0]), int(m[1]), str(m[2]), str(m[3])))
    return out


def sem_maquete(conn: psycopg.Connection, proposta_id: int) -> bool:
    """Fact do estado `aguarda_design`: a versão em rascunho tem artigos novos sem maquete entregue."""
    row = conn.execute(
        "SELECT id FROM proposta_versao WHERE proposta_id = %s AND estado = 'rascunho'", (proposta_id,)).fetchone()
    if row is None:
        return False
    return any(maquete_vigente(conn, proposta_id, p) is None
               for p in _artigos_novos_da_versao(conn, int(row[0])))


def estado_proposta(conn: psycopg.Connection, proposta_id: int,
                    externos: FactosExternos | None = None) -> EstadoProposta:
    """Estado derivado completo: junta o fact de Design aos factos externos recebidos."""
    ext = replace(externos or FactosExternos(), sem_maquete=sem_maquete(conn, proposta_id))
    return estado_proposta_db(conn, proposta_id, ext)


def tempo_em_design(conn: psycopg.Connection, tarefa_id: int, ate: datetime | None = None) -> float:
    """Horas úteis que a tarefa esteve à espera do Design: do pedido à 1.ª entrega e de cada
    pedido de alteração à entrega seguinte. Sem entrega, conta até `ate`."""
    t = conn.execute("SELECT criada_em FROM design_tarefa WHERE id = %s", (tarefa_id,)).fetchone()
    if t is None:
        raise LookupError(f"tarefa {tarefa_id} não existe")
    inicios: list[datetime] = [t[0]] + [r[0] for r in conn.execute(
        "SELECT pedida_em FROM maquete_alteracao WHERE tarefa_id = %s ORDER BY apos_n", (tarefa_id,))]
    entregas: list[datetime] = [r[0] for r in conn.execute(
        "SELECT entregue_em FROM maquete WHERE tarefa_id = %s ORDER BY n", (tarefa_id,))]
    total = 0.0
    for i, ini in enumerate(inicios):
        fim = entregas[i] if i < len(entregas) else ate
        if fim is None:
            raise ValueError("tarefa em aberto: indicar `ate`")
        total += horas_uteis_entre(ini, fim)
    return total


__all__ = ["Anexo", "MaqueteInfo", "MaquetePendente", "maquetes_vigentes", "atribuir_responsavel", "criar_tarefa",
           "entregar_maquete", "enviar_versao_com_maquetes", "estado_proposta", "maquete_vigente",
           "maquetes_da_versao", "pedir_alteracao_maquete", "sem_maquete", "tempo_em_design"]


def estados_em_lote(conn: psycopg.Connection, proposta_ids: Sequence[int]) -> dict[int, EstadoProposta]:
    """Estado derivado de muitas propostas (pipeline). Equivale a `estado_proposta` uma a uma."""
    factos = carregar_factos_em_lote(conn, proposta_ids)
    sem = {int(r[0]) for r in conn.execute(
        """
        SELECT DISTINCT v.proposta_id FROM proposta_versao v JOIN proposta_linha l ON l.versao_id = v.id
        WHERE v.proposta_id = ANY(%s) AND v.estado = 'rascunho' AND l.pedido_artigo_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM design_tarefa t JOIN maquete m ON m.tarefa_id = t.id
                          WHERE t.proposta_id = v.proposta_id AND t.pedido_artigo_id = l.pedido_artigo_id
                            AND t.estado = 'entregue')
        """, (list(proposta_ids),))}
    return {pid: estado_de_factos(replace(f, sem_maquete=pid in sem)) for pid, f in factos.items()}
