from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

import psycopg

from lacatoni_ops.platform.flags import is_enabled

from .diff import Diff, LinhaSnapshot, Personalizacao, diff
from .diff import Snapshot as Snapshot
from .estados import FactosExternos, FactosProposta


def adicionar_linha(
    conn: psycopg.Connection,
    *,
    versao_id: int,
    linha_key: str,
    cor: str,
    tamanho: str,
    qtd: int,
    preco_unit: Decimal,
    sku_id: int | None = None,
    pedido_artigo_id: int | None = None,
    personalizacoes: Sequence[Personalizacao] = (),
    ordem: int | None = None,
) -> int:
    """Acrescenta uma linha a um rascunho (os triggers recusam versões já enviadas)."""
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO proposta_linha (versao_id, linha_key, ordem, sku_id, pedido_artigo_id,"
            " cor, tamanho, qtd, preco_unit) VALUES (%s, %s,"
            " coalesce(%s, (SELECT coalesce(max(ordem), 0) + 1 FROM proposta_linha"
            "               WHERE versao_id = %s)), %s, %s, %s, %s, %s, %s) RETURNING id",
            (versao_id, linha_key, ordem, versao_id, sku_id, pedido_artigo_id, cor, tamanho, qtd,
             preco_unit),
        ).fetchone()
        if row is None:
            raise RuntimeError("falha ao inserir linha")
        for i, p in enumerate(personalizacoes, start=1):
            conn.execute("INSERT INTO personalizacao (linha_id, ordem, codigo, valor)"
                         " VALUES (%s, %s, %s, %s)", (row[0], i, p.codigo, p.valor))
        return int(row[0])


def carregar_snapshot(conn: psycopg.Connection, versao_id: int) -> dict[str, LinhaSnapshot]:
    linhas = conn.execute(
        "SELECT id, linha_key, sku_id, pedido_artigo_id, cor, tamanho, qtd, preco_unit"
        " FROM proposta_linha WHERE versao_id = %s ORDER BY ordem, id", (versao_id,)).fetchall()
    pers: dict[int, list[Personalizacao]] = {}
    for lid, codigo, valor in conn.execute(
            "SELECT p.linha_id, p.codigo, p.valor FROM personalizacao p"
            " JOIN proposta_linha l ON l.id = p.linha_id WHERE l.versao_id = %s"
            " ORDER BY p.linha_id, p.ordem", (versao_id,)):
        pers.setdefault(lid, []).append(Personalizacao(codigo, valor))
    return {
        r[1]: LinhaSnapshot(
            linha_key=r[1], sku_id=r[2], pedido_artigo_id=r[3], cor=r[4], tamanho=r[5], qtd=r[6],
            preco_unit=r[7], personalizacoes=tuple(pers.get(r[0], ())))
        for r in linhas
    }


def diff_versoes(conn: psycopg.Connection, versao_a: int, versao_b: int) -> Diff:
    return diff(carregar_snapshot(conn, versao_a), carregar_snapshot(conn, versao_b))


def carregar_factos(
    conn: psycopg.Connection, proposta_id: int, externos: FactosExternos | None = None
) -> FactosProposta:
    ext = externos or FactosExternos()
    row = conn.execute(
        """
        WITH ultima AS (
            SELECT id, estado FROM proposta_versao
            WHERE proposta_id = %(p)s AND desistida_em IS NULL ORDER BY n DESC LIMIT 1)
        SELECT
            p.cancelada_em IS NOT NULL,
            EXISTS (SELECT 1 FROM proposta_versao WHERE proposta_id = p.id AND estado = 'rascunho'),
            EXISTS (SELECT 1 FROM proposta_versao WHERE proposta_id = p.id AND estado = 'pendente'),
            coalesce((SELECT estado = 'aprovada' FROM ultima), false),
            EXISTS (SELECT 1 FROM proposta_linha l, ultima u
                    WHERE l.versao_id = u.id AND l.pedido_artigo_id IS NOT NULL),
            EXISTS (SELECT 1 FROM proposta_linha l, ultima u
                    WHERE l.versao_id = u.id AND l.pedido_artigo_id IS NOT NULL)
            AND NOT EXISTS (SELECT 1 FROM proposta_linha l, ultima u
                    WHERE l.versao_id = u.id AND l.pedido_artigo_id IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM linha_sku ls WHERE ls.linha_id = l.id))
        FROM proposta p WHERE p.id = %(p)s
        """, {"p": proposta_id}).fetchone()
    if row is None:
        raise LookupError(f"proposta {proposta_id} não existe")
    validacoes = [v for (v,) in conn.execute(
        "SELECT s.validacao FROM linha_sku ls JOIN sku s ON s.id = ls.sku_id"
        " JOIN proposta_linha l ON l.id = ls.linha_id JOIN proposta_versao v ON v.id = l.versao_id"
        " WHERE v.proposta_id = %s AND v.n = (SELECT max(n) FROM proposta_versao WHERE proposta_id = %s"
        " AND desistida_em IS NULL)",
        (proposta_id, proposta_id))]
    validados_db = bool(validacoes) and all(v in ("aprovado", "corrigido") for v in validacoes)
    # da versão mais recente: numa alteração (C04), o documento da anterior não regista a nova
    registada, erro, concluida = conn.execute(
        "WITH u AS (SELECT id FROM proposta_versao WHERE proposta_id = %s AND desistida_em IS NULL"
        " ORDER BY n DESC LIMIT 1)"
        " SELECT EXISTS (SELECT 1 FROM proposta_sage_doc d JOIN u ON u.id = d.versao_id WHERE d.estado = 'ATIVO'),"
        " EXISTS (SELECT 1 FROM proposta_sage_erro e JOIN u ON u.id = e.versao_id),"
        " EXISTS (SELECT 1 FROM proposta_producao_concluida c JOIN u ON u.id = c.versao_id)",
        (proposta_id,)).fetchone() or (False, False, False)
    return FactosProposta(
        cancelada=row[0], versao_rascunho=row[1], versao_pendente=row[2],
        mais_recente_aprovada=row[3], artigos_novos=row[4], skus_gerados=row[5],
        skus_validados=ext.skus_validados or validados_db,
        skus_rejeitados="rejeitado" in validacoes,
        guardrail_ativa=ext.guardrail_ativa and is_enabled(conn, "sku.aprovacao_humana"),
        sem_maquete=ext.sem_maquete, erro_sage=ext.erro_sage or erro, registada=ext.registada or registada,
        producao_concluida=ext.producao_concluida or concluida)


def carregar_factos_em_lote(
    conn: psycopg.Connection, proposta_ids: Sequence[int]
) -> dict[int, FactosProposta]:
    """Os mesmos factos de `carregar_factos`, para muitas propostas numa só consulta (pipeline).
    `sem_maquete` fica a falso: é um fact do Design, que o junta (design.estados_em_lote).
    """
    if not proposta_ids:
        return {}
    guardrail = is_enabled(conn, "sku.aprovacao_humana")
    rows = conn.execute(
        """
        SELECT p.id, p.cancelada_em IS NOT NULL,
               EXISTS (SELECT 1 FROM proposta_versao WHERE proposta_id = p.id AND estado = 'rascunho'),
               EXISTS (SELECT 1 FROM proposta_versao WHERE proposta_id = p.id AND estado = 'pendente'),
               coalesce(u.estado = 'aprovada', false),
               coalesce(a.novos, 0), coalesce(a.sem_sku, 0), coalesce(v.validacoes, '{}'),
               EXISTS (SELECT 1 FROM proposta_sage_doc d WHERE d.versao_id = u.id AND d.estado = 'ATIVO'),
               EXISTS (SELECT 1 FROM proposta_sage_erro e WHERE e.versao_id = u.id),
               EXISTS (SELECT 1 FROM proposta_producao_concluida c WHERE c.versao_id = u.id)
        FROM proposta p
        LEFT JOIN LATERAL (SELECT id, estado FROM proposta_versao WHERE proposta_id = p.id
                           AND desistida_em IS NULL ORDER BY n DESC LIMIT 1) u ON true
        LEFT JOIN LATERAL (
            SELECT count(*) FILTER (WHERE l.pedido_artigo_id IS NOT NULL) AS novos,
                   count(*) FILTER (WHERE l.pedido_artigo_id IS NOT NULL AND ls.linha_id IS NULL) AS sem_sku
            FROM proposta_linha l LEFT JOIN linha_sku ls ON ls.linha_id = l.id
            WHERE l.versao_id = u.id) a ON true
        LEFT JOIN LATERAL (
            SELECT array_agg(s.validacao) AS validacoes FROM linha_sku ls
            JOIN sku s ON s.id = ls.sku_id JOIN proposta_linha l ON l.id = ls.linha_id
            WHERE l.versao_id = u.id) v ON true
        WHERE p.id = ANY(%s)
        """, (list(proposta_ids),)).fetchall()
    out: dict[int, FactosProposta] = {}
    for pid, cancelada, rasc, pend, aprov, novos, sem_sku, validacoes, registada, erro, concluida in rows:
        out[int(pid)] = FactosProposta(
            cancelada=cancelada, versao_rascunho=rasc, versao_pendente=pend, mais_recente_aprovada=aprov,
            artigos_novos=novos > 0, skus_gerados=novos > 0 and sem_sku == 0,
            skus_validados=bool(validacoes) and all(x in ("aprovado", "corrigido") for x in validacoes),
            skus_rejeitados="rejeitado" in validacoes, guardrail_ativa=guardrail, registada=registada,
            erro_sage=erro, producao_concluida=concluida)
    return out
