"""Rotas dos pedidos do agente (PE-608). Finas: as regras estão em `agente.pedidos`. Com a flag `agente.pedidos`
desligada respondem como se não existissem."""
from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from lacatoni_ops import agente as ag

from .comum import Conn, User


def _ligado(conn: Conn) -> None:
    if not ag.agente_ligado(conn):
        raise HTTPException(404, "não encontrado")


router = APIRouter(prefix="/api/pedidos", dependencies=[Depends(_ligado)])
CODIGO = Annotated[str, Field(min_length=1, max_length=8)]


class Quantidade(BaseModel):
    codigo: CODIGO
    quantidade: Annotated[int, Field(ge=1, le=100_000)]


class LinhaRascunho(BaseModel):
    ordem: Annotated[int, Field(ge=1, le=50)]
    decisao: Literal["existente", "novo"] | None = None
    sku_codigo: str | None = Field(default=None, min_length=13, max_length=13)
    molde: str | None = Field(default=None, max_length=3)
    malha: str | None = Field(default=None, max_length=2)
    cor: str | None = Field(default=None, min_length=4, max_length=4)
    quantidades: Annotated[list[Quantidade], Field(max_length=20)] | None = None
    preco_unit: Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2, allow_inf_nan=False)] | None = None
    motivo_nao_reutilizar: str | None = Field(default=None, max_length=500)
    briefing: str | None = Field(default=None, max_length=4000)

    def dominio(self) -> ag.AlteracaoLinhaPedido:
        qtds = tuple((q.codigo, q.quantidade) for q in self.quantidades) if self.quantidades is not None else None
        return ag.AlteracaoLinhaPedido(**self.model_dump(exclude={"quantidades"}), quantidades=qtds)


class Rascunho(BaseModel):
    revisao: int
    cliente_id: int | None = None
    linhas: Annotated[list[LinhaRascunho], Field(max_length=50)] = []


class Revisao(BaseModel):
    revisao: int


class Descarte(Revisao):
    motivo: str = Field(min_length=1, max_length=500)


@router.get("")
def listar(conn: Conn, u: User) -> list[dict[str, Any]]:
    return ag.listar_pedidos(conn, u)


@router.get("/{pid}")
def detalhe(pid: int, conn: Conn, u: User) -> dict[str, Any]:
    return ag.ler_pedido(conn, u, pid)


@router.get("/{pid}/estado")
def estado(pid: int, conn: Conn, u: User) -> dict[str, Any]:
    """Para o ecrã acompanhar o agente (sem cache: `protecao` põe `no-store` em toda a API)."""
    return ag.estado_do_pedido(conn, u, pid)


@router.put("/{pid}/rascunho")
def editar(pid: int, body: Rascunho, conn: Conn, u: User) -> dict[str, Any]:
    rev = ag.editar_rascunho(conn, pedido_id=pid, autor=u, revisao=body.revisao, cliente_id=body.cliente_id,
                             linhas=[li.dominio() for li in body.linhas])
    return {"revisao": rev}


@router.post("/{pid}/confirmar")
def confirmar(pid: int, body: Revisao, conn: Conn, u: User) -> dict[str, Any]:
    return {"proposta_id": ag.confirmar_pedido(conn, pedido_id=pid, autor=u, revisao=body.revisao)}


@router.post("/{pid}/descartar")
def descartar(pid: int, body: Descarte, conn: Conn, u: User) -> dict[str, Any]:
    ag.descartar_pedido(conn, pedido_id=pid, autor=u, revisao=body.revisao, motivo=body.motivo)
    return {}
