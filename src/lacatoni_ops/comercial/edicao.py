"""PE-107: edição das linhas de um rascunho com deteção de edição simultânea.

Cada versão tem uma *revisão* (hash do conteúdo das linhas). Quem edita envia a revisão que viu;
se entretanto outra pessoa gravou, a revisão difere e a escrita é recusada (`ConflitoEdicao`),
por isso nenhuma alteração se perde em silêncio. A verificação e a escrita acontecem na mesma
transação, com a proposta bloqueada (C16).
"""
from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import psycopg

from lacatoni_ops.catalogo import codigo_da_variante, codigos_dos_skus, garantir_sku
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir, exigir_dono

from .diff import Personalizacao
from .precos import aplicar_preco_de_tabela
from .repo import adicionar_linha
from .servico import Conflito, _bloquear_proposta


class ConflitoEdicao(Conflito):
    """A versão mudou desde que a pessoa a viu."""


def revisao_da_versao(conn: psycopg.Connection, versao_id: int) -> str:
    h = hashlib.sha256()
    for r in conn.execute(
            "SELECT l.linha_key, l.ordem, l.sku_id, l.pedido_artigo_id, l.cor, l.tamanho, l.qtd, l.preco_unit,"
            " coalesce((SELECT string_agg(p.codigo || '=' || p.valor, '|' ORDER BY p.ordem)"
            "           FROM personalizacao p WHERE p.linha_id = l.id), '')"
            " FROM proposta_linha l WHERE l.versao_id = %s ORDER BY l.linha_key", (versao_id,)):
        h.update(repr((r[0], r[1], r[2], r[3], r[4], r[5], r[6], Decimal(r[7]).normalize(), r[8])).encode())
    return h.hexdigest()[:16]


def abrir_edicao(conn: psycopg.Connection, versao_id: int, autor: Utilizador, revisao: str) -> int:
    """Dentro da transação: dono, proposta bloqueada, rascunho, revisão atual. Devolve o id da proposta."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    row = conn.execute("SELECT proposta_id, estado FROM proposta_versao WHERE id = %s", (versao_id,)).fetchone()
    if row is None:
        raise LookupError(f"versão {versao_id} não existe")
    pid = int(row[0])
    dono, cancelada = _bloquear_proposta(conn, pid)
    exigir_dono(autor, dono)
    if cancelada:
        raise Conflito("proposta cancelada")
    if row[1] != "rascunho":
        raise Conflito("só os rascunhos se editam: esta versão já foi enviada")
    if revisao_da_versao(conn, versao_id) != revisao:
        raise ConflitoEdicao("a proposta foi alterada entretanto: recarrega antes de gravar")
    return pid


def _versao_da_linha(conn: psycopg.Connection, linha_id: int) -> int:
    row = conn.execute("SELECT versao_id FROM proposta_linha WHERE id = %s", (linha_id,)).fetchone()
    if row is None:
        raise LookupError(f"linha {linha_id} não existe")
    return int(row[0])


def skus_das_variantes(conn: psycopg.Connection, sku_id: int,
                       variantes: Iterable[tuple[str, str]]) -> dict[tuple[str, str], int]:
    """O SKU de cada (cor, tamanho) do artigo de `sku_id`: é o que a produção embala e a fatura cobra, por isso
    segue sempre a cor e o tamanho da linha. Uma variante que nunca existiu recusa-se."""
    codigo = codigos_dos_skus(conn, [sku_id])[sku_id]
    encontrados: dict[tuple[str, str], int] = {}
    faltam: list[str] = []
    for cor, tamanho in variantes:
        if codigo[9:] == cor + tamanho:
            encontrados[cor, tamanho] = sku_id
        elif len(codigo) == 15 and (outro := codigo_da_variante(conn, codigo[2:9], cor + tamanho)):
            encontrados[cor, tamanho] = garantir_sku(conn, outro)
        else:
            faltam.append(f"{cor} {tamanho}")
    if faltam:
        raise ValueError(f"não há SKU para {', '.join(faltam)} neste artigo: pesquisa outro ou pede um artigo novo")
    return encontrados


def _gravar_personalizacoes(conn: psycopg.Connection, linha_id: int, pers: Sequence[Personalizacao]) -> None:
    conn.execute("DELETE FROM personalizacao WHERE linha_id = %s", (linha_id,))
    for i, p in enumerate(pers, start=1):
        conn.execute("INSERT INTO personalizacao (linha_id, ordem, codigo, valor) VALUES (%s, %s, %s, %s)",
                     (linha_id, i, p.codigo, p.valor))


def _mudar_linha(conn: psycopg.Connection, linha_id: int, *, qtd: int | None, cor: str | None, tamanho: str | None,
                 personalizacoes: Sequence[Personalizacao] | None) -> None:
    if qtd is not None and qtd < 1:
        raise ValueError("quantidade tem de ser ≥ 1")
    atual = conn.execute("SELECT sku_id, cor, tamanho FROM proposta_linha WHERE id = %s", (linha_id,)).fetchone()
    if atual is None:
        raise LookupError(f"linha {linha_id} não existe")
    sku_id, variante = atual[0], ((cor or atual[1]).upper(), (tamanho or atual[2]).upper())
    if sku_id is not None and variante != (atual[1], atual[2]):
        sku_id = skus_das_variantes(conn, sku_id, [variante])[variante]
    conn.execute("UPDATE proposta_linha SET qtd = coalesce(%s, qtd), cor = %s, tamanho = %s, sku_id = %s WHERE id = %s",
                 (qtd, *variante, sku_id, linha_id))
    if personalizacoes is not None:
        _gravar_personalizacoes(conn, linha_id, personalizacoes)


def editar_linha(conn: psycopg.Connection, *, linha_id: int, autor: Utilizador, revisao: str,
                 qtd: int | None = None, cor: str | None = None, tamanho: str | None = None,
                 personalizacoes: Sequence[Personalizacao] | None = None) -> str:
    """Muda só os campos dados (None = não mexer). Devolve a nova revisão."""
    versao_id = _versao_da_linha(conn, linha_id)
    with conn.transaction():
        abrir_edicao(conn, versao_id, autor, revisao)
        _mudar_linha(conn, linha_id, qtd=qtd, cor=cor, tamanho=tamanho, personalizacoes=personalizacoes)
        return revisao_da_versao(conn, versao_id)


def remover_linha(conn: psycopg.Connection, *, linha_id: int, autor: Utilizador, revisao: str) -> str:
    versao_id = _versao_da_linha(conn, linha_id)
    with conn.transaction():
        abrir_edicao(conn, versao_id, autor, revisao)
        conn.execute("DELETE FROM proposta_linha WHERE id = %s", (linha_id,))
        return revisao_da_versao(conn, versao_id)


def trocar_pedido_artigo(conn: psycopg.Connection, *, versao_id: int, autor: Utilizador, revisao: str,
                         de: int, para: int) -> str:
    """Passa as linhas do artigo novo `de` para o `para`, num rascunho. Devolve a nova revisão."""
    with conn.transaction():
        abrir_edicao(conn, versao_id, autor, revisao)
        mudadas = conn.execute("UPDATE proposta_linha SET pedido_artigo_id = %s WHERE versao_id = %s"
                               " AND pedido_artigo_id = %s", (para, versao_id, de)).rowcount
        if not mudadas:
            raise Conflito("o rascunho não tem linhas deste artigo")
        return revisao_da_versao(conn, versao_id)


def adicionar_grelha(conn: psycopg.Connection, *, versao_id: int, autor: Utilizador, revisao: str,
                     cor: str, preco_unit: Decimal, quantidades: Mapping[str, int],
                     sku_id: int | None = None, pedido_artigo_id: int | None = None,
                     personalizacoes: Sequence[Personalizacao] = ()) -> tuple[list[int], str]:
    """Uma cor com várias quantidades por tamanho: cria uma linha por tamanho com quantidade > 0,
    tudo ou nada. Devolve (ids das linhas, nova revisão)."""
    if any(q < 0 for q in quantidades.values()):
        raise ValueError("quantidades negativas")
    pedidas = [(t.strip().upper(), q) for t, q in quantidades.items() if q > 0]
    if len({t for t, _ in pedidas}) != len(pedidas):
        raise ValueError("tamanho repetido (maiúsculas/minúsculas contam como o mesmo)")
    if not pedidas:
        raise ValueError("indica pelo menos uma quantidade")
    base = uuid.uuid4().hex[:10]
    with conn.transaction():
        abrir_edicao(conn, versao_id, autor, revisao)
        cor = cor.strip().upper()
        skus = skus_das_variantes(conn, sku_id, [(cor, t) for t, _ in pedidas]) if sku_id is not None else {}
        ids = [adicionar_linha(conn, versao_id=versao_id, linha_key=f"L{base}-{i}", cor=cor,
                               tamanho=t, qtd=q, preco_unit=preco_unit, sku_id=skus.get((cor, t)),
                               pedido_artigo_id=pedido_artigo_id, personalizacoes=personalizacoes)
               for i, (t, q) in enumerate(pedidas)]
        return ids, revisao_da_versao(conn, versao_id)


@dataclass(frozen=True)
class AlteracaoLinha:
    """O que muda numa linha (`None` = fica como está). Sem `linha_key` é uma linha nova, com o SKU ou o pedido de
    artigo já resolvidos."""

    linha_key: str | None
    remover: bool = False
    qtd: int | None = None
    cor: str | None = None
    tamanho: str | None = None
    personalizacoes: tuple[Personalizacao, ...] | None = None
    sku_id: int | None = None
    pedido_artigo_id: int | None = None


def aplicar_alteracoes(conn: psycopg.Connection, *, versao_id: int, autor: Utilizador, revisao: str,
                       alteracoes: Sequence[AlteracaoLinha]) -> str:
    """Várias mudanças num rascunho, tudo ou nada. As linhas novas levam o preço de tabela. Devolve a nova revisão."""
    with conn.transaction():
        abrir_edicao(conn, versao_id, autor, revisao)
        ids = {str(r[0]): int(r[1]) for r in conn.execute(
            "SELECT linha_key, id FROM proposta_linha WHERE versao_id = %s", (versao_id,))}
        base = uuid.uuid4().hex[:10]
        for i, a in enumerate(alteracoes):
            if a.linha_key is None:
                if a.qtd is None or not a.cor or not a.tamanho:
                    raise ValueError("uma linha nova precisa de cor, tamanho e quantidade")
                lid = adicionar_linha(conn, versao_id=versao_id, linha_key=f"L{base}-{i}", cor=a.cor.upper(),
                                      tamanho=a.tamanho.upper(), qtd=a.qtd, preco_unit=Decimal(0), sku_id=a.sku_id,
                                      pedido_artigo_id=a.pedido_artigo_id, personalizacoes=a.personalizacoes or ())
                aplicar_preco_de_tabela(conn, linha_id=lid, autor=autor, em=date.today())
            elif a.linha_key not in ids:
                raise LookupError(f"a linha {a.linha_key} não existe na versão")
            elif a.remover:
                conn.execute("DELETE FROM proposta_linha WHERE id = %s", (ids[a.linha_key],))
            else:
                _mudar_linha(conn, ids[a.linha_key], qtd=a.qtd, cor=a.cor, tamanho=a.tamanho,
                             personalizacoes=a.personalizacoes)
        return revisao_da_versao(conn, versao_id)
