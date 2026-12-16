"""PE-305: do CSV do cliente às linhas de um rascunho, sem LLM. Primeiro mostra-se o que se vai criar;
só se importa se não houver nada por resolver, e é tudo ou nada.

Uma cor ou um tamanho que o ficheiro escreve por extenso nunca se adivinha: a cor pede-se, o tamanho
aceita o código ou o nome do catálogo."""
from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import psycopg

from lacatoni_ops.catalogo import codigo_da_variante, garantir_sku, listar_valores, tamanhos_do_molde
from lacatoni_ops.comercial import (
    Personalizacao,
    abrir_edicao,
    adicionar_linha,
    aplicar_preco_de_tabela,
    revisao_da_versao,
)
from lacatoni_ops.platform.authz import Utilizador

from .mapeamentos import extrair_csv_do_cliente, mapeamento_de
from .tabelas import ErroLinha, LinhaExtraida, reconhecer


@dataclass(frozen=True)
class Grupo:
    """Uma linha a criar: mesma cor e tamanho, com ou sem personalização."""

    cor: str
    tamanho: str
    qtd: int
    personalizacoes: tuple[Personalizacao, ...]


@dataclass(frozen=True)
class PreVisualizacao:
    reconhecido: bool
    cabecalho: tuple[str, ...]
    mapeamento: Mapping[str, str]
    artigos: tuple[str, ...]
    grupos: tuple[Grupo, ...]
    erros: tuple[ErroLinha, ...]
    cores_por_resolver: tuple[str, ...]
    tamanhos_por_resolver: tuple[str, ...]
    avisos: tuple[str, ...]

    @property
    def unidades(self) -> int:
        return sum(g.qtd for g in self.grupos)


def cliente_da_versao(conn: psycopg.Connection, versao_id: int) -> int:
    row = conn.execute("SELECT p.cliente_id FROM proposta_versao v JOIN proposta p ON p.id = v.proposta_id"
                       " WHERE v.id = %s", (versao_id,)).fetchone()
    if row is None:
        raise LookupError(f"versão {versao_id} não existe")
    return int(row[0])


def _agrupar(linhas: list[tuple[str, str, LinhaExtraida]]) -> tuple[Grupo, ...]:
    somas: dict[tuple[str, str, bool, bool], tuple[int, list[Personalizacao]]] = {}
    for cor, tamanho, x in linhas:
        chave = (cor, tamanho, bool(x.nome), bool(x.numero))
        qtd, pers = somas.get(chave, (0, []))
        for _ in range(x.quantidade):
            if x.nome:
                pers.append(Personalizacao("NOME", x.nome))
            if x.numero:
                pers.append(Personalizacao("NUMC", x.numero))
        somas[chave] = (qtd + x.quantidade, pers)
    return tuple(Grupo(cor, tamanho, qtd, tuple(pers)) for (cor, tamanho, _, _), (qtd, pers) in somas.items())


def pre_visualizar_csv(conn: psycopg.Connection, *, versao_id: int, dados: bytes, artigo: str | None = None,
                       cor_padrao: str = "", cores: Mapping[str, str] | None = None) -> PreVisualizacao:
    cliente = cliente_da_versao(conn, versao_id)
    r = extrair_csv_do_cliente(conn, cliente, dados)
    usado = mapeamento_de(conn, cliente, r.cabecalho) or reconhecer(r.cabecalho)
    codigos_cor = {v["codigo"] for v in listar_valores(conn, "cor") if v["ativo"]}
    tamanhos: dict[str, str] = {}
    for v in listar_valores(conn, "tamanho"):
        if v["ativo"]:
            tamanhos.setdefault(str(v["nome"]).strip().upper(), str(v["codigo"]))
            tamanhos[str(v["codigo"])] = str(v["codigo"])
    artigos = tuple(dict.fromkeys(x.artigo for x in r.linhas if x.artigo))
    prontas: list[tuple[str, str, LinhaExtraida]] = []
    sem_cor: dict[str, None] = {}
    sem_tamanho: dict[str, None] = {}
    for x in r.linhas:
        if artigo is not None and x.artigo != artigo:
            continue
        escrita = x.cor.strip()
        cor = ((cores or {}).get(escrita) or escrita or cor_padrao).upper()
        if len(cor) != 4 or cor[:2] not in codigos_cor or cor[2:] not in codigos_cor:
            sem_cor[escrita or "(sem cor)"] = None
            continue
        tamanho = tamanhos.get(x.tamanho.strip().upper())
        if tamanho is None:
            sem_tamanho[x.tamanho] = None
            continue
        prontas.append((cor, tamanho, x))
    grupos = _agrupar(prontas)
    avisos = []
    if any(bool(x.nome) != bool(x.numero) for _, _, x in prontas if x.nome or x.numero):
        avisos.append("há peças com nome sem número (ou número sem nome): a proposta não poderá ser enviada"
                      " enquanto não forem completadas")
    return PreVisualizacao(r.reconhecido, r.cabecalho, dict(usado.colunas) if usado else {}, artigos, grupos,
                           r.erros, tuple(sem_cor), tuple(sem_tamanho), tuple(avisos))


def _recusar_se_incompleto(p: PreVisualizacao, artigo: str | None) -> None:
    motivos: list[str] = []
    if not p.reconhecido:
        motivos.append("cabeçalho não reconhecido: confirme primeiro as colunas")
    motivos += [f"linha {e.linha}: {e.motivo}" for e in p.erros[:20]]
    if artigo is None and len(p.artigos) > 1:
        motivos.append(f"o ficheiro tem mais do que um artigo ({', '.join(p.artigos)}): indique qual importar")
    if p.cores_por_resolver:
        motivos.append(f"cores por indicar: {', '.join(p.cores_por_resolver)}")
    if p.tamanhos_por_resolver:
        motivos.append(f"tamanhos que não existem no catálogo: {', '.join(p.tamanhos_por_resolver)}")
    if not motivos and not p.grupos:
        motivos.append("não há linhas para importar")
    if motivos:
        raise ValueError("; ".join(motivos))


def importar_csv(conn: psycopg.Connection, *, versao_id: int, autor: Utilizador, revisao: str, dados: bytes,
                 sku_codigo: str | None = None, pedido_artigo_id: int | None = None, artigo: str | None = None,
                 cor_padrao: str = "", cores: Mapping[str, str] | None = None) -> tuple[list[int], str, int]:
    """(ids das linhas, nova revisão, unidades). `sku_codigo` é um SKU qualquer do artigo: o de cada
    cor e tamanho resolve-se a partir dele e tem de já existir."""
    if (sku_codigo is None) == (pedido_artigo_id is None):
        raise ValueError("indique um SKU existente ou um artigo novo")
    with conn.transaction():
        abrir_edicao(conn, versao_id, autor, revisao)
        p = pre_visualizar_csv(conn, versao_id=versao_id, dados=dados, artigo=artigo, cor_padrao=cor_padrao,
                               cores=cores)
        _recusar_se_incompleto(p, artigo)
        skus: dict[tuple[str, str], int | None] = {(g.cor, g.tamanho): None for g in p.grupos}
        if sku_codigo is not None:
            chave_do_artigo = sku_codigo.upper()[2:9]
            permitidos = tamanhos_do_molde(conn, chave_do_artigo[2:5])
            problemas: list[str] = []
            for cor, tamanho in skus:
                if permitidos and tamanho not in permitidos:
                    problemas.append(f"o tamanho {tamanho} não existe no molde {chave_do_artigo[2:5]}")
                elif codigo := codigo_da_variante(conn, chave_do_artigo, cor + tamanho):
                    skus[cor, tamanho] = garantir_sku(conn, codigo)
                else:
                    problemas.append(f"não há SKU para {cor} {tamanho} neste artigo")
            if problemas:
                raise ValueError("; ".join(dict.fromkeys(problemas)))
        existentes = {(r[0], r[1], r[2], r[3]) for r in conn.execute(
            "SELECT sku_id, pedido_artigo_id, cor, tamanho FROM proposta_linha WHERE versao_id = %s", (versao_id,))}
        if repetidas := [f"{g.cor} {g.tamanho}" for g in p.grupos
                         if (skus[g.cor, g.tamanho], pedido_artigo_id, g.cor, g.tamanho) in existentes]:
            raise ValueError(f"a versão já tem linhas com: {', '.join(dict.fromkeys(repetidas))}")
        base = uuid.uuid4().hex[:10]
        ids: list[int] = []
        for i, g in enumerate(p.grupos):
            lid = adicionar_linha(
                conn, versao_id=versao_id, linha_key=f"C{base}-{i}", cor=g.cor, tamanho=g.tamanho, qtd=g.qtd,
                preco_unit=Decimal(0), sku_id=skus[g.cor, g.tamanho], pedido_artigo_id=pedido_artigo_id,
                personalizacoes=g.personalizacoes)
            aplicar_preco_de_tabela(conn, linha_id=lid, autor=autor, em=date.today())
            ids.append(lid)
        return ids, revisao_da_versao(conn, versao_id), p.unidades
