"""PE-308: o artigo de cada operação resolve-se sem o LLM. Uma mudança de cor ou tamanho, ou uma
linha nova, tem de dar num SKU que já existe e num tamanho do molde; o modelo nunca escreve códigos.

Resolução do texto livre: um código de 15 caracteres escrito pelo cliente, ou o único artigo da
versão. Com mais do que um artigo e sem código, fica por decidir pelo comercial."""
from __future__ import annotations

import re
from collections.abc import Mapping

import psycopg

from lacatoni_ops.catalogo import codigos_dos_skus, tamanhos_do_molde, variantes_do_artigo
from lacatoni_ops.comercial import LinhaSnapshot

from .validacao import VerificadorArtigo

_CODIGO = re.compile(r"(?<![A-Z0-9])\d{2}[A-Z0-9]{13}(?![A-Z0-9])")


def artigo_da_linha_nova(conn: psycopg.Connection, base: Mapping[str, LinhaSnapshot], texto: str,
                         variante: str) -> tuple[str, int | None] | None:
    """(artigo XX+molde+malha, None), ("", pedido de artigo novo), ou None se não se sabe de que artigo é a linha."""
    skus = codigos_dos_skus(conn, [x.sku_id for x in base.values() if x.sku_id])
    citados = {c[2:9] for c in _CODIGO.findall(texto.upper())
               if c[9:] == variante and variante in variantes_do_artigo(conn, c[2:9])}
    artigos = citados or {skus[x.sku_id][2:9] for x in base.values() if x.sku_id}
    novos = set() if citados else {x.pedido_artigo_id for x in base.values() if x.pedido_artigo_id}
    if not artigos and len(novos) == 1:
        return "", novos.pop()
    if len(artigos) != 1 or novos:
        return None
    return artigos.pop(), None


def verificador_de_artigo(conn: psycopg.Connection, base: Mapping[str, LinhaSnapshot], texto: str,
                          escolhidos: Mapping[tuple[str, str], str] | None = None) -> VerificadorArtigo:
    """`escolhidos`: o código de artigo que uma pessoa indicou para uma linha nova, por (cor, tamanho)."""
    skus = codigos_dos_skus(conn, [x.sku_id for x in base.values() if x.sku_id])

    def verificar(linha_key: str | None, cor: str, tamanho: str) -> str:
        variante = cor + tamanho
        if linha_key is not None:
            sku_id = base[linha_key].sku_id
            if sku_id is None:          # artigo novo: o SKU só nasce na aprovação
                return ""
            artigo = skus[sku_id][2:9]
        elif codigo := (escolhidos or {}).get((cor, tamanho)):
            artigo = codigo[2:9]
        else:
            achado = artigo_da_linha_nova(conn, base, texto, variante)
            if achado is None:
                return "não se sabe de que artigo é a linha nova"
            if achado[1] is not None:
                return ""
            artigo = achado[0]
        molde = artigo[2:5]
        if (tamanhos := tamanhos_do_molde(conn, molde)) and tamanho not in tamanhos:
            return f"o tamanho {tamanho} não existe no molde {molde}"
        if variante not in variantes_do_artigo(conn, artigo):
            return f"não há SKU existente para {cor} {tamanho} neste artigo"
        return ""

    return verificar
