"""Tarefas de Design e maquetes (PE-110). O Design trabalha com o número da proposta e não fala
com o cliente. Cada entrega é uma maquete nova e imutável; a versão da proposta fixa uma delas."""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

import psycopg

from lacatoni_ops.comercial import (
    Conflito,
    Diff,
    EstadoProposta,
    FactosExternos,
    LinhaSnapshot,
    carregar_factos_em_lote,
    carregar_snapshot,
    diff,
    emitir_evento,
    enviar_versao,
    estado_proposta_db,
    trocar_pedido_artigo,
    versao_anterior,
)
from lacatoni_ops.comercial import cancelar_proposta as cancelar_proposta_comercial
from lacatoni_ops.comercial import desistir_alteracao as desistir_alteracao_comercial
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
        morta = conn.execute("SELECT cancelada_em IS NOT NULL FROM proposta WHERE id = %s FOR UPDATE",
                             (proposta_id,)).fetchone()
        if morta and morta[0]:
            raise Conflito("proposta cancelada")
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
    """O Design entrega uma maquete (a primeira ou a seguinte a um pedido de alteração). Se era a última que faltava
    na proposta, o evento diz `ultima` (PE-609: o comercial recebe "Pronta a enviar")."""
    exigir(autor, Acao.GERIR_TAREFA_DESIGN)
    if not _HASH.fullmatch(ficheiro_hash):
        raise ValueError("hash inválido (sha256 em hexadecimal minúsculo)")
    with conn.transaction():
        dona = conn.execute("SELECT proposta_id FROM design_tarefa WHERE id = %s", (tarefa_id,)).fetchone()
        if dona is not None:     # as entregas da mesma proposta, uma de cada vez: só uma pode ser a última
            conn.execute("SELECT 1 FROM proposta WHERE id = %s FOR UPDATE", (dona[0],))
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
        falta = conn.execute("SELECT 1 FROM design_tarefa WHERE proposta_id = %s AND estado = 'pedida' LIMIT 1",
                             (pid,)).fetchone()
        emitir_evento(conn, tipo="maquete_entregue", chave=f"{tarefa_id}:{n}", proposta_id=pid,
                      autor=autor.id, dados={"tarefa_id": tarefa_id, "n": n, "ultima": falta is None})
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


def cancelar_tarefa(conn: psycopg.Connection, *, tarefa_id: int, motivo: str, autor: Utilizador) -> None:
    """O comercial dono desiste da maquete. As já enviadas ficam como o cliente as viu; o artigo
    volta a ficar sem maquete e pode ter uma tarefa nova."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    if not motivo.strip():
        raise ValueError("motivo obrigatório")
    with conn.transaction():
        pid, _, estado = _tarefa(conn, tarefa_id)
        exigir_dono(autor, _comercial_da_proposta(conn, pid))
        if estado == "cancelada":
            raise Conflito("a tarefa já está cancelada")
        conn.execute("UPDATE design_tarefa SET estado = 'cancelada', cancelada_em = now(), cancelada_por = %s,"
                     " motivo_cancelamento = %s WHERE id = %s", (autor.id, motivo.strip(), tarefa_id))
        emitir_evento(conn, tipo="maquete_cancelada", chave=str(tarefa_id), proposta_id=pid,
                      autor=autor.id, dados={"tarefa_id": tarefa_id, "motivo": motivo.strip()})


def cancelar_proposta(conn: psycopg.Connection, *, proposta_id: int, motivo: str, autor: Utilizador) -> None:
    """Cancela a proposta e os pedidos de maquete dela (C23). Vive aqui porque `comercial` não pode
    conhecer o Design: a app cancela sempre por este caminho."""
    with conn.transaction():
        cancelar_proposta_comercial(conn, proposta_id=proposta_id, motivo=motivo, autor=autor)
        for (tid,) in conn.execute("SELECT id FROM design_tarefa WHERE proposta_id = %s AND estado <> 'cancelada'"
                                   " ORDER BY id", (proposta_id,)).fetchall():
            cancelar_tarefa(conn, tarefa_id=tid, motivo=f"proposta cancelada: {motivo.strip()}", autor=autor)


def desistir_alteracao(conn: psycopg.Connection, *, proposta_id: int, motivo: str, autor: Utilizador) -> None:
    """Abandona a alteração (C04) e repõe o Design como estava na versão aprovada: os pedidos de
    artigos que só a alteração tinha são cancelados, e as maquetes que ela mudou voltam à que o cliente
    aprovou."""
    with conn.transaction():
        abandonadas = desistir_alteracao_comercial(conn, proposta_id=proposta_id, motivo=motivo, autor=autor)
        row = conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s AND estado = 'aprovada'",
                           (proposta_id,)).fetchone()
        if row is None:
            raise RuntimeError(f"proposta {proposta_id}: a versão aprovada desapareceu")
        aprovada = int(row[0])
        razao = f"alteração abandonada: {motivo.strip()}"
        da_aprovada = set(_artigos_novos_da_versao(conn, aprovada))
        so_da_alteracao = {p for v in abandonadas for p in _artigos_novos_da_versao(conn, v)} - da_aprovada
        for (tid,) in conn.execute("SELECT id FROM design_tarefa WHERE proposta_id = %s AND estado <> 'cancelada'"
                                   " AND pedido_artigo_id = ANY(%s) ORDER BY id",
                                   (proposta_id, sorted(so_da_alteracao))).fetchall():
            cancelar_tarefa(conn, tarefa_id=tid, motivo=razao, autor=autor)
        for pedido, maquete in sorted(maquetes_da_versao(conn, aprovada).items()):
            _repor_maquete(conn, proposta_id=proposta_id, pedido_artigo_id=pedido, maquete_id=maquete,
                           motivo=razao, autor=autor)


def _repor_maquete(conn: psycopg.Connection, *, proposta_id: int, pedido_artigo_id: int, maquete_id: int,
                   motivo: str, autor: Utilizador) -> None:
    """Deixa o artigo com uma tarefa viva cuja maquete é a aprovada. Maquetes e pedidos de alteração são
    imutáveis: se a tarefa mudou, cancela-se (o Design é avisado) e abre-se outra já entregue."""
    viva = conn.execute("SELECT id, estado FROM design_tarefa WHERE proposta_id = %s AND pedido_artigo_id = %s"
                        " AND estado <> 'cancelada' FOR UPDATE", (proposta_id, pedido_artigo_id)).fetchone()
    aprovada = conn.execute("SELECT tarefa_id, hash, nome, entregue_por, entregue_em FROM maquete WHERE id = %s",
                            (maquete_id,)).fetchone()
    if aprovada is None:
        raise RuntimeError(f"maquete {maquete_id} desapareceu")
    origem, hash_, nome, entregue_por, entregue_em = aprovada
    if viva and viva[1] == "entregue":
        atual = conn.execute("SELECT hash FROM maquete WHERE tarefa_id = %s ORDER BY n DESC LIMIT 1",
                             (viva[0],)).fetchone()
        if atual and atual[0] == hash_:
            return
    if viva:
        cancelar_tarefa(conn, tarefa_id=viva[0], motivo=motivo, autor=autor)
    nova = conn.execute(
        "INSERT INTO design_tarefa (proposta_id, pedido_artigo_id, briefing, prazo, responsavel_id, criada_por,"
        " estado) SELECT proposta_id, %s, briefing, prazo, responsavel_id, %s, 'entregue' FROM design_tarefa"
        " WHERE id = %s RETURNING id", (pedido_artigo_id, autor.id, origem)).fetchone()
    if nova is None:
        raise RuntimeError("falha ao repor a tarefa de Design")
    conn.execute("INSERT INTO design_anexo (tarefa_id, hash, nome) SELECT %s, hash, nome FROM design_anexo"
                 " WHERE tarefa_id = %s", (nova[0], origem))
    conn.execute("INSERT INTO maquete (tarefa_id, n, hash, nome, entregue_por, entregue_em)"
                 " VALUES (%s, 1, %s, %s, %s, %s)", (nova[0], hash_, nome, entregue_por, entregue_em))


def trocar_artigo(conn: psycopg.Connection, *, tarefa_id: int, pedido_artigo_id: int, revisao: str,
                  autor: Utilizador) -> int:
    """Troca o artigo novo de uma tarefa: as linhas do rascunho passam para o outro pedido de artigo,
    a tarefa antiga é cancelada e abre-se uma com o mesmo briefing e anexos. Devolve a nova."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    with conn.transaction():
        pid, antigo, estado = _tarefa(conn, tarefa_id)
        exigir_dono(autor, _comercial_da_proposta(conn, pid))
        if estado == "cancelada":
            raise Conflito("a tarefa está cancelada")
        if pedido_artigo_id == antigo:
            raise ValueError("o artigo novo é o mesmo")
        if conn.execute("SELECT 1 FROM pedido_artigo WHERE id = %s", (pedido_artigo_id,)).fetchone() is None:
            raise LookupError(f"pedido de artigo {pedido_artigo_id} não existe")
        if conn.execute("SELECT 1 FROM design_tarefa WHERE proposta_id = %s AND pedido_artigo_id = %s"
                        " AND estado <> 'cancelada'", (pid, pedido_artigo_id)).fetchone():
            raise Conflito("esse artigo já tem uma tarefa de Design nesta proposta")
        rascunho = conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s AND estado = 'rascunho'",
                                (pid,)).fetchone()
        if rascunho is None:
            raise Conflito("só se troca o artigo num rascunho: cria primeiro uma nova versão")
        trocar_pedido_artigo(conn, versao_id=int(rascunho[0]), autor=autor, revisao=revisao,
                             de=antigo, para=pedido_artigo_id)
        t = conn.execute("SELECT briefing, prazo, responsavel_id FROM design_tarefa WHERE id = %s",
                         (tarefa_id,)).fetchone()
        if t is None:
            raise RuntimeError(f'tarefa {tarefa_id} desapareceu')
        anexos = [Anexo(str(h), str(n)) for h, n in conn.execute(
            "SELECT hash, nome FROM design_anexo WHERE tarefa_id = %s ORDER BY id", (tarefa_id,))]
        cancelar_tarefa(conn, tarefa_id=tarefa_id, motivo="troca de artigo", autor=autor)
        return criar_tarefa(conn, proposta_id=pid, pedido_artigo_id=pedido_artigo_id, briefing=str(t[0]),
                            autor=autor, prazo=t[1], responsavel_id=t[2], anexos=anexos)


def diff_para_decisao(conn: psycopg.Connection, versao_id: int) -> Diff | None:
    """O diff face à versão anterior, com a maquete de cada linha de artigo novo: a fixada no envio
    ou, num rascunho, a que seria enviada agora."""
    anterior = versao_anterior(conn, versao_id)
    if anterior is None:
        return None
    return diff(_com_maquetes(conn, anterior), _com_maquetes(conn, versao_id))


def _com_maquetes(conn: psycopg.Connection, versao_id: int) -> dict[str, LinhaSnapshot]:
    row = conn.execute("SELECT proposta_id, estado FROM proposta_versao WHERE id = %s", (versao_id,)).fetchone()
    if row is None:
        raise LookupError(f"versão {versao_id} não existe")
    if row[1] == "rascunho":
        maquetes = {p: maquete_vigente(conn, int(row[0]), p) for p in _artigos_novos_da_versao(conn, versao_id)}
    else:
        maquetes = dict(maquetes_da_versao(conn, versao_id))
    return {k: replace(x, maquete_versao_id=maquetes.get(x.pedido_artigo_id))
            if x.pedido_artigo_id is not None else x
            for k, x in carregar_snapshot(conn, versao_id).items()}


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


def _espera_do_design(criada: datetime, cancelada: datetime | None, alteracoes: Sequence[datetime],
                      entregas: Sequence[datetime], ate: datetime | None) -> float:
    if cancelada is not None:                 # cancelada: já não se espera pelo Design depois disso
        ate = cancelada if ate is None else min(ate, cancelada)
    total = 0.0
    for i, ini in enumerate([criada, *alteracoes]):
        fim = entregas[i] if i < len(entregas) else ate
        if fim is None:
            raise ValueError("tarefa em aberto: indicar `ate`")
        total += horas_uteis_entre(ini, max(ini, fim))
    return total


_FACTOS_DA_ESPERA = ("SELECT t.proposta_id, t.criada_em, t.cancelada_em,"
                     " ARRAY(SELECT a.pedida_em FROM maquete_alteracao a WHERE a.tarefa_id = t.id ORDER BY a.apos_n),"
                     " ARRAY(SELECT m.entregue_em FROM maquete m WHERE m.tarefa_id = t.id ORDER BY m.n)"
                     " FROM design_tarefa t WHERE ")


def tempo_em_design(conn: psycopg.Connection, tarefa_id: int, ate: datetime | None = None) -> float:
    """Horas úteis que a tarefa esteve à espera do Design: do pedido à 1.ª entrega e de cada
    pedido de alteração à entrega seguinte. Sem entrega, conta até `ate`."""
    t = conn.execute(_FACTOS_DA_ESPERA + "t.id = %s", (tarefa_id,)).fetchone()
    if t is None:
        raise LookupError(f"tarefa {tarefa_id} não existe")
    return _espera_do_design(t[1], t[2], t[3], t[4], ate)


def tempos_em_design(conn: psycopg.Connection, ate: Mapping[int, datetime]) -> dict[int, float]:
    """O mesmo, somado por proposta e numa só consulta. `ate`: proposta -> instante até onde se conta."""
    total = dict.fromkeys(ate, 0.0)
    for pid, criada, cancelada, alteracoes, entregas in conn.execute(
            _FACTOS_DA_ESPERA + "t.proposta_id = ANY(%s) ORDER BY t.id", (list(ate),)):
        total[pid] += _espera_do_design(criada, cancelada, alteracoes, entregas, ate[pid])
    return total


__all__ = ["cancelar_proposta", "cancelar_tarefa", "desistir_alteracao", "diff_para_decisao", "trocar_artigo", "Anexo", "MaqueteInfo", "MaquetePendente", "maquetes_vigentes", "atribuir_responsavel", "criar_tarefa",
           "entregar_maquete", "enviar_versao_com_maquetes", "estado_proposta", "maquete_vigente",
           "maquetes_da_versao", "pedir_alteracao_maquete", "sem_maquete", "tempo_em_design", "tempos_em_design"]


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
