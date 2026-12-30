"""API HTTP da app (JSON) e servidor do front-end. Fina por desenho: autoriza, converte erros em
códigos HTTP e delega nos serviços dos módulos.

Login próprio, com 2FA para a administração (ADR-0005, ver `auth`). O cabeçalho `X-Utilizador: <id>` é só de
desenvolvimento e só se aceita com LACATONI_DEV_LOGIN=1."""
from __future__ import annotations

import base64
import binascii
import hmac
import logging
import os
import time
import uuid
from dataclasses import asdict
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from lacatoni_ops import agente as ag
from lacatoni_ops import catalogo as cat
from lacatoni_ops import comercial as com
from lacatoni_ops import comunicacao as cm
from lacatoni_ops import design as des
from lacatoni_ops import interpretacao as inter
from lacatoni_ops import kpi, sage
from lacatoni_ops import pipeline as pipe
from lacatoni_ops.operacao import alertas_da_operacao
from lacatoni_ops.platform import acesso
from lacatoni_ops.platform import alertas as alr
from lacatoni_ops.platform.authz import (
    VE_TODAS_AS_PROPOSTAS,
    Acao,
    Recusado,
    Utilizador,
    exigir,
    pode,
    pode_ver_proposta,
)
from lacatoni_ops.platform.flags import is_enabled
from lacatoni_ops.platform.janela import hoje
from lacatoni_ops.platform.migrate import MIGRATIONS_DIR
from lacatoni_ops.platform.observabilidade import METRICAS, configurar_logging
from lacatoni_ops.platform.segredos import (
    em_producao,
    ler_segredo,
    problemas_de_configuracao,
)
from lacatoni_ops.platform.storage import (
    ConteudoRecusado,
    armazem_do_ambiente,
    cabecalhos_descarga,
)

from . import admin, adocao, auth, bridge, correio, experiencia, pedidos, sugestoes
from . import producao as rotas_producao
from .bridge import com_sage
from .comum import CANAL_DEV, Conn, User, canal_cliente, diff_json
from .comum import proposta_ou_404 as _proposta_ou_404
from .comum import url_da_base as _url
from .comum import versao_info as _versao_info
from .protecao import LimiteDoCorpo, cabecalhos_de_seguranca

QTD = Annotated[int, Field(ge=1, le=1_000_000)]
PRECO = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=4, allow_inf_nan=False)]
PERSONALIZACOES = Annotated[list[dict[str, Annotated[str, Field(max_length=200)]]], Field(max_length=20)]
HORAS = Annotated[float, Field(gt=0, le=10_000, allow_inf_nan=False)]

FRONTEND = Path(__file__).resolve().parents[3] / "frontend" / "app"
_armazem = armazem_do_ambiente


router = APIRouter(prefix="/api")


# ------------------------------------------------------------------ sessão
@router.get("/dev/utilizadores")
def dev_utilizadores(conn: Conn) -> list[dict[str, Any]]:
    if os.environ.get("LACATONI_DEV_LOGIN") != "1":
        raise HTTPException(404)
    return [{"id": r[0], "nome": r[1], "papeis": r[2]} for r in conn.execute(
        "SELECT u.id, u.nome, coalesce(array_agg(p.papel) FILTER (WHERE p.papel IS NOT NULL), '{}')"
        " FROM utilizador u LEFT JOIN utilizador_papel p ON p.utilizador_id = u.id WHERE u.ativo"
        " GROUP BY u.id ORDER BY u.id")]


@router.get("/me")
def me(conn: Conn, u: User) -> dict[str, Any]:
    nome = conn.execute("SELECT nome FROM utilizador WHERE id = %s", (u.id,)).fetchone()
    return {"id": u.id, "nome": nome[0] if nome else "", "papeis": sorted(p.value for p in u.papeis),
            "pode": sorted(a.value for a in Acao if pode(u, a)),
            "guardrail": is_enabled(conn, cat.FLAG_GUARDRAIL),
            "sugestoes": (ve := pode(u, Acao.EDITAR_PROPOSTA) and inter.assistido_ligado(conn)),
            "experimentar_llm": ve and experiencia.disponivel(),
            "pedidos": pode(u, Acao.VER_PEDIDOS) and ag.agente_ligado(conn)}


# ------------------------------------------------------------------ apoio
@router.get("/clientes")
def clientes(conn: Conn, u: User) -> list[dict[str, Any]]:
    return [{"id": r[0], "nome": r[1], "codigo_sage": r[2]} for r in conn.execute(
        "SELECT id, nome, codigo_sage FROM cliente WHERE ativo ORDER BY nome")]


@router.get("/clientes/prefixos")
def clientes_prefixos(conn: Conn, u: User, q: str = "") -> list[dict[str, Any]]:
    exigir(u, Acao.GERIR_CATALOGOS)
    return [asdict(c) for c in com.prefixos_dos_clientes(conn, texto=q)]


class PrefixosDoCliente(BaseModel):
    prefixos: Annotated[list[Annotated[str, Field(max_length=8)]], Field(max_length=50)]


@router.put("/clientes/{cid}/prefixos")
def definir_prefixos(cid: int, body: PrefixosDoCliente, conn: Conn, u: User) -> dict[str, list[str]]:
    return {"prefixos": list(com.definir_prefixos_do_cliente(conn, cliente_id=cid, prefixos=body.prefixos, autor=u))}


@router.get("/catalogos")
def catalogos(conn: Conn, u: User) -> dict[str, list[dict[str, str]]]:
    colunas = {"prefixo": "descricao", "molde": "nome", "malha": "nome", "cor": "nome", "tamanho": "nome"}
    return {t: [{"codigo": r[0], "nome": r[1]} for r in conn.execute(
        f"SELECT codigo, {c} FROM {t} WHERE ativo ORDER BY {'ordem' if t == 'tamanho' else 'codigo'}")]  # noqa: S608
        for t, c in colunas.items()}


# ------------------------------------------------------------------ propostas
def _total(conn: psycopg.Connection, versao_id: int) -> Decimal:
    row = conn.execute("SELECT coalesce(sum(qtd * preco_unit), 0) FROM proposta_linha WHERE versao_id = %s",
                       (versao_id,)).fetchone()
    return Decimal(row[0]) if row else Decimal(0)


MAX_LISTA = 300


@router.get("/propostas")
def listar_propostas(conn: Conn, u: User, estado: str | None = None, q: str | None = None) -> list[dict[str, Any]]:
    """As `MAX_LISTA` mais recentes do que a pessoa pode ver e procurou: o limite vem depois dos filtros."""
    if not pode(u, Acao.VER_PROPOSTA):
        raise Recusado("sem permissão")
    rows = conn.execute(
        "SELECT p.id, p.numero, c.nome, u.nome, p.criada_em, v.id, v.n FROM proposta p"
        " JOIN cliente c ON c.id = p.cliente_id JOIN utilizador u ON u.id = p.comercial_id"
        " LEFT JOIN proposta_versao v ON v.id = p.versao_vigente_id"
        " WHERE (%(so)s::bigint IS NULL OR p.comercial_id = %(so)s)"
        " AND strpos(lower(p.numero || ' ' || c.nome), lower(%(q)s)) > 0"
        " ORDER BY p.id DESC LIMIT %(n)s",
        {"so": None if u.papeis & VE_TODAS_AS_PROPOSTAS else u.id, "q": q or "",
         "n": None if estado else MAX_LISTA}).fetchall()                 # o estado é derivado: filtra-se a seguir
    estados = des.estados_em_lote(conn, [r[0] for r in rows])
    if estado:
        rows = [r for r in rows if estados[r[0]].value == estado][:MAX_LISTA]
    totais: dict[int, Decimal] = dict(conn.execute("SELECT versao_id, sum(qtd * preco_unit) FROM proposta_linha WHERE versao_id = ANY(%s)"
                               " GROUP BY versao_id", ([r[5] for r in rows if r[5]],)).fetchall())
    return [{"id": pid, "numero": numero, "cliente": cliente, "comercial": dono, "estado": estados[pid].value,
             "versao": n, "total": str(totais.get(vig, 0)), "criada_em": criada.isoformat()}
            for pid, numero, cliente, dono, criada, vig, n in rows]


class NovaProposta(BaseModel):
    cliente_id: int


@router.post("/propostas", status_code=201)
def nova_proposta(body: NovaProposta, conn: Conn, u: User) -> dict[str, Any]:
    ref = com.criar_proposta(conn, cliente_id=body.cliente_id, comercial=u)
    com.criar_versao(conn, proposta_id=ref.id, autor=u)
    return {"id": ref.id, "numero": ref.numero}


def _linhas(conn: psycopg.Connection, versao_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT l.id, l.linha_key, l.cor, l.tamanho, l.qtd, l.preco_unit, l.preco_tabela_valor,"
        " l.preco_editado_por, s.codigo, pa.id, pa.descricao, ss.codigo, ss.validacao, ss.motivo_validacao,"
        " ss.tipo_erro, px.codigo, ml.codigo, mo.codigo FROM proposta_linha l"
        " LEFT JOIN sku s ON s.id = l.sku_id LEFT JOIN pedido_artigo pa ON pa.id = l.pedido_artigo_id"
        " LEFT JOIN linha_sku ls ON ls.linha_id = l.id LEFT JOIN sku ss ON ss.id = ls.sku_id"
        " LEFT JOIN prefixo px ON px.id = pa.prefixo_id LEFT JOIN malha ml ON ml.id = pa.malha_id"
        " LEFT JOIN molde mo ON mo.id = pa.molde_id"
        " WHERE l.versao_id = %s ORDER BY l.ordem, l.id", (versao_id,)).fetchall()
    pers: dict[int, list[dict[str, str]]] = {}
    for lid, cod, val in conn.execute(
            "SELECT p.linha_id, p.codigo, p.valor FROM personalizacao p JOIN proposta_linha l"
            " ON l.id = p.linha_id WHERE l.versao_id = %s ORDER BY p.linha_id, p.ordem", (versao_id,)):
        pers.setdefault(lid, []).append({"codigo": cod, "valor": val})
    return [{"id": r[0], "linha_key": r[1], "cor": r[2], "tamanho": r[3], "qtd": r[4],
             "preco_unit": str(r[5]), "preco_tabela": str(r[6]) if r[6] is not None else None,
             "preco_editado": r[7] is not None, "sku": r[8], "pedido_artigo_id": r[9],
             "artigo_novo": r[10], "sku_gerado": r[11], "sku_validacao": r[12], "sku_motivo": r[13],
             "sku_tipo_erro": r[14], "pedido": {"prefixo": r[15], "malha": r[16], "molde": r[17]} if r[9] else None,
             "personalizacoes": pers.get(r[0], [])}
            for r in rows]


@router.get("/propostas/{pid}")
def detalhe_proposta(pid: int, conn: Conn, u: User, versao: int | None = None) -> dict[str, Any]:
    _, numero, cliente, dono = _proposta_ou_404(conn, u, pid)
    vers = conn.execute(
        "SELECT id, n, estado, enviada_em, decidida_em, aa, evidencia, desistida_em IS NOT NULL,"
        " motivo_desistencia FROM proposta_versao WHERE proposta_id = %s ORDER BY n", (pid,)).fetchall()
    atual = next((x for x in reversed(vers) if not x[7]), None)          # a última que não foi abandonada
    alvo = next((v for v in vers if v[0] == versao), atual)
    est = des.estado_proposta(conn, pid)
    eventos = [{"tipo": r[0], "quando": r[1].isoformat(), "de": r[2], "para": r[3]} for r in conn.execute(
        "SELECT tipo, ocorrido_em, de, para FROM evento WHERE proposta_id = %s ORDER BY id DESC LIMIT 40", (pid,))]
    tarefas = [{"id": r[0], "pedido_artigo_id": r[1], "artigo": r[2], "estado": r[3], "briefing": r[4],
                "maquetes": [{"n": m[0], "nome": m[1], "hash": m[2]} for m in conn.execute(
                    "SELECT n, nome, hash FROM maquete WHERE tarefa_id = %s ORDER BY n", (r[0],))]}
               for r in conn.execute(
                   "SELECT t.id, t.pedido_artigo_id, pa.descricao, t.estado, t.briefing FROM design_tarefa t"
                   " JOIN pedido_artigo pa ON pa.id = t.pedido_artigo_id WHERE t.proposta_id = %s"
                   " AND t.estado <> 'cancelada' ORDER BY t.id", (pid,))]
    cancelada = conn.execute("SELECT cancelada_em IS NOT NULL FROM proposta WHERE id = %s", (pid,)).fetchone()
    return {
        "id": pid, "numero": numero, "cliente": cliente, "dono": dono, "estado": est.value,
        "cancelada": bool(cancelada and cancelada[0]), "e_dono": u.id == dono,
        "pode_desistir": bool(u.id == dono and not (cancelada and cancelada[0])
                              and com.alteracao_em_curso(conn, pid)),
        "versoes": [{"id": v[0], "n": v[1], "estado": v[2], "tipo": com.tipo_versao(v[1], com.EstadoVersao(v[2])).value,
                     "enviada_em": v[3].isoformat() if v[3] else None,
                     "decidida_em": v[4].isoformat() if v[4] else None, "aa": v[5], "evidencia": v[6],
                     "desistida": v[7], "motivo_desistencia": v[8],
                     "total": str(_total(conn, v[0]))} for v in vers],
        "versao": alvo[0] if alvo else None,
        "linhas": _linhas(conn, alvo[0]) if alvo else [],
        "revisao": com.revisao_da_versao(conn, alvo[0]) if alvo else None,
        "diff": diff_json(conn, des.diff_para_decisao(conn, alvo[0])) if alvo else None,
        "tarefas": tarefas, "eventos": eventos, "sage_bloqueio": sage.bloqueio_do_registo(conn, pid),
    }


@router.post("/propostas/{pid}/versoes", status_code=201)
def nova_versao(pid: int, conn: Conn, u: User) -> dict[str, int]:
    _proposta_ou_404(conn, u, pid)
    return {"id": com.criar_versao(conn, proposta_id=pid, autor=u)}


def _pers(itens: list[dict[str, str]]) -> tuple[com.Personalizacao, ...]:
    try:
        return tuple(com.Personalizacao(p["codigo"].strip().upper(), p["valor"]) for p in itens)
    except KeyError as e:
        raise ValueError(f"personalização sem o campo {e.args[0]}") from e


class NovaLinha(BaseModel):
    sku_codigo: str | None = None
    pedido_artigo_id: int | None = None
    cor: str = Field(max_length=8)
    tamanho: str = Field(max_length=8)
    qtd: QTD
    preco_unit: PRECO | None = None
    personalizacoes: PERSONALIZACOES = []
    revisao: str | None = None   # se vier, só grava se ninguém alterou a versão entretanto


@router.post("/versoes/{vid}/linhas", status_code=201)
def nova_linha(vid: int, body: NovaLinha, conn: Conn, u: User) -> dict[str, Any]:
    pid, _, _ = _versao_info(conn, vid)
    _proposta_ou_404(conn, u, pid)
    if (body.sku_codigo is None) == (body.pedido_artigo_id is None):
        raise ValueError("indique um SKU existente ou um artigo novo")
    with conn.transaction():        # revisão, SKU, linha e preço: tudo ou nada, com a proposta bloqueada
        if body.revisao is not None:
            com.abrir_edicao(conn, vid, u, body.revisao)
        cor, tamanho = body.cor.strip().upper(), body.tamanho.strip().upper()
        sku_id = cat.garantir_sku(conn, body.sku_codigo) if body.sku_codigo else None
        if sku_id is not None:
            sku_id = com.skus_das_variantes(conn, sku_id, [(cor, tamanho)])[cor, tamanho]
        chave = f"L{uuid.uuid4().hex[:10]}"
        lid = com.adicionar_linha(
            conn, versao_id=vid, linha_key=chave, cor=cor, tamanho=tamanho, qtd=body.qtd,
            preco_unit=body.preco_unit or Decimal(0), sku_id=sku_id, pedido_artigo_id=body.pedido_artigo_id,
            personalizacoes=_pers(body.personalizacoes))
        sugerido = None
        if body.preco_unit is None:
            s = com.aplicar_preco_de_tabela(conn, linha_id=lid, autor=u, em=date.today())
            sugerido = str(s.valor) if s else None
    return {"id": lid, "preco_sugerido": sugerido, "revisao": com.revisao_da_versao(conn, vid)}


class Grelha(BaseModel):
    sku_codigo: str | None = None
    pedido_artigo_id: int | None = None
    cor: str = Field(max_length=8)
    preco_unit: PRECO | None = None
    quantidades: Annotated[dict[Annotated[str, Field(max_length=8)], Annotated[int, Field(ge=0, le=1_000_000)]],
                           Field(max_length=30)]
    personalizacoes: PERSONALIZACOES = []
    revisao: str


@router.post("/versoes/{vid}/grelha", status_code=201)
def nova_grelha(vid: int, body: Grelha, conn: Conn, u: User) -> dict[str, Any]:
    """Uma cor × vários tamanhos de uma vez (tudo ou nada)."""
    pid, _, _ = _versao_info(conn, vid)
    _proposta_ou_404(conn, u, pid)
    if (body.sku_codigo is None) == (body.pedido_artigo_id is None):
        raise ValueError("indique um SKU existente ou um artigo novo")
    with conn.transaction():        # SKU, linhas e preços: tudo ou nada
        sku_id = cat.garantir_sku(conn, body.sku_codigo) if body.sku_codigo else None
        ids, rev = com.adicionar_grelha(
            conn, versao_id=vid, autor=u, revisao=body.revisao, cor=body.cor, preco_unit=body.preco_unit or Decimal(0),
            quantidades=body.quantidades, sku_id=sku_id, pedido_artigo_id=body.pedido_artigo_id,
            personalizacoes=_pers(body.personalizacoes))
        sugerido = None
        if body.preco_unit is None:
            for lid in ids:
                s = com.aplicar_preco_de_tabela(conn, linha_id=lid, autor=u, em=date.today())
                sugerido = str(s.valor) if s else sugerido
            rev = com.revisao_da_versao(conn, vid)
    return {"ids": ids, "revisao": rev, "preco_sugerido": sugerido}


class EditarLinha(BaseModel):
    qtd: QTD | None = None
    cor: str | None = Field(default=None, max_length=8)
    tamanho: str | None = Field(default=None, max_length=8)
    personalizacoes: PERSONALIZACOES | None = None
    revisao: str


def _pid_da_linha(conn: psycopg.Connection, lid: int) -> int:
    row = conn.execute("SELECT v.proposta_id FROM proposta_linha l JOIN proposta_versao v ON v.id = l.versao_id"
                       " WHERE l.id = %s", (lid,)).fetchone()
    if row is None:
        raise HTTPException(404, "linha não encontrada")
    return int(row[0])


@router.patch("/linhas/{lid}")
def editar_linha(lid: int, body: EditarLinha, conn: Conn, u: User) -> dict[str, str]:
    _proposta_ou_404(conn, u, _pid_da_linha(conn, lid))
    pers = None if body.personalizacoes is None else _pers(body.personalizacoes)
    rev = com.editar_linha(conn, linha_id=lid, autor=u, revisao=body.revisao, qtd=body.qtd, cor=body.cor,
                           tamanho=body.tamanho, personalizacoes=pers)
    return {"revisao": rev}


@router.delete("/linhas/{lid}")
def remover_linha(lid: int, revisao: str, conn: Conn, u: User) -> dict[str, str]:
    _proposta_ou_404(conn, u, _pid_da_linha(conn, lid))
    return {"revisao": com.remover_linha(conn, linha_id=lid, autor=u, revisao=revisao)}


@router.get("/propostas/{pid}/revisao")
def revisao_proposta(pid: int, conn: Conn, u: User, versao: int | None = None) -> dict[str, Any]:
    """Leve, para a interface detetar que outra pessoa alterou a versão aberta."""
    _proposta_ou_404(conn, u, pid)
    if versao:
        row = conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s AND id = %s",
                           (pid, versao)).fetchone()
    else:
        row = conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s AND desistida_em IS NULL"
                           " ORDER BY n DESC LIMIT 1", (pid,)).fetchone()
    if row is None:
        return {"versao": None, "revisao": None}
    return {"versao": row[0], "revisao": com.revisao_da_versao(conn, row[0])}


class Preco(BaseModel):
    preco: PRECO | None = None   # None = aplicar o da tabela


@router.post("/linhas/{lid}/preco")
def preco_linha(lid: int, body: Preco, conn: Conn, u: User) -> dict[str, Any]:
    if body.preco is None:
        s = com.aplicar_preco_de_tabela(conn, linha_id=lid, autor=u, em=date.today())
        return {"preco": str(s.valor) if s else None}
    com.definir_preco_linha(conn, linha_id=lid, preco=body.preco, autor=u)
    return {"preco": str(body.preco)}


@router.get("/propostas/{pid}/contactos")
def contactos(pid: int, conn: Conn, u: User) -> list[dict[str, Any]]:
    _proposta_ou_404(conn, u, pid)
    cli = conn.execute("SELECT cliente_id FROM proposta WHERE id = %s", (pid,)).fetchone()
    return [{"id": c[0], "nome": c[1], "email": c[2], "pode_aprovar": c[3]}
            for c in com.contactos_do_cliente(conn, int(cli[0]) if cli else -1)]


class PrepararEnvio(BaseModel):
    para: str


@router.post("/versoes/{vid}/envio", status_code=201)
def preparar_envio(vid: int, body: PrepararEnvio, conn: Conn, u: User) -> dict[str, Any]:
    pid, _, _ = _versao_info(conn, vid)
    _proposta_ou_404(conn, u, pid)
    p = cm.preparar_envio(conn, versao_id=vid, para=body.para, autor=u, armazem=_armazem())
    return {"envio_id": p.envio_id, "para": p.para, "assunto": p.assunto, "corpo": p.corpo,
            "pdf_hash": p.pdf_hash, "maquetes": p.maquetes}


def _envio_da_proposta(conn: psycopg.Connection, u: Utilizador, eid: int) -> tuple[str, int]:
    row = conn.execute(
        "SELECT e.pdf_hash, p.id, p.comercial_id, p.numero, v.n FROM envio_versao e JOIN proposta_versao v"
        " ON v.id = e.versao_id JOIN proposta p ON p.id = v.proposta_id WHERE e.id = %s", (eid,)).fetchone()
    if row is None or not pode_ver_proposta(u, int(row[2])):
        raise HTTPException(404, "envio não encontrado")
    return str(row[0]), int(row[1])


@router.get("/envios/{eid}/pdf")
def pdf_do_envio(eid: int, conn: Conn, u: User) -> Response:
    sha, _ = _envio_da_proposta(conn, u, eid)
    return Response(_armazem().ler(f"{sha[:2]}/{sha}"), media_type="application/pdf",
                    headers=cabecalhos_descarga(f"proposta-{eid}.pdf", "application/pdf"))


@router.post("/envios/{eid}/confirmar")
def confirmar_envio(eid: int, conn: Conn, u: User) -> dict[str, Any]:
    _, pid = _envio_da_proposta(conn, u, eid)
    r = cm.confirmar_envio(conn, envio_id=eid, autor=u, armazem=_armazem(), canal=canal_cliente())
    return {"message_id": r.message_id, "ja_enviado": r.ja_enviado, "estado": des.estado_proposta(conn, pid).value}


@router.get("/dev/emails")
def dev_emails(u: User) -> list[dict[str, Any]]:
    """Emails que o canal de desenvolvimento 'enviou' (só em memória)."""
    return [{"para": m.para, "assunto": m.assunto, "anexos": [a.nome for a in m.anexos]}
            for m in CANAL_DEV.mensagens.values()]


class Resposta(BaseModel):
    tipo: com.TipoResposta
    evidencia: str
    in_reply_to: str | None = None
    versao_id: int | None = None
    remetente_email: str | None = None
    justificacao: str | None = None
    com_alteracoes: bool = False


@router.post("/propostas/{pid}/resposta")
def resposta(pid: int, body: Resposta, conn: Conn, u: User) -> dict[str, Any]:
    _proposta_ou_404(conn, u, pid)
    with com_sage(conn, pid):
        r = com.registar_resposta(conn, proposta_id=pid, autor=u, resposta=com.RespostaCliente(**body.model_dump()))
    return {"versao_id": r.versao_id, "tipo": r.tipo.value, "nova_versao_id": r.nova_versao_id}


class Cancelar(BaseModel):
    motivo: str


@router.post("/propostas/{pid}/cancelar")
def cancelar(pid: int, body: Cancelar, conn: Conn, u: User) -> dict[str, str]:
    _proposta_ou_404(conn, u, pid)
    with com_sage(conn, pid):
        des.cancelar_proposta(conn, proposta_id=pid, motivo=body.motivo, autor=u)
    return {"estado": des.estado_proposta(conn, pid).value}


class Fatura(BaseModel):
    ref_sage: str = Field(max_length=60)


@router.post("/propostas/{pid}/fatura")
def registar_fatura(pid: int, body: Fatura, conn: Conn, u: User) -> dict[str, str]:
    """ADR-0006, opção A: a fatura criada no Sage por uma pessoa fica registada na proposta pronta a faturar."""
    exigir(u, Acao.REGISTAR_FATURA)
    _proposta_ou_404(conn, u, pid)
    with com_sage(conn, pid):
        com.registar_fatura(conn, proposta_id=pid, ref_sage=body.ref_sage, autor=u)
    return {"estado": des.estado_proposta(conn, pid).value}


@router.post("/propostas/{pid}/desistir-alteracao")
def desistir_alteracao(pid: int, body: Cancelar, conn: Conn, u: User) -> dict[str, str]:
    _proposta_ou_404(conn, u, pid)
    with com_sage(conn, pid):
        des.desistir_alteracao(conn, proposta_id=pid, motivo=body.motivo, autor=u)
    return {"estado": des.estado_proposta(conn, pid).value}


def sage_verificado() -> bool:
    """TODO(PE-203): a verificação no Sage (C11) passa a vir da Bridge. Até lá só desenvolvimento e testes a assumem;
    em produção, sem a variável, não se geram SKUs (falha fechado)."""
    return os.environ.get("LACATONI_SAGE_VERIFICADO", "0" if em_producao() else "1") == "1"


@router.post("/versoes/{vid}/gerar-skus")
def gerar_skus(vid: int, conn: Conn, u: User) -> dict[str, Any]:
    pid, _, _ = _versao_info(conn, vid)
    _proposta_ou_404(conn, u, pid)
    with com_sage(conn, pid):
        ids = com.gerar_skus_da_versao(conn, versao_id=vid, verificacao_sage_ok=sage_verificado())
    return {"skus": len(ids), "estado": des.estado_proposta(conn, pid).value}


class CorrigirArtigo(BaseModel):
    prefixo: str | None = Field(default=None, max_length=8)
    malha: str | None = Field(default=None, max_length=8)
    molde: str | None = Field(default=None, max_length=8)


@router.post("/versoes/{vid}/artigos/{pedido_id}/corrigir")
def corrigir_artigo(vid: int, pedido_id: int, body: CorrigirArtigo, conn: Conn, u: User) -> dict[str, Any]:
    pid, _, _ = _versao_info(conn, vid)
    _proposta_ou_404(conn, u, pid)
    n = com.corrigir_artigo(conn, versao_id=vid, pedido_artigo_id=pedido_id, autor=u,
                            prefixo=body.prefixo, malha=body.malha, molde=body.molde)
    return {"estado": des.estado_proposta(conn, pid).value, "desligados": n}


# ------------------------------------------------------------------ artigos
@router.get("/artigos/pesquisa")
def pesquisa(conn: Conn, u: User, molde: str | None = None, malha: str | None = None, cor: str | None = None,
             texto: str | None = None, cliente_id: int | None = None) -> dict[str, Any]:
    prefixos = None
    if cliente_id:
        prefixos = list(com.prefixos_do_cliente(conn, cliente_id))
    r = cat.pesquisar_e_registar(conn, utilizador_id=u.id, molde=molde or None, malha=malha or None,
                                 cor=cor or None, texto=texto or None, prefixos=prefixos)
    return {"pesquisa_id": r.id, "total": r.candidatos,
            "resultados": [{"codigo": c.codigo, "categoria": c.categoria, "origem": c.origem} for c in r.resultados]}


class PedidoArtigo(BaseModel):
    pesquisa_id: int
    descricao: str
    malha: str | None = None
    molde: str | None = None
    cores: list[str] = []
    motivo_nao_reutilizar: str | None = None


@router.post("/pedidos-artigo", status_code=201)
def pedido_artigo(body: PedidoArtigo, conn: Conn, u: User) -> dict[str, int]:
    if not pode(u, Acao.EDITAR_PROPOSTA):
        raise Recusado("sem permissão")
    return {"id": cat.criar_pedido_artigo(conn, criado_por=u.id, **body.model_dump())}


# ------------------------------------------------------------------ design
@router.get("/design/tarefas")
def tarefas_design(conn: Conn, u: User) -> list[dict[str, Any]]:
    if not (pode(u, Acao.GERIR_TAREFA_DESIGN) or pode(u, Acao.EDITAR_PROPOSTA)):
        raise Recusado("sem permissão")
    rows = [r for r in conn.execute(
        "SELECT t.id, p.id, p.numero, pa.descricao, t.briefing, t.estado, t.prazo, p.comercial_id,"
        " t.estado = 'pedida' AND t.prazo < now()"
        " FROM design_tarefa t JOIN proposta p ON p.id = t.proposta_id JOIN pedido_artigo pa"
        " ON pa.id = t.pedido_artigo_id WHERE t.estado <> 'cancelada' ORDER BY t.estado, t.id DESC")
        if pode_ver_proposta(u, r[7])]
    maquetes: dict[int, list[dict[str, Any]]] = {}       # PE-612: para as miniaturas (uma consulta para todas)
    for tid, n, h, nome in conn.execute("SELECT tarefa_id, n, hash, nome FROM maquete WHERE tarefa_id = ANY(%s)"
                                        " ORDER BY tarefa_id, n", ([r[0] for r in rows],)):
        maquetes.setdefault(tid, []).append({"n": n, "hash": h, "nome": nome})
    return [{"id": r[0], "proposta_id": r[1], "numero": r[2], "artigo": r[3], "briefing": r[4],
             "estado": r[5], "prazo": r[6].isoformat() if r[6] else None, "dono": r[7], "atrasada": bool(r[8]),
             "maquetes": maquetes.get(r[0], [])} for r in rows]


class NovaTarefa(BaseModel):
    pedido_artigo_id: int
    briefing: str
    prazo: datetime | None = None


@router.post("/propostas/{pid}/design", status_code=201)
def criar_tarefa(pid: int, body: NovaTarefa, conn: Conn, u: User) -> dict[str, int]:
    _proposta_ou_404(conn, u, pid)
    return {"id": des.criar_tarefa(conn, proposta_id=pid, pedido_artigo_id=body.pedido_artigo_id,
                                   briefing=body.briefing, autor=u, prazo=body.prazo)}


class Maquete(BaseModel):
    nome: str
    tipo: str
    conteudo_base64: str


@router.post("/design/tarefas/{tid}/maquete", status_code=201)
def entregar(tid: int, body: Maquete, conn: Conn, u: User) -> dict[str, Any]:
    try:
        bruto = base64.b64decode(body.conteudo_base64, validate=True)
    except binascii.Error as exc:
        raise ValueError("ficheiro inválido (base64)") from exc
    try:
        obj = _armazem().guardar(bruto, tipo=body.tipo, nome=body.nome)
    except ConteudoRecusado as exc:
        raise ValueError(str(exc)) from exc
    mid = des.entregar_maquete(conn, tarefa_id=tid, ficheiro_hash=obj.sha256, nome=body.nome, autor=u)
    return {"id": mid, "hash": obj.sha256}


class AlteracaoMaquete(BaseModel):
    motivo: str


@router.post("/design/tarefas/{tid}/alteracao")
def alteracao_maquete(tid: int, body: AlteracaoMaquete, conn: Conn, u: User) -> dict[str, str]:
    des.pedir_alteracao_maquete(conn, tarefa_id=tid, motivo=body.motivo, autor=u)
    return {"estado": "pedida"}


class CancelarTarefa(BaseModel):
    motivo: str


@router.post("/design/tarefas/{tid}/cancelar")
def cancelar_tarefa(tid: int, body: CancelarTarefa, conn: Conn, u: User) -> dict[str, str]:
    des.cancelar_tarefa(conn, tarefa_id=tid, motivo=body.motivo, autor=u)
    return {"estado": "cancelada"}


class TrocarArtigo(BaseModel):
    pedido_artigo_id: int
    revisao: str


@router.post("/design/tarefas/{tid}/trocar-artigo")
def trocar_artigo(tid: int, body: TrocarArtigo, conn: Conn, u: User) -> dict[str, Any]:
    nova = des.trocar_artigo(conn, tarefa_id=tid, pedido_artigo_id=body.pedido_artigo_id,
                             revisao=body.revisao, autor=u)
    row = conn.execute("SELECT v.id FROM design_tarefa t JOIN proposta_versao v ON v.proposta_id = t.proposta_id"
                       " WHERE t.id = %s AND v.estado = 'rascunho'", (nova,)).fetchone()
    if row is None:
        raise RuntimeError('rascunho desapareceu')
    return {"tarefa_id": nova, "revisao": com.revisao_da_versao(conn, row[0])}


@router.get("/ficheiros/{sha}")
def ficheiro(sha: str, conn: Conn, u: User) -> Response:
    if not pode(u, Acao.VER_PROPOSTA) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise HTTPException(404)
    row = conn.execute("SELECT nome FROM maquete WHERE hash = %s LIMIT 1", (sha,)).fetchone()
    if row is None:
        raise HTTPException(404)
    dados = _armazem().ler(f"{sha[:2]}/{sha}")
    tipo = "application/pdf" if dados.startswith(b"%PDF") else "image/png" if dados.startswith(b"\x89PNG") \
        else "image/jpeg" if dados.startswith(b"\xff\xd8") else "application/octet-stream"
    return Response(dados, media_type=tipo, headers=cabecalhos_descarga(str(row[0]), tipo))


# ------------------------------------------------------------------ SKUs / guardrail
@router.get("/skus/pendentes")
def skus_pendentes(conn: Conn, u: User) -> list[dict[str, Any]]:
    if not pode(u, Acao.VALIDAR_SKU):
        raise Recusado("sem permissão")
    return [{"id": r[0], "codigo": r[1], "numero": r[2], "gerado_em": r[3].isoformat(), "aprovador": r[4]}
            for r in conn.execute(
                "SELECT s.id, s.codigo, p.numero, s.gerado_em, v.decidida_por FROM sku s"
                " JOIN linha_sku ls ON ls.sku_id = s.id JOIN proposta_linha l ON l.id = ls.linha_id"
                " JOIN proposta_versao v ON v.id = l.versao_id JOIN proposta p ON p.id = v.proposta_id"
                " WHERE s.validacao = 'pendente' ORDER BY s.gerado_em, s.codigo")]


class Validacao(BaseModel):
    ids: list[int]
    acao: cat.AcaoValidacao
    motivo: str | None = None
    tipo_erro: str | None = None


@router.post("/skus/validar")
def validar(body: Validacao, conn: Conn, u: User) -> dict[str, int]:
    propostas = [r[0] for r in conn.execute(
        "SELECT DISTINCT v.proposta_id FROM linha_sku ls JOIN proposta_linha l ON l.id = ls.linha_id"
        " JOIN proposta_versao v ON v.id = l.versao_id WHERE ls.sku_id = ANY(%s)", (list(body.ids),))]
    with com_sage(conn, *propostas):
        n = com.validar_skus_das_versoes(conn, sku_ids=body.ids, acao=body.acao, validador=u,
                                         motivo=body.motivo, tipo_erro=body.tipo_erro)
    return {"validados": n}


@router.get("/guardrail")
def guardrail(conn: Conn, u: User) -> dict[str, Any]:
    c = cat.criterio_guardrail(conn, date.today())
    return {"ativa": is_enabled(conn, cat.FLAG_GUARDRAIL), "unidades": c.unidades, "cumpre": c.cumpre,
            "data_cumprimento": c.data_cumprimento.isoformat() if c.data_cumprimento else None,
            "ultima_correcao": c.ultima_correcao.isoformat() if c.ultima_correcao else None}


# ------------------------------------------------------------------ preços
class CsvPrecos(BaseModel):
    texto: str
    nome: str = "tabela"


@router.post("/precos/pre-visualizar")
def pv_precos(body: CsvPrecos, conn: Conn, u: User) -> dict[str, Any]:
    if not pode(u, Acao.GERIR_PRECOS):
        raise Recusado("sem permissão")
    pv = com.pre_visualizar(body.texto)
    return {"ok": pv.ok, "erros": [{"linha": n, "motivo": m} for n, m in pv.erros],
            "linhas": [{"tipo": x.tipo, "chave": x.chave, "escalao": x.escalao_qtd, "valor": str(x.valor),
                        "inicio": x.inicio.isoformat(), "fim": x.fim.isoformat() if x.fim else None}
                       for x in pv.linhas[:200]], "total": len(pv.linhas)}


@router.post("/precos/importar", status_code=201)
def importar(body: CsvPrecos, conn: Conn, u: User) -> dict[str, int]:
    return {"linhas": com.importar_precos(conn, body.texto, nome=body.nome, autor=u)}


@router.get("/precos")
def precos(conn: Conn, u: User) -> list[dict[str, Any]]:
    return [{"id": r[0], "nome": r[1], "importada_em": r[2].isoformat(), "por": r[3]} for r in conn.execute(
        "SELECT t.id, t.nome, t.importada_em, u.nome FROM tabela_preco t JOIN utilizador u"
        " ON u.id = t.importada_por ORDER BY t.id DESC LIMIT 20")]


# ------------------------------------------------------------------ KPIs, notificações
@router.get("/kpis")
def kpis(conn: Conn, u: User) -> list[dict[str, Any]]:
    exigir(u, Acao.VER_KPIS)
    return [{"id": linha.id, "nome": linha.nome, "versao_query": linha.versao_query, "n": linha.medida.n,
             "p50": linha.medida.p50, "p90": linha.medida.p90, "extra": linha.medida.extra,
             "baseline": linha.baseline, "meta": linha.meta, "janela_dias": linha.janela_dias,
             "amostra_suficiente": linha.amostra_suficiente, "unidade": linha.unidade,
             "baseline_definida": linha.baseline_definida}
            for linha in kpi.painel(conn, datetime.now(UTC))]


@router.get("/notificacoes")
def notificacoes(conn: Conn, u: User) -> list[dict[str, Any]]:
    papeis = [p.value for p in u.papeis]
    return [{"id": r[0], "tipo": r[1], "assunto": r[2], "numero": r[3], "estado": r[4], "criada_em": r[5].isoformat()}
            for r in conn.execute(
                "SELECT n.id, n.tipo, n.assunto, p.numero, n.estado, n.criada_em FROM notificacao n"
                " LEFT JOIN proposta p ON p.id = n.proposta_id WHERE n.destinatario_id = %s"
                " OR (n.destinatario_id IS NULL AND n.destinatario_papel = ANY(%s)) ORDER BY n.id DESC LIMIT 30",
                (u.id, papeis))]



# ------------------------------------------------------------------ pipeline (PE-108)
def _pipeline_json(p: pipe.Pagina) -> dict[str, Any]:
    return {"total": p.total, "pagina": p.pagina, "tam": p.tam,
            "itens": [{"id": i.id, "numero": i.numero, "cliente": i.cliente, "comercial": i.comercial,
                       "estado": i.estado, "espera_de": i.espera_de, "desde": i.desde.isoformat(),
                       "horas_uteis": i.horas_uteis, "nivel": i.nivel.value} for i in p.itens]}


@router.get("/pipeline")
def pipeline_comercial(conn: Conn, u: User, comercial_id: int | None = None, cliente_id: int | None = None,
                       estado: str | None = None, pagina: int = 1, tam: int = 50) -> dict[str, Any]:
    return _pipeline_json(pipe.pipeline(conn, u, comercial_id=comercial_id, cliente_id=cliente_id,
                                        estado=estado or None, pagina=pagina, tam=tam))


@router.get("/pipeline/limiares")
def pipeline_limiares(conn: Conn, u: User) -> list[dict[str, Any]]:
    return [{"estado": x.estado, "atencao_h": x.atencao_h, "critico_h": x.critico_h}
            for x in sorted(pipe.limiares(conn).values(), key=lambda x: x.estado)]


class LimiarIn(BaseModel):
    atencao_h: HORAS
    critico_h: HORAS


@router.put("/pipeline/limiares/{estado}")
def definir_limiar(estado: str, body: LimiarIn, conn: Conn, u: User) -> dict[str, str]:
    pipe.definir_limiar(conn, autor=u, estado=estado, atencao_h=body.atencao_h, critico_h=body.critico_h)
    return {"estado": estado}


# ------------------------------------------------------------------ manutenção de catálogos (PE-123)
@router.get("/manutencao/catalogos/{catalogo}")
def valores_do_catalogo(catalogo: str, conn: Conn, u: User) -> list[dict[str, Any]]:
    if not pode(u, Acao.GERIR_CATALOGOS):
        raise Recusado("sem permissão para gerir catálogos")
    return cat.listar_valores(conn, catalogo)


class ValorIn(BaseModel):
    codigo: str = Field(min_length=1, max_length=8)
    nome: str = Field(min_length=1, max_length=120)
    ordem: int | None = Field(default=None, ge=0, le=100_000)
    processo_padrao: str | None = Field(default=None, max_length=40)


@router.post("/manutencao/catalogos/{catalogo}", status_code=201)
def criar_valor_catalogo(catalogo: str, body: ValorIn, conn: Conn, u: User) -> dict[str, int]:
    return {"id": cat.criar_valor(conn, autor=u, catalogo=catalogo, codigo=body.codigo.strip().upper(), nome=body.nome,
                                  ordem=body.ordem, processo_padrao=body.processo_padrao)}


class ValorEdicao(BaseModel):
    nome: str | None = Field(default=None, min_length=1, max_length=120)
    ordem: int | None = Field(default=None, ge=0, le=100_000)
    processo_padrao: str | None = Field(default=None, max_length=40)


@router.patch("/manutencao/catalogos/{catalogo}/{codigo}")
def atualizar_valor_catalogo(catalogo: str, codigo: str, body: ValorEdicao, conn: Conn, u: User) -> dict[str, str]:
    codigo = codigo.strip().upper()
    cat.atualizar_valor(conn, autor=u, catalogo=catalogo, codigo=codigo, nome=body.nome, ordem=body.ordem,
                        processo_padrao=body.processo_padrao)
    return {"codigo": codigo}


class AtivoIn(BaseModel):
    ativo: bool


@router.post("/manutencao/catalogos/{catalogo}/{codigo}/ativo")
def ativar_valor_catalogo(catalogo: str, codigo: str, body: AtivoIn, conn: Conn, u: User) -> dict[str, bool]:
    cat.mudar_ativo(conn, autor=u, catalogo=catalogo, codigo=codigo.strip().upper(), ativo=body.ativo)
    return {"ativo": body.ativo}


# ------------------------------------------------------------------ operação (PE-125/126)
LOG = logging.getLogger("lacatoni.web")
# sem algarismos: o filtro de dados pessoais dos logs tomava nove seguidos por um NIF e cortava o id
_SO_LETRAS = str.maketrans("0123456789", "ghijklmnop")
_METODOS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


def _erros_5xx() -> int:
    return METRICAS.eventos_na_janela("http_erros_5xx", alr.ERROS_5XX_JANELA_S)


def _alertas(conn: psycopg.Connection) -> list[alr.Alerta]:
    return alertas_da_operacao(
        conn, expiram=alr.credenciais_do_ambiente(os.environ.get("LACATONI_CREDENCIAIS_EXPIRAM")),
        erros_5xx=_erros_5xx())


def _avisar_erros() -> None:
    """Os 5xx só se contam na memória da web, por isso é ela que cria o aviso; o worker entrega-o."""
    try:
        with psycopg.connect(_url(), autocommit=True, connect_timeout=3) as c:
            cm.avisar_alertas(c, alr.alerta_de_erros(_erros_5xx()), dia=hoje())
    except Exception:                                                  # noqa: BLE001 - a base pode ser a causa
        LOG.warning("não foi possível criar o aviso de erros", exc_info=True)


@router.get("/alertas")
def alertas(conn: Conn, u: User) -> list[dict[str, str]]:
    if not pode(u, Acao.VER_AUDITORIA):
        raise Recusado("só a administração vê os alertas")
    return [{"codigo": a.codigo, "gravidade": a.gravidade.value, "mensagem": a.mensagem} for a in _alertas(conn)]


# ------------------------------------------------------------------ erros -> HTTP
def criar_app() -> FastAPI:
    if problemas := problemas_de_configuracao():
        raise RuntimeError("configuração inválida para produção: " + "; ".join(problemas))
    producao = em_producao()
    app = FastAPI(title="Lacatoni · Pré-encomenda",
                  docs_url=None if producao else "/api/docs", redoc_url=None,
                  openapi_url=None if producao else "/api/openapi.json")
    app.include_router(router)
    app.include_router(correio.router)
    app.include_router(sugestoes.router)
    app.include_router(pedidos.router)
    app.include_router(experiencia.router)
    app.include_router(admin.router)
    app.include_router(adocao.router)
    app.include_router(auth.router)
    app.include_router(bridge.router)
    app.include_router(bridge.gestao)
    app.include_router(rotas_producao.router)
    app.add_middleware(LimiteDoCorpo)      # dentro do _observar: o 413 também fica no log e nas métricas
    configurar_logging()
    proximo_aviso = 0.0       # no máximo uma tentativa de aviso por minuto

    @app.middleware("http")
    async def _observar(request: Request, call_next: Any) -> Response:
        nonlocal proximo_aviso
        rid = request.headers.get("x-request-id", "")[:40] or uuid.uuid4().hex[:12].translate(_SO_LETRAS)
        t0 = time.perf_counter()
        estado = 500
        metodo = request.method if request.method in _METODOS else "OUTRO"
        try:
            try:
                resp: Response = await call_next(request)
            except Exception:                                          # noqa: BLE001
                LOG.exception("erro não tratado", extra={"id_pedido": rid})
                resp = JSONResponse({"erro": "erro interno", "id_pedido": rid}, status_code=500)
            estado = resp.status_code
            resp.headers["X-Request-ID"] = rid
            for nome, valor in cabecalhos_de_seguranca(request.url.path).items():
                resp.headers.setdefault(nome, valor)
            return resp
        finally:
            rota = getattr(request.scope.get("route"), "path", "estatico")     # o modelo, nunca o URL com dados
            ms = (time.perf_counter() - t0) * 1000
            METRICAS.contar("http_pedidos_total", ajuda="pedidos HTTP", metodo=metodo, rota=rota, estado=str(estado))
            METRICAS.contar("http_duracao_ms_total", ms, ajuda="soma da duração em ms", rota=rota)
            if estado >= 500:
                METRICAS.contar("http_erros_5xx_total", ajuda="respostas 5xx")
                METRICAS.registar_evento("http_erros_5xx")
                if _erros_5xx() >= alr.ERROS_5XX_LIMITE and time.monotonic() >= proximo_aviso:
                    proximo_aviso = time.monotonic() + 60
                    await run_in_threadpool(_avisar_erros)
            LOG.log(logging.ERROR if estado >= 500 else logging.INFO, "pedido",
                    extra={"id_pedido": rid, "metodo": metodo, "rota": rota, "estado": estado, "ms": round(ms, 1)})

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"estado": "ok"}                                       # vivo: não toca na base de dados

    @app.get("/readyz", include_in_schema=False)
    def readyz() -> JSONResponse:
        try:
            with psycopg.connect(_url(), autocommit=True, connect_timeout=3) as c:
                aplicadas = {r[0] for r in c.execute("SELECT nome FROM schema_migration")}
        except Exception:                                              # noqa: BLE001
            LOG.warning("readyz: base de dados indisponível", exc_info=True)
            return JSONResponse({"estado": "indisponivel"}, status_code=503)
        ficheiros = sorted(p.name for p in MIGRATIONS_DIR.glob("*.sql"))
        if not ficheiros:       # nunca dizer "pronto" sem saber o que devia estar aplicado
            return JSONResponse({"estado": "sem_migracoes_no_pacote"}, status_code=503)
        em_falta = [n for n in ficheiros if n not in aplicadas]
        if em_falta:
            LOG.warning("readyz: migrações em falta", extra={"em_falta": ",".join(em_falta)})
            return JSONResponse({"estado": "migracoes_em_falta", "n": len(em_falta)}, status_code=503)
        return JSONResponse({"estado": "pronto"})

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request) -> Response:
        token = ler_segredo("LACATONI_METRICS_TOKEN")
        if not token:
            raise HTTPException(404)
        enviado = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(token.encode(), enviado.encode("latin-1", "replace")):
            raise HTTPException(401, "token inválido")
        extra: dict[str, float] = {}
        try:
            with psycopg.connect(_url(), autocommit=True, connect_timeout=3) as c:
                extra["lacatoni_jobs_pendentes"] = float(c.execute("SELECT count(*) FROM job WHERE estado = 'pendente'").fetchone()[0])  # type: ignore[index]
                extra["lacatoni_alertas_ativos"] = float(len(_alertas(c)))
            extra["lacatoni_db_up"] = 1.0
        except psycopg.OperationalError:
            LOG.warning("metrics: base de dados indisponível", exc_info=True)
            extra["lacatoni_db_up"] = 0.0
        return Response(METRICAS.renderizar(extra), media_type="text/plain; version=0.0.4")

    def erro(codigo: int, exc: Exception) -> JSONResponse:
        return JSONResponse({"erro": str(exc) or exc.__class__.__name__, "tipo": exc.__class__.__name__},
                            status_code=codigo)

    @app.exception_handler(acesso.AcessoRecusado)
    async def _credenciais(_: Request, exc: acesso.AcessoRecusado) -> JSONResponse:
        return erro(401, exc)

    @app.exception_handler(acesso.Bloqueado)
    async def _bloqueado(_: Request, exc: acesso.Bloqueado) -> JSONResponse:
        return erro(429, exc)

    @app.exception_handler(acesso.ConviteInvalido)
    async def _convite(_: Request, exc: acesso.ConviteInvalido) -> JSONResponse:
        return erro(410, exc)

    @app.exception_handler(Recusado)
    async def _recusado(_: Request, exc: Recusado) -> JSONResponse:
        return erro(403, exc)

    @app.exception_handler(com.Conflito)
    async def _conflito(_: Request, exc: com.Conflito) -> JSONResponse:
        return erro(409, exc)

    @app.exception_handler(com.ErrosGeracao)
    async def _geracao(_: Request, exc: com.ErrosGeracao) -> JSONResponse:
        return erro(409, exc)

    @app.exception_handler(cm.EnvioFalhou)
    async def _envio(_: Request, exc: cm.EnvioFalhou) -> JSONResponse:
        return erro(502, exc)

    @app.exception_handler(com.VerificacaoPendente)
    async def _verif(_: Request, exc: com.VerificacaoPendente) -> JSONResponse:
        return erro(503, exc)

    @app.exception_handler(cat.ConflitoCatalogo)
    async def _cc(_: Request, exc: cat.ConflitoCatalogo) -> JSONResponse:
        return erro(409, exc)

    @app.exception_handler(LookupError)
    async def _lookup(_: Request, exc: LookupError) -> JSONResponse:
        return erro(404, exc)

    @app.exception_handler(ValueError)
    async def _valor(_: Request, exc: ValueError) -> JSONResponse:
        return erro(422, exc)

    @app.exception_handler(InvalidOperation)
    async def _dec(_: Request, exc: InvalidOperation) -> JSONResponse:
        return erro(422, exc)

    @app.exception_handler(psycopg.errors.UniqueViolation)
    async def _uq(_: Request, exc: psycopg.errors.UniqueViolation) -> JSONResponse:
        return erro(409, Exception("já existe um registo igual"))

    @app.exception_handler(psycopg.errors.DataError)
    async def _dados(_: Request, exc: psycopg.errors.DataError) -> JSONResponse:
        return erro(422, Exception("valor inválido"))

    @app.exception_handler(psycopg.errors.IntegrityError)
    async def _integridade(_: Request, exc: psycopg.errors.IntegrityError) -> JSONResponse:
        return erro(409, Exception("o pedido viola uma regra de integridade dos dados"))

    @app.exception_handler(psycopg.errors.RaiseException)
    async def _db(_: Request, exc: psycopg.errors.RaiseException) -> JSONResponse:
        return erro(409, Exception(str(exc).splitlines()[0]))

    if FRONTEND.is_dir():
        app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="fe")
    return app


app = criar_app()
