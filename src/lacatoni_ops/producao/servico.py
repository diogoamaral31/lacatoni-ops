"""Encomendas de produção (ADR-0006, primeira versão do PE-210).

- `lancar` cria a encomenda da versão aprovada quando a proposta entra em `em_producao` (idempotente). Uma versão
  aprovada nova (C04) suspende a encomenda anterior com motivo; o que já estava feito não se transfere sozinho.
- O que se conclui numa área liberta-se logo na seguinte, tamanho a tamanho (cada item é uma linha da versão).
- Os transferes são por encomenda; as Aplicações só abrem quando estão todos feitos.
- Os movimentos são imutáveis; corrige-se com uma reversão com motivo, recusada se as peças já avançaram.
- Quando tudo está embalado, a proposta fica pronta a faturar (`a_registar_sage`) na mesma transação.

Ordem dos locks: primeiro a proposta, depois a encomenda (a mesma do comercial e do `sage`)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg

from lacatoni_ops.comercial import EstadoProposta, estado_proposta_db, marcar_producao_concluida
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir

from .roteiros import passos, roteiro

_LOCK_FILA = 210


def _linha(row: Any, o_que: str) -> Any:
    if row is None:
        raise RuntimeError(f"{o_que}: a base não devolveu nada")
    return row


@dataclass(frozen=True)
class Ordem:
    id: int
    proposta_id: int
    numero: str
    cliente: str
    versao_n: int
    prioridade: int
    estado: str
    motivo: str | None
    pecas: int
    embaladas: int
    criada_em: datetime


@dataclass(frozen=True)
class Operacao:
    id: int
    ordem_id: int
    prioridade: int
    numero: str
    cliente: str
    area: str
    passo: int
    sku: str | None          # None: os transferes da encomenda
    cor: str | None
    tamanho: str | None
    necessaria: int
    concluida: int
    disponivel: int


@dataclass(frozen=True)
class Movimento:
    id: int
    operacao_id: int
    area: str
    tamanho: str | None
    qtd: int
    autor: str
    em: datetime
    motivo: str | None
    revertido: bool


_OPERACOES = """
SELECT * FROM (
  SELECT o.id, o.ordem_id, op.prioridade, p.numero, c.nome AS cliente, o.area, o.passo, i.sku, i.cor, i.tamanho,
         o.necessaria, o.concluida,
         (CASE WHEN o.item_id IS NULL OR o.passo = 0 THEN o.necessaria
               WHEN o.area = 'aplicacoes' AND coalesce(t.concluida < t.necessaria, false) THEN 0
               ELSE coalesce(a.concluida, 0) END) - o.concluida AS disponivel,
         op.estado AS estado_ordem, i.id AS item_id
  FROM operacao o
  JOIN ordem_producao op ON op.id = o.ordem_id
  JOIN proposta p ON p.id = op.proposta_id
  JOIN cliente c ON c.id = p.cliente_id
  LEFT JOIN ordem_item i ON i.id = o.item_id
  LEFT JOIN operacao a ON a.item_id = o.item_id AND a.passo = o.passo - 1
  LEFT JOIN operacao t ON t.ordem_id = o.ordem_id AND t.item_id IS NULL
) x
"""


def _operacao(r: Any) -> Operacao:
    return Operacao(int(r[0]), int(r[1]), int(r[2]), str(r[3]), str(r[4]), str(r[5]), int(r[6]), r[7], r[8], r[9],
                    int(r[10]), int(r[11]), int(r[12]))


# ---------------------------------------------------------------- lançamento
def lancar(conn: psycopg.Connection, proposta_id: int) -> int | None:
    """A encomenda da versão aprovada, criada se a proposta está em produção e ainda não a tem."""
    return _lancar(conn, proposta_id)[0]


def lancar_pendentes(conn: psycopg.Connection) -> int:
    """Rede de segurança do worker: propostas em produção sem encomenda e encomendas em curso de propostas
    canceladas. Devolve quantas lançou ou suspendeu."""
    ids = [int(r[0]) for r in conn.execute(
        "SELECT p.id FROM proposta p WHERE p.cancelada_em IS NULL AND p.versao_aprovada_id IS NOT NULL"
        " AND NOT EXISTS (SELECT 1 FROM ordem_producao o WHERE o.versao_id = p.versao_aprovada_id)"
        " AND NOT EXISTS (SELECT 1 FROM proposta_sage_doc d WHERE d.versao_id = p.versao_aprovada_id"
        "                 AND d.estado = 'ATIVO')"
        " UNION SELECT o.proposta_id FROM ordem_producao o JOIN proposta p ON p.id = o.proposta_id"
        " WHERE o.estado = 'em_curso' AND p.cancelada_em IS NOT NULL ORDER BY 1")]
    return sum(_lancar(conn, pid)[1] for pid in ids)


def _lancar(conn: psycopg.Connection, proposta_id: int) -> tuple[int | None, bool]:
    with conn.transaction():
        row = conn.execute("SELECT versao_aprovada_id, motivo_cancelamento FROM proposta WHERE id = %s FOR UPDATE",
                           (proposta_id,)).fetchone()
        if row is None:
            raise LookupError(f"proposta {proposta_id} não existe")
        versao_id, cancelamento = row
        if cancelamento is not None:
            suspensa = conn.execute("UPDATE ordem_producao SET estado = 'suspensa', motivo = %s WHERE proposta_id = %s"
                                    " AND estado = 'em_curso' RETURNING id",
                                    (f"proposta cancelada: {cancelamento}", proposta_id)).fetchall()
            if suspensa:
                _renumerar(conn)
            return None, bool(suspensa)
        if versao_id is not None:
            existente = conn.execute("SELECT id FROM ordem_producao WHERE versao_id = %s", (versao_id,)).fetchone()
            if existente:
                return int(existente[0]), False
        if versao_id is None or estado_proposta_db(conn, proposta_id) != EstadoProposta.EM_PRODUCAO:
            ativa = conn.execute("SELECT id FROM ordem_producao WHERE proposta_id = %s AND estado = 'em_curso'"
                                 " ORDER BY id DESC LIMIT 1", (proposta_id,)).fetchone()
            return (int(ativa[0]) if ativa else None), False
        n = conn.execute("SELECT n FROM proposta_versao WHERE id = %s", (versao_id,)).fetchone()
        conn.execute("UPDATE ordem_producao SET estado = 'suspensa', motivo = %s WHERE proposta_id = %s"
                     " AND estado = 'em_curso'", (f"substituída pela versão {n[0] if n else '?'}", proposta_id))
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_FILA,))
        prioridade = conn.execute("SELECT coalesce(max(prioridade), 0) + 1 FROM ordem_producao"
                                  " WHERE estado = 'em_curso'").fetchone()
        nova = conn.execute("INSERT INTO ordem_producao (proposta_id, versao_id, prioridade) VALUES (%s, %s, %s)"
                            " RETURNING id", (proposta_id, versao_id, prioridade[0] if prioridade else 1)).fetchone()
        if nova is None:
            raise RuntimeError("falha ao criar a encomenda de produção")
        oid = int(nova[0])
        transferes = 0
        for lid, sku, cor, tamanho, qtd, processo, categoria, n_pers in conn.execute(
                "SELECT l.id, s.codigo, l.cor, l.tamanho, l.qtd, m.processo_padrao, a.categoria,"
                " (SELECT count(*) FROM personalizacao x WHERE x.linha_id = l.id)"
                " FROM proposta_linha l LEFT JOIN linha_sku ls ON ls.linha_id = l.id"
                " LEFT JOIN sku s ON s.id = coalesce(l.sku_id, ls.sku_id)"
                " LEFT JOIN malha m ON m.codigo = substr(s.codigo, 8, 2)"
                " LEFT JOIN artigo_sage a ON a.codigo = s.codigo"
                " WHERE l.versao_id = %s ORDER BY l.ordem, l.id", (versao_id,)).fetchall():
            if sku is None:
                raise RuntimeError(f"a linha {lid} não tem SKU: a proposta não devia estar em produção")
            personalizado = int(n_pers) > 0
            transferes += int(n_pers)              # cada personalização é uma unidade (C09)
            nome = roteiro(processo=processo, malha=str(sku)[7:9], categoria=categoria)
            item = _linha(conn.execute(
                "INSERT INTO ordem_item (ordem_id, linha_id, sku, cor, tamanho, qtd, roteiro, personalizado)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (oid, lid, sku, cor, tamanho, qtd, nome, personalizado)).fetchone(), "item")
            for passo, area in enumerate(passos(nome, personalizado=personalizado)):
                conn.execute("INSERT INTO operacao (ordem_id, item_id, area, passo, necessaria)"
                             " VALUES (%s, %s, %s, %s, %s)", (oid, item[0], area, passo, qtd))
        if transferes:
            conn.execute("INSERT INTO operacao (ordem_id, item_id, area, passo, necessaria)"
                         " VALUES (%s, NULL, 'transferes', 0, %s)", (oid, transferes))
        return oid, True


# ---------------------------------------------------------------- registo
def _bloquear_ordem(conn: psycopg.Connection, ordem_id: int) -> tuple[int, int]:
    """Proposta e depois encomenda. Devolve (proposta_id, versao_id); recusa se a encomenda não está em curso."""
    row = conn.execute("SELECT proposta_id FROM ordem_producao WHERE id = %s", (ordem_id,)).fetchone()
    if row is None:
        raise LookupError(f"encomenda {ordem_id} não existe")
    conn.execute("SELECT 1 FROM proposta WHERE id = %s FOR UPDATE", (row[0],))
    o = _linha(conn.execute("SELECT proposta_id, versao_id, estado FROM ordem_producao WHERE id = %s FOR UPDATE",
                            (ordem_id,)).fetchone(), "encomenda")
    if o[2] != "em_curso":
        raise ValueError(f"a encomenda está {o[2]}: já não se regista nada nela")
    return int(o[0]), int(o[1])


def concluir(conn: psycopg.Connection, *, operacao_id: int, qtd: int, autor: Utilizador) -> int:
    """Regista `qtd` peças feitas nesta área. Devolve o id do movimento."""
    exigir(autor, Acao.REGISTAR_PRODUCAO)
    if qtd < 1:
        raise ValueError("a quantidade tem de ser positiva")
    with conn.transaction():
        row = conn.execute("SELECT ordem_id FROM operacao WHERE id = %s", (operacao_id,)).fetchone()
        if row is None:
            raise LookupError(f"operação {operacao_id} não existe")
        proposta_id, versao_id = _bloquear_ordem(conn, int(row[0]))
        op = _linha(conn.execute(_OPERACOES + " WHERE id = %s", (operacao_id,)).fetchone(), "operação")
        if qtd > int(op[12]):
            raise ValueError(f"só há {op[12]} disponível nesta área")
        mov = _linha(conn.execute("INSERT INTO movimento_producao (operacao_id, qtd, autor) VALUES (%s, %s, %s)"
                                  " RETURNING id", (operacao_id, qtd, autor.id)).fetchone(), "movimento")
        conn.execute("UPDATE operacao SET concluida = concluida + %s WHERE id = %s", (qtd, operacao_id))
        if not conn.execute("SELECT 1 FROM operacao WHERE ordem_id = %s AND concluida < necessaria LIMIT 1",
                            (row[0],)).fetchone():
            conn.execute("UPDATE ordem_producao SET estado = 'concluida', concluida_em = now() WHERE id = %s",
                         (row[0],))
            marcar_producao_concluida(conn, proposta_id=proposta_id, versao_id=versao_id)
        return int(mov[0])


def reverter(conn: psycopg.Connection, *, movimento_id: int, motivo: str, autor: Utilizador) -> int:
    """Anula um registo com motivo. Recusa se as peças já seguiram para a área seguinte."""
    exigir(autor, Acao.REGISTAR_PRODUCAO)
    if not motivo.strip():
        raise ValueError("o motivo é obrigatório")
    with conn.transaction():
        m = conn.execute("SELECT m.operacao_id, m.qtd, o.ordem_id FROM movimento_producao m"
                         " JOIN operacao o ON o.id = m.operacao_id WHERE m.id = %s", (movimento_id,)).fetchone()
        if m is None:
            raise LookupError(f"movimento {movimento_id} não existe")
        if int(m[1]) < 0:
            raise ValueError("uma reversão não se reverte: regista outra vez")
        _bloquear_ordem(conn, int(m[2]))
        if conn.execute("SELECT 1 FROM movimento_producao WHERE reverte_id = %s", (movimento_id,)).fetchone():
            raise ValueError("este registo já foi revertido")
        item_id, passo, concluida, necessaria = _linha(conn.execute(
            "SELECT item_id, passo, concluida, necessaria FROM operacao WHERE id = %s FOR UPDATE", (m[0],)).fetchone(),
            "operação")
        fica = int(concluida) - int(m[1])
        if item_id is not None:
            seguinte = conn.execute("SELECT concluida FROM operacao WHERE item_id = %s AND passo = %s",
                                    (item_id, passo + 1)).fetchone()
            avancou = seguinte is not None and fica < int(seguinte[0])
        else:
            avancou = fica < int(necessaria) and conn.execute(
                "SELECT 1 FROM operacao WHERE ordem_id = %s AND area = 'aplicacoes' AND concluida > 0 LIMIT 1",
                (m[2],)).fetchone() is not None
        if avancou:
            raise ValueError("as peças já avançaram para a área seguinte: reverte primeiro lá")
        novo = _linha(conn.execute("INSERT INTO movimento_producao (operacao_id, qtd, reverte_id, motivo, autor)"
                                   " VALUES (%s, %s, %s, %s, %s) RETURNING id",
                                   (m[0], -int(m[1]), movimento_id, motivo.strip(), autor.id)).fetchone(), "reversão")
        conn.execute("UPDATE operacao SET concluida = %s WHERE id = %s", (fica, m[0]))
        return int(novo[0])


def mover(conn: psycopg.Connection, *, ordem_id: int, posicao: int, autor: Utilizador) -> None:
    """Muda a encomenda de lugar na fila global e renumera 1..N. Atraso e progresso não reordenam."""
    exigir(autor, Acao.PLANEAR_PRODUCAO)
    with conn.transaction():
        _renumerar(conn, mover=(ordem_id, posicao))


def _renumerar(conn: psycopg.Connection, *, mover: tuple[int, int] | None = None) -> None:
    """Fila das encomendas em curso numerada 1..N, sem buracos; `mover` = (encomenda, nova posição)."""
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_FILA,))
    ids = [int(r[0]) for r in conn.execute(
        "SELECT id FROM ordem_producao WHERE estado = 'em_curso' ORDER BY prioridade, id FOR UPDATE")]
    if mover is not None:
        ordem_id, posicao = mover
        if ordem_id not in ids:
            raise ValueError("só se mexe na fila das encomendas em curso")
        ids.remove(ordem_id)
        ids.insert(max(0, min(posicao - 1, len(ids))), ordem_id)
    for i, oid in enumerate(ids, start=1):
        conn.execute("UPDATE ordem_producao SET prioridade = %s WHERE id = %s AND prioridade <> %s", (i, oid, i))


# ---------------------------------------------------------------- consulta
def ordens(conn: psycopg.Connection) -> list[Ordem]:
    """As em curso pela fila; depois as outras, das mais recentes."""
    return [Ordem(int(r[0]), int(r[1]), str(r[2]), str(r[3]), int(r[4]), int(r[5]), str(r[6]), r[7], int(r[8]),
                  int(r[9]), r[10]) for r in conn.execute(
        "SELECT o.id, o.proposta_id, p.numero, c.nome, v.n, o.prioridade, o.estado, o.motivo,"
        " coalesce((SELECT sum(qtd) FROM ordem_item i WHERE i.ordem_id = o.id), 0),"
        " coalesce((SELECT sum(x.concluida) FROM operacao x WHERE x.ordem_id = o.id AND x.area = 'embalamento'), 0),"
        " o.criada_em FROM ordem_producao o JOIN proposta p ON p.id = o.proposta_id"
        " JOIN cliente c ON c.id = p.cliente_id JOIN proposta_versao v ON v.id = o.versao_id"
        " ORDER BY o.estado <> 'em_curso', CASE WHEN o.estado = 'em_curso' THEN o.prioridade END,"
        " o.criada_em DESC, o.id")]


def carteira(conn: psycopg.Connection, area: str) -> list[Operacao]:
    """O que esta área tem para fazer agora, pela ordem da fila."""
    return [_operacao(r) for r in conn.execute(
        _OPERACOES + " WHERE area = %s AND estado_ordem = 'em_curso' AND disponivel > 0"
        " ORDER BY prioridade, ordem_id, item_id NULLS FIRST", (area,))]


def operacoes(conn: psycopg.Connection, ordem_id: int) -> list[Operacao]:
    return [_operacao(r) for r in conn.execute(
        _OPERACOES + " WHERE ordem_id = %s ORDER BY item_id NULLS FIRST, passo", (ordem_id,))]


def movimentos(conn: psycopg.Connection, ordem_id: int, limite: int = 100) -> list[Movimento]:
    return [Movimento(int(r[0]), int(r[1]), str(r[2]), r[3], int(r[4]), str(r[5]), r[6], r[7], bool(r[8]))
            for r in conn.execute(
        "SELECT m.id, m.operacao_id, o.area, i.tamanho, m.qtd, u.nome, m.em, m.motivo,"
        " EXISTS (SELECT 1 FROM movimento_producao r WHERE r.reverte_id = m.id)"
        " FROM movimento_producao m JOIN operacao o ON o.id = m.operacao_id"
        " LEFT JOIN ordem_item i ON i.id = o.item_id JOIN utilizador u ON u.id = m.autor"
        " WHERE o.ordem_id = %s ORDER BY m.id DESC LIMIT %s", (ordem_id, limite))]


def pendentes_por_area(conn: psycopg.Connection) -> dict[str, int]:
    """Peças disponíveis agora em cada área, nas encomendas em curso."""
    return {str(a): int(n) for a, n in conn.execute(
        "SELECT area, sum(disponivel) FROM (" + _OPERACOES  # noqa: S608 (só constantes; nada vem do pedido)
        + " WHERE estado_ordem = 'em_curso' AND disponivel > 0) y GROUP BY area")}


def proposta_de(conn: psycopg.Connection, *, ordem_id: int | None = None, operacao_id: int | None = None,
                movimento_id: int | None = None) -> int:
    """A proposta de uma encomenda, operação ou movimento (para gravar os comandos do Sage na mesma transação)."""
    row = conn.execute(
        "SELECT op.proposta_id FROM ordem_producao op JOIN operacao o ON o.ordem_id = op.id"
        " LEFT JOIN movimento_producao m ON m.operacao_id = o.id"
        " WHERE op.id = %s OR o.id = %s OR m.id = %s LIMIT 1", (ordem_id, operacao_id, movimento_id)).fetchone()
    if row is None:
        raise LookupError("não existe")
    return int(row[0])
