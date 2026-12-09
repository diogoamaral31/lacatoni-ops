"""Geração dos SKUs de uma versão aprovada (PE-114): orquestra catálogo e comercial.

Interna (chamada pelo fluxo de aprovação/job), não por um utilizador: por isso não há `exigir`.
"""
from __future__ import annotations

import psycopg

from lacatoni_ops.catalogo import (
    FLAG_GUARDRAIL,
    EntradaSku,
    ErroGeracao,
    carregar_catalogos,
    carregar_existentes,
    codigos_dos_niveis,
    dados_pedido,
    garantir_molde,
    gerar,
    materializar,
)
from lacatoni_ops.platform.flags import is_enabled

from .estados import EstadoVersao
from .eventos import emitir_evento
from .servico import Conflito, _bloquear_proposta, _versao


class VerificacaoPendente(Exception):
    """O Sage não pôde confirmar que os códigos estão livres (C11): não se gera nada."""


class ErrosGeracao(Exception):
    def __init__(self, erros: tuple[ErroGeracao, ...]) -> None:
        super().__init__("; ".join(f"{e.tipo}: {e.mensagem}" for e in erros))
        self.erros = erros


def _prefixo_do_cliente(conn: psycopg.Connection, proposta_id: int) -> str | None:
    rows = conn.execute(
        "SELECT x.codigo FROM cliente_prefixo cp JOIN prefixo x ON x.id = cp.prefixo_id"
        " JOIN proposta p ON p.cliente_id = cp.cliente_id WHERE p.id = %s", (proposta_id,)).fetchall()
    return rows[0][0] if len(rows) == 1 else None


def gerar_skus_da_versao(conn: psycopg.Connection, *, versao_id: int,
                         verificacao_sage_ok: bool) -> dict[str, int]:
    """Gera (idempotente) os SKUs das linhas de artigo novo da versão aprovada. Tudo ou nada.
    Devolve linha_key -> sku_id."""
    with conn.transaction():
        pid, n, estado = _versao(conn, versao_id)
        _bloquear_proposta(conn, pid)
        if estado != EstadoVersao.APROVADA:
            raise Conflito(f"versão {n} está {estado}: só se geram SKUs da versão aprovada")
        aa_row = conn.execute("SELECT aa FROM proposta_versao WHERE id = %s", (versao_id,)).fetchone()
        if aa_row is None or not aa_row[0]:
            raise RuntimeError(f"versão aprovada {versao_id} sem AA: violação do esquema")
        aa = str(aa_row[0])
        linhas = conn.execute(
            "SELECT l.id, l.linha_key, l.pedido_artigo_id, l.cor, l.tamanho, ls.sku_id"
            " FROM proposta_linha l LEFT JOIN linha_sku ls ON ls.linha_id = l.id"
            " WHERE l.versao_id = %s AND l.pedido_artigo_id IS NOT NULL ORDER BY l.ordem, l.id",
            (versao_id,)).fetchall()
        feitos = {r[1]: int(r[5]) for r in linhas if r[5] is not None}
        por_fazer = [r for r in linhas if r[5] is None]
        if not por_fazer:
            return feitos
        if not verificacao_sage_ok:
            raise VerificacaoPendente("verificação no Sage pendente: os códigos não foram confirmados livres")
        prefixo_cliente = _prefixo_do_cliente(conn, pid)
        entradas: list[EntradaSku] = []
        erros: list[ErroGeracao] = []
        for _lid, key, pedido, cor, tam, _ in por_fazer:
            d = dados_pedido(conn, pedido)
            prefixo = d.prefixo or prefixo_cliente
            if not prefixo or not d.malha:
                erros.append(ErroGeracao("sem_registo", "faltam prefixo ou malha no pedido de artigo",
                                         linha_key=key))
                continue
            entradas.append(EntradaSku(key, prefixo, garantir_molde(conn, pedido), d.malha, cor, tam))
        if erros:
            raise ErrosGeracao(tuple(erros))
        existentes = carregar_existentes(conn, codigos_dos_niveis(entradas, aa))
        resultado = gerar(entradas, aa=aa, catalogos=carregar_catalogos(conn), existentes=existentes)
        if not resultado.ok:
            raise ErrosGeracao(resultado.erros)
        ids = materializar(conn, resultado, guardrail_ativa=is_enabled(conn, FLAG_GUARDRAIL))
        for lid, key, *_ in por_fazer:
            conn.execute("INSERT INTO linha_sku (linha_id, sku_id) VALUES (%s, %s)", (lid, ids[key]))
        emitir_evento(conn, tipo="skus_gerados", chave=str(versao_id), proposta_id=pid,
                      versao_id=versao_id, de=None, para=None, autor=None,
                      dados={"n": len(ids), "aa": aa})
        return {**feitos, **ids}
