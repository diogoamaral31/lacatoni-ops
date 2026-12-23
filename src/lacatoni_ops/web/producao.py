"""Rotas da produção (ADR-0006 / PE-210): encomendas pela fila, carteira de cada área, registo e reversão, e a
prioridade. Quem regista na produção pode fechar a encomenda, e com ela a proposta passa a pronta a faturar: por
isso o registo vai por `com_sage`, que grava os comandos do Sage na mesma transação."""
from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from lacatoni_ops import comercial as com
from lacatoni_ops import producao
from lacatoni_ops.platform.authz import Acao, exigir

from .bridge import com_sage
from .comum import Conn, User

router = APIRouter(prefix="/api/producao")


@router.get("/ordens")
def ordens(conn: Conn, u: User) -> list[dict[str, Any]]:
    exigir(u, Acao.VER_PRODUCAO)
    return [asdict(o) for o in producao.ordens(conn)]


@router.get("/ordens/{oid}")
def ordem(oid: int, conn: Conn, u: User) -> dict[str, Any]:
    exigir(u, Acao.VER_PRODUCAO)
    o = next((x for x in producao.ordens(conn) if x.id == oid), None)
    if o is None:
        raise HTTPException(404, "encomenda não existe")
    return {"ordem": asdict(o), "operacoes": [asdict(x) for x in producao.operacoes(conn, oid)],
            "movimentos": [asdict(m) for m in producao.movimentos(conn, oid)]}


@router.get("/areas")
def areas(conn: Conn, u: User) -> list[dict[str, Any]]:
    exigir(u, Acao.VER_PRODUCAO)
    pendentes = producao.pendentes_por_area(conn)
    return [{"area": a, "nome": producao.NOMES[a], "pendentes": pendentes.get(a, 0)} for a in producao.AREAS]


@router.get("/areas/{area}")
def carteira(area: str, conn: Conn, u: User) -> list[dict[str, Any]]:
    exigir(u, Acao.VER_PRODUCAO)
    if area not in producao.AREAS:
        raise HTTPException(404, "área desconhecida")
    return [asdict(x) for x in producao.carteira(conn, area)]


class Concluir(BaseModel):
    qtd: int = Field(ge=-1_000_000, le=1_000_000)


@router.post("/operacoes/{op}/concluir", status_code=201)
def concluir(op: int, body: Concluir, conn: Conn, u: User) -> dict[str, Any]:
    exigir(u, Acao.REGISTAR_PRODUCAO)
    pid = producao.proposta_de(conn, operacao_id=op)
    with com_sage(conn, pid):
        mid = producao.concluir(conn, operacao_id=op, qtd=body.qtd, autor=u)
    return {"movimento": mid, "estado": com.estado_proposta_db(conn, pid).value}


class Reverter(BaseModel):
    motivo: Annotated[str, Field(max_length=500)]


@router.post("/movimentos/{mid}/reverter", status_code=201)
def reverter(mid: int, body: Reverter, conn: Conn, u: User) -> dict[str, Any]:
    exigir(u, Acao.REGISTAR_PRODUCAO)
    pid = producao.proposta_de(conn, movimento_id=mid)
    with com_sage(conn, pid):
        rid = producao.reverter(conn, movimento_id=mid, motivo=body.motivo, autor=u)
    return {"movimento": rid, "estado": com.estado_proposta_db(conn, pid).value}


class Prioridade(BaseModel):
    posicao: int = Field(ge=1, le=100_000)


@router.post("/ordens/{oid}/prioridade", status_code=204)
def prioridade(oid: int, body: Prioridade, conn: Conn, u: User) -> Response:
    producao.mover(conn, ordem_id=oid, posicao=body.posicao, autor=u)
    return Response(status_code=204)
