"""Tabela de preços (PE-106, D14). Importação com pré-visualização, tudo ou nada; vigências sem
sobreposição (garantido pela base de dados); preço sugerido por escalão; edição manual com teto."""
from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

import psycopg

from lacatoni_ops.platform.authz import (
    Acao,
    Recusado,
    Utilizador,
    exigir,
    exigir_dono,
    pode,
    preco_requer_aprovacao,
)

from .eventos import emitir_evento

TETO_PCT_OMISSAO = Decimal("10")
_COLUNAS = ("tipo", "chave", "escalao_qtd", "valor", "inicio")


class ImportacaoInvalida(ValueError):
    def __init__(self, erros: list[tuple[int, str]]) -> None:
        super().__init__("; ".join(f"linha {n}: {m}" for n, m in erros))
        self.erros = erros


class PrecoRequerAprovacao(Recusado):
    pass


@dataclass(frozen=True)
class LinhaPreco:
    tipo: str            # 'pai' | 'familia'
    chave: str
    escalao_qtd: int
    valor: Decimal
    inicio: date
    fim: date | None     # inclusivo; None = sem fim


@dataclass
class PreVisualizacao:
    linhas: list[LinhaPreco] = field(default_factory=list)
    erros: list[tuple[int, str]] = field(default_factory=list)   # (n.º da linha do ficheiro, motivo)

    @property
    def ok(self) -> bool:
        return not self.erros and bool(self.linhas)


def _data(txt: str) -> date:
    txt = txt.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(txt, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"data inválida: {txt!r}")


def _valor(txt: str) -> Decimal:
    try:
        v = Decimal(txt.strip().replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"valor inválido: {txt!r}") from None
    if not v.is_finite() or v < 0:
        raise ValueError(f"valor inválido: {txt!r}")
    return v


def pre_visualizar(texto: str) -> PreVisualizacao:
    """Lê o CSV (`;` ou `,`; decimais com vírgula ou ponto) e devolve as linhas válidas e os erros
    por linha. Não escreve nada."""
    texto = texto.lstrip("﻿")
    primeira = texto.splitlines()[0] if texto.strip() else ""
    delim = ";" if primeira.count(";") >= primeira.count(",") else ","
    leitor = csv.DictReader(io.StringIO(texto), delimiter=delim)
    pv = PreVisualizacao()
    cabecalho = [c.strip().lower() for c in (leitor.fieldnames or [])]
    faltam = [c for c in _COLUNAS if c not in cabecalho]
    if faltam:
        pv.erros.append((1, f"colunas em falta: {', '.join(faltam)}"))
        return pv
    leitor.fieldnames = cabecalho
    vistos: dict[tuple[str, str, int], list[tuple[date, date | None, int]]] = {}
    for n, linha in enumerate(leitor, start=2):
        try:
            tipo = (linha["tipo"] or "").strip().lower()
            chave = (linha["chave"] or "").strip()
            if tipo not in ("pai", "familia"):
                raise ValueError(f"tipo inválido: {tipo!r} (pai ou familia)")
            if not chave:
                raise ValueError("chave vazia")
            qtd = int((linha["escalao_qtd"] or "").strip())
            if qtd < 1:
                raise ValueError("escalao_qtd tem de ser >= 1")
            ini = _data(linha["inicio"] or "")
            fim_txt = (linha.get("fim") or "").strip()
            fim = _data(fim_txt) if fim_txt else None
            if fim is not None and fim < ini:
                raise ValueError("fim anterior ao início")
            item = LinhaPreco(tipo, chave, qtd, _valor(linha["valor"] or ""), ini, fim)
        except (ValueError, TypeError) as exc:
            pv.erros.append((n, str(exc)))
            continue
        for a, b, outra in vistos.get((tipo, chave, qtd), []):   # sobreposição dentro do ficheiro
            if item.inicio <= (b or date.max) and a <= (item.fim or date.max):
                pv.erros.append((n, f"vigência sobreposta com a linha {outra}"))
                break
        else:
            vistos.setdefault((tipo, chave, qtd), []).append((item.inicio, item.fim, n))
            pv.linhas.append(item)
    if not pv.linhas and not pv.erros:
        pv.erros.append((1, "ficheiro sem linhas"))
    return pv


def importar_precos(conn: psycopg.Connection, texto: str, *, nome: str, autor: Utilizador) -> int:
    """Tudo ou nada: com um só erro (no ficheiro ou por sobreposição com o que já existe) não se
    grava nada. Devolve o id da tabela importada."""
    exigir(autor, Acao.GERIR_PRECOS)
    pv = pre_visualizar(texto)
    if pv.erros:
        raise ImportacaoInvalida(pv.erros)
    try:
        with conn.transaction():
            row = conn.execute(
                "INSERT INTO tabela_preco (nome, hash_ficheiro, importada_por) VALUES (%s, %s, %s)"
                " RETURNING id", (nome, hashlib.sha256(texto.encode()).hexdigest(), autor.id)).fetchone()
            if row is None:
                raise RuntimeError("falha ao criar tabela de preços")
            for ln in pv.linhas:
                conn.execute(
                    "INSERT INTO preco (tabela_id, artigo_pai, familia, escalao_qtd, valor, vigencia)"
                    " VALUES (%s, %s, %s, %s, %s, daterange(%s, %s, '[]'))",
                    (row[0], ln.chave if ln.tipo == "pai" else None,
                     ln.chave if ln.tipo == "familia" else None, ln.escalao_qtd, ln.valor,
                     ln.inicio, ln.fim))
            emitir_evento(conn, tipo="tabela_preco_importada", chave=str(row[0]), autor=autor.id,
                          dados={"nome": nome, "linhas": len(pv.linhas)})
            return int(row[0])
    except psycopg.errors.ExclusionViolation as exc:
        raise ImportacaoInvalida([(0, "vigência sobreposta com preços já existentes")]) from exc


@dataclass(frozen=True)
class PrecoSugerido:
    preco_id: int
    valor: Decimal
    escalao_qtd: int


def preco_para(conn: psycopg.Connection, *, artigo_pai: str | None, familia: str | None, qtd: int,
               em: date) -> PrecoSugerido | None:
    """Preço de tabela: o do pai se existir, senão o da família; dentro da chave, o maior escalão
    cuja quantidade mínima não excede `qtd`, com vigência em `em`."""
    for chave in (f"P:{artigo_pai}" if artigo_pai else None, f"F:{familia}" if familia else None):
        if chave is None:
            continue
        row = conn.execute(
            "SELECT id, valor, escalao_qtd FROM preco WHERE chave = %s AND escalao_qtd <= %s"
            " AND vigencia @> %s::date ORDER BY escalao_qtd DESC LIMIT 1", (chave, qtd, em)).fetchone()
        if row:
            return PrecoSugerido(int(row[0]), row[1], int(row[2]))
    return None


def _dados_linha(conn: psycopg.Connection, linha_id: int) -> tuple[int, int, int, str | None, str | None, int]:
    """(proposta_id, comercial_id, qtd, pai, familia, versao_id) de uma linha."""
    row = conn.execute(
        "SELECT p.id, p.comercial_id, l.qtd, s.codigo, m.codigo, l.versao_id FROM proposta_linha l"
        " JOIN proposta_versao v ON v.id = l.versao_id JOIN proposta p ON p.id = v.proposta_id"
        " LEFT JOIN sku s ON s.id = l.sku_id LEFT JOIN pedido_artigo pa ON pa.id = l.pedido_artigo_id"
        " LEFT JOIN molde m ON m.id = pa.molde_id WHERE l.id = %s", (linha_id,)).fetchone()
    if row is None:
        raise LookupError(f"linha {linha_id} não existe")
    codigo = row[3]
    pai = codigo[:7] if codigo else None
    familia = codigo[4:7] if codigo else row[4]    # família = molde (assunção a confirmar)
    return int(row[0]), int(row[1]), int(row[2]), pai, familia, int(row[5])


def aplicar_preco_de_tabela(conn: psycopg.Connection, *, linha_id: int, autor: Utilizador,
                            em: date, qtd_escalao: int | None = None) -> PrecoSugerido | None:
    """Preenche o preço da linha com o da tabela (sem edição manual). None = sem preço de tabela.
    `qtd_escalao`: a quantidade que escolhe o escalão (por omissão, a da linha). O agente usa a do artigo todo, a mesma
    que o comercial viu no rascunho."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    with conn.transaction():
        pid, dono, qtd, pai, familia, _ = _dados_linha(conn, linha_id)
        exigir_dono(autor, dono)
        sugerido = preco_para(conn, artigo_pai=pai, familia=familia, qtd=qtd if qtd_escalao is None else qtd_escalao,
                              em=em)
        if sugerido is None:
            return None
        conn.execute(
            "UPDATE proposta_linha SET preco_unit = %s, preco_tabela_id = %s, preco_tabela_valor = %s,"
            " preco_editado_por = NULL, preco_aprovado_por = NULL WHERE id = %s",
            (sugerido.valor, sugerido.preco_id, sugerido.valor, linha_id))
        return sugerido


def definir_preco_linha(conn: psycopg.Connection, *, linha_id: int, preco: Decimal, autor: Utilizador,
                        teto_pct: Decimal = TETO_PCT_OMISSAO, aprovador: Utilizador | None = None) -> None:
    """Edição manual do preço (só num rascunho: os triggers recusam versões enviadas). Guarda o autor
    e o preço de tabela original. Acima do teto (ou sem preço de tabela) exige a aprovação de outra
    pessoa com permissão sobre preços."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    if preco < 0:
        raise ValueError("preço negativo")
    with conn.transaction():
        pid, dono, _, _, _, versao_id = _dados_linha(conn, linha_id)
        exigir_dono(autor, dono)
        row = conn.execute("SELECT preco_tabela_valor FROM proposta_linha WHERE id = %s",
                           (linha_id,)).fetchone()
        original: Decimal | None = row[0] if row else None
        precisa = original is None or preco_requer_aprovacao(preco, original, teto_pct)
        if precisa and (aprovador is None or not pode(aprovador, Acao.GERIR_PRECOS)
                        or aprovador.id == autor.id):
            raise PrecoRequerAprovacao(
                f"preço fora do teto de {teto_pct} % da tabela: exige a aprovação de outra pessoa")
        conn.execute(
            "UPDATE proposta_linha SET preco_unit = %s, preco_editado_por = %s, preco_aprovado_por = %s"
            " WHERE id = %s", (preco, autor.id, aprovador.id if precisa and aprovador else None, linha_id))
        emitir_evento(conn, tipo="preco_editado", chave=f"{linha_id}:{preco}:{datetime.now().timestamp()}",
                      proposta_id=pid, versao_id=versao_id, autor=autor.id,
                      dados={"linha_id": linha_id, "preco": str(preco),
                             "preco_tabela": str(original) if original is not None else None})
