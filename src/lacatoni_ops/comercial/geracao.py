"""Geração dos SKUs de uma versão aprovada (PE-114): orquestra catálogo e comercial.

A geração é interna (chamada pelo fluxo de aprovação/job): por isso não tem `exigir`. A correção de
um artigo rejeitado (PE-115) é um ato do comercial dono da proposta.
"""
from __future__ import annotations

from collections.abc import Sequence
from uuid import uuid4

import psycopg

from lacatoni_ops.catalogo import (
    FLAG_GUARDRAIL,
    AcaoValidacao,
    EntradaSku,
    ErroGeracao,
    carregar_catalogos,
    carregar_existentes,
    codigos_dos_niveis,
    codigos_rejeitados,
    corrigir_pedido_artigo,
    dados_pedido,
    garantir_molde,
    gerar,
    materializar,
    validar_skus,
)
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir, exigir_dono
from lacatoni_ops.platform.flags import is_enabled

from .clientes import prefixos_do_cliente
from .estados import EstadoVersao
from .eventos import emitir_evento
from .servico import Conflito, _bloquear_proposta, _versao, alteracao_em_curso, estado_proposta_db


class VerificacaoPendente(Exception):
    """O Sage não pôde confirmar que os códigos estão livres (C11): não se gera nada."""


class ErrosGeracao(Exception):
    def __init__(self, erros: tuple[ErroGeracao, ...]) -> None:
        super().__init__("; ".join(f"{e.tipo}: {e.mensagem}" for e in erros))
        self.erros = erros


def _prefixos_da_proposta(conn: psycopg.Connection, proposta_id: int) -> tuple[str, ...]:
    row = conn.execute("SELECT cliente_id FROM proposta WHERE id = %s", (proposta_id,)).fetchone()
    return prefixos_do_cliente(conn, int(row[0])) if row else ()


def _em_falta(malha: str | None, prefixo: str | None, do_cliente: tuple[str, ...]) -> str:
    faltas = [] if malha else ["falta a malha no pedido de artigo"]
    if not prefixo:
        faltas.append(f"o cliente tem vários prefixos ({', '.join(do_cliente)}): escolhe um em Corrigir artigo"
                      if do_cliente else "o cliente não tem prefixo: a administração define-o em Clientes,"
                                         " ou escolhe-se em Corrigir artigo")
    return "; ".join(faltas)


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
        if feitos and _rejeitados(conn, versao_id):
            raise ErrosGeracao((ErroGeracao(
                "sku_rejeitado", "há SKUs rejeitados: corrige o artigo antes de gerar outra vez"),))
        if not por_fazer:
            return feitos
        if not verificacao_sage_ok:
            raise VerificacaoPendente("verificação no Sage pendente: os códigos não foram confirmados livres")
        do_cliente = _prefixos_da_proposta(conn, pid)
        entradas: list[EntradaSku] = []
        erros: list[ErroGeracao] = []
        for _lid, key, pedido, cor, tam, _ in por_fazer:
            d = dados_pedido(conn, pedido)
            prefixo = d.prefixo or (do_cliente[0] if len(do_cliente) == 1 else None)
            if not prefixo or not d.malha:
                erros.append(ErroGeracao("sem_registo", _em_falta(d.malha, prefixo, do_cliente), linha_key=key))
                continue
            entradas.append(EntradaSku(key, prefixo, garantir_molde(conn, pedido), d.malha, cor, tam))
        if erros:
            raise ErrosGeracao(tuple(erros))
        existentes = carregar_existentes(conn, codigos_dos_niveis(entradas, aa))
        resultado = gerar(entradas, aa=aa, catalogos=carregar_catalogos(conn), existentes=existentes)
        if not resultado.ok:
            raise ErrosGeracao(resultado.erros)
        anulados = codigos_rejeitados(conn, (resultado.skus or {}).values())
        if anulados:
            raise ErrosGeracao(tuple(
                ErroGeracao("sku_rejeitado", f"o código {cod} foi rejeitado na validação: corrige o artigo",
                            linha_key=key, codigo=cod)
                for key, cod in (resultado.skus or {}).items() if cod in anulados))
        ids = materializar(conn, resultado, guardrail_ativa=is_enabled(conn, FLAG_GUARDRAIL))
        for lid, key, *_ in por_fazer:
            conn.execute("INSERT INTO linha_sku (linha_id, sku_id) VALUES (%s, %s)", (lid, ids[key]))
        anteriores = conn.execute("SELECT count(*) FROM evento WHERE tipo = 'skus_gerados' AND versao_id = %s",
                                  (versao_id,)).fetchone()
        vez = int(anteriores[0]) if anteriores else 0
        # uma geração depois de uma correção é um evento novo: quem valida tem de voltar a ser avisado
        emitir_evento(conn, tipo="skus_gerados", chave=f"{versao_id}:{vez + 1}" if vez else str(versao_id),
                      proposta_id=pid,
                      versao_id=versao_id, de=None, para=None, autor=None,
                      dados={"n": len(ids), "aa": aa})
        return {**feitos, **ids}


def validar_skus_das_versoes(conn: psycopg.Connection, *, sku_ids: Sequence[int], acao: AcaoValidacao,
                             validador: Utilizador, motivo: str | None = None, tipo_erro: str | None = None) -> int:
    """Validação humana de um lote (PE-115): quem aprovou uma das versões não a valida. Uma rejeição
    emite um evento por proposta, para o comercial saber o que corrigir."""
    ids = list(sku_ids)
    with conn.transaction():
        aprovou = conn.execute(
            "SELECT 1 FROM linha_sku ls JOIN proposta_linha l ON l.id = ls.linha_id JOIN proposta_versao v"
            " ON v.id = l.versao_id WHERE ls.sku_id = ANY(%s) AND v.decidida_por = %s LIMIT 1",
            (ids, validador.id)).fetchone()
        afetadas = conn.execute(
            "SELECT v.proposta_id, v.id, array_agg(DISTINCT s.codigo ORDER BY s.codigo) FROM linha_sku ls"
            " JOIN sku s ON s.id = ls.sku_id JOIN proposta_linha l ON l.id = ls.linha_id"
            " JOIN proposta_versao v ON v.id = l.versao_id JOIN proposta p ON p.id = v.proposta_id"
            " WHERE ls.sku_id = ANY(%s) AND v.estado = 'aprovada' AND p.cancelada_em IS NULL"
            " GROUP BY v.proposta_id, v.id ORDER BY v.proposta_id", (ids,)).fetchall()
        antes = {pid: estado_proposta_db(conn, pid) for pid, _, _ in afetadas}
        n = validar_skus(conn, sku_ids=ids, acao=acao, validador=validador,
                         aprovador_da_versao_id=validador.id if aprovou else None, motivo=motivo, tipo_erro=tipo_erro)
        if acao == AcaoValidacao.REJEITAR:
            for pid, vid, codigos in afetadas:
                emitir_evento(conn, tipo="skus_rejeitados", chave=uuid4().hex, proposta_id=pid, versao_id=vid,
                              de=antes[pid], para=estado_proposta_db(conn, pid), autor=validador.id,
                              dados={"codigos": codigos, "motivo": (motivo or "").strip(),
                                     "tipo_erro": (tipo_erro or "").strip()})
        return n


def _rejeitados(conn: psycopg.Connection, versao_id: int, pedido_artigo_id: int | None = None) -> bool:
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM proposta_linha l JOIN linha_sku ls ON ls.linha_id = l.id"
        " JOIN sku s ON s.id = ls.sku_id WHERE l.versao_id = %s AND s.validacao = 'rejeitado'"
        " AND (%s::bigint IS NULL OR l.pedido_artigo_id = %s))",
        (versao_id, pedido_artigo_id, pedido_artigo_id)).fetchone()
    return bool(row and row[0])


def corrigir_artigo(conn: psycopg.Connection, *, versao_id: int, pedido_artigo_id: int, autor: Utilizador,
                    prefixo: str | None = None, malha: str | None = None, molde: str | None = None) -> int:
    """Corrige o pedido de um artigo da versão aprovada e desliga os seus SKUs, para se gerarem outros
    (PE-115). Os rejeitados ficam anulados: o registo mantém-se e o código não volta a ser usado.
    Também serve antes da primeira geração, para preencher o prefixo ou a malha em falta.
    Devolve quantas linhas ficaram sem SKU."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    with conn.transaction():
        pid, n, estado = _versao(conn, versao_id)
        dono, cancelada = _bloquear_proposta(conn, pid)
        _, _, estado = _versao(conn, versao_id)            # outra vez, já com a proposta bloqueada
        exigir_dono(autor, dono)
        if cancelada:
            raise Conflito("proposta cancelada")
        if estado != EstadoVersao.APROVADA:
            raise Conflito(f"versão {n} está {estado}: só se corrigem artigos da versão aprovada")
        if alteracao_em_curso(conn, pid):
            raise Conflito("há uma alteração em curso: conclui-a ou abandona-a primeiro")
        ligadas = conn.execute(
            "SELECT l.id, s.validacao FROM proposta_linha l LEFT JOIN linha_sku ls ON ls.linha_id = l.id"
            " LEFT JOIN sku s ON s.id = ls.sku_id WHERE l.versao_id = %s AND l.pedido_artigo_id = %s",
            (versao_id, pedido_artigo_id)).fetchall()
        if not ligadas:
            raise LookupError(f"o artigo {pedido_artigo_id} não está na versão {n}")
        # `validacao` é None nas linhas ainda sem SKU
        com_sku = [(int(lid), v) for lid, v in ligadas if v is not None]
        rejeitado = any(v == "rejeitado" for _, v in com_sku)
        if com_sku and not rejeitado:
            raise Conflito("os SKUs deste artigo não foram rejeitados: não se refazem")
        mudou = corrigir_pedido_artigo(conn, pedido_artigo_id, prefixo=prefixo, malha=malha, molde=molde)
        if rejeitado and not mudou:
            raise Conflito("muda o prefixo, a malha ou o molde: o SKU novo sairia igual ao rejeitado")
        # os não rejeitados primeiro: a base de dados só desliga enquanto houver um rejeitado na versão
        for lid, _ in sorted(com_sku, key=lambda x: x[1] == "rejeitado"):
            conn.execute("DELETE FROM linha_sku WHERE linha_id = %s", (lid,))
        if mudou or com_sku:
            emitir_evento(conn, tipo="artigo_corrigido", chave=uuid4().hex, proposta_id=pid,
                          versao_id=versao_id, de=None, para=None, autor=autor.id,
                          dados={"pedido_artigo_id": pedido_artigo_id, "desligados": len(com_sku),
                                 "prefixo": prefixo, "malha": malha, "molde": molde})
        return len(com_sku)
