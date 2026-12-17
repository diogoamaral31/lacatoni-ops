"""PE-124: arranque do piloto, uso semanal e contacto do suporte."""
from __future__ import annotations

import os
from dataclasses import asdict
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from lacatoni_ops import adocao
from lacatoni_ops.platform.janela import hoje

from .comum import Conn, User, dados_base64

router = APIRouter(prefix="/api")


class Ficheiro(BaseModel):
    conteudo_base64: Annotated[str, Field(max_length=3_000_000)]


class Pedidos(BaseModel):
    semana: date
    pedidos: Annotated[int, Field(ge=0, le=100_000)]


def _erros(erros: tuple[adocao.Erro, ...]) -> list[dict[str, Any]]:
    return [asdict(e) for e in erros]


@router.get("/adocao")
def estado(conn: Conn, u: User) -> dict[str, Any]:
    return {"tratadas": [asdict(t) for t in adocao.tratadas(conn, autor=u)],
            "uso": [{**asdict(s), "taxa": s.taxa} for s in adocao.uso_semanal(conn, hoje(), autor=u)]}


@router.post("/adocao/pre-visualizar")
def pre_visualizar(body: Ficheiro, conn: Conn, u: User) -> dict[str, Any]:
    pv = adocao.pre_visualizar(conn, dados_base64(body.conteudo_base64), autor=u)
    return {"propostas": [{"referencia": p.referencia, "cliente": p.cliente, "comercial": p.comercial, "fora": p.fora,
                           "linhas": len(p.linhas), "unidades": p.unidades, "total": str(p.total)} for p in pv.propostas],
            "ja_tratadas": pv.ja_tratadas, "por_tratar": pv.por_tratar, "erros": _erros(pv.erros)}


@router.post("/adocao/importar")
def importar(body: Ficheiro, conn: Conn, u: User) -> dict[str, Any]:
    return asdict(adocao.importar(conn, dados_base64(body.conteudo_base64), autor=u))


@router.put("/adocao/pedidos", status_code=204)
def pedidos(body: Pedidos, conn: Conn, u: User) -> None:
    adocao.registar_pedidos(conn, semana=body.semana, pedidos=body.pedidos, autor=u)


@router.get("/ajuda")
def ajuda(u: User) -> dict[str, str]:
    """Quem dá suporte e por que canal (texto livre em LACATONI_SUPORTE)."""
    return {"suporte": os.environ.get("LACATONI_SUPORTE", "").strip()}
