"""Rotas de utilizadores e papéis (PE-008)."""
from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from lacatoni_ops.platform import utilizadores as usr
from lacatoni_ops.platform.authz import Acao, exigir

from .comum import Conn, User

router = APIRouter(prefix="/api")

PAPEIS = Annotated[list[Annotated[str, Field(max_length=32)]], Field(max_length=10)]


@router.get("/utilizadores")
def listar(conn: Conn, u: User) -> list[dict[str, Any]]:
    exigir(u, Acao.GERIR_UTILIZADORES)
    return [asdict(f) for f in usr.listar(conn)]


class NovoUtilizador(BaseModel):
    email: str = Field(max_length=254)
    nome: str = Field(max_length=120)
    papeis: PAPEIS = []


@router.post("/utilizadores", status_code=201)
def criar(body: NovoUtilizador, conn: Conn, u: User) -> dict[str, int]:
    return {"id": usr.criar(conn, email=body.email, nome=body.nome, papeis=body.papeis, autor=u)}


class AlteracaoUtilizador(BaseModel):
    nome: str | None = Field(default=None, max_length=120)
    papeis: PAPEIS | None = None
    ativo: bool | None = None


@router.patch("/utilizadores/{uid}")
def atualizar(uid: int, body: AlteracaoUtilizador, conn: Conn, u: User) -> dict[str, int]:
    usr.atualizar(conn, utilizador_id=uid, autor=u, nome=body.nome, papeis=body.papeis, ativo=body.ativo)
    return {"id": uid}
