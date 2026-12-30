"""Rotas de utilizadores e papéis (PE-008)."""
from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from lacatoni_ops import comunicacao as cm
from lacatoni_ops.platform import acesso
from lacatoni_ops.platform import utilizadores as usr
from lacatoni_ops.platform.authz import Acao, exigir

from .comum import Conn, User, canal_cliente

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
def criar(body: NovoUtilizador, conn: Conn, u: User) -> dict[str, int | str]:
    """Devolve também o link (uso único) com que a pessoa define a palavra-passe."""
    uid = usr.criar(conn, email=body.email, nome=body.nome, papeis=body.papeis, autor=u)
    return {"id": uid, "convite": acesso.criar_convite(conn, utilizador_id=uid, autor=u)}


@router.post("/utilizadores/{uid}/convite")
def convite(uid: int, conn: Conn, u: User) -> dict[str, str]:
    return {"convite": acesso.criar_convite(conn, utilizador_id=uid, autor=u)}


@router.post("/utilizadores/{uid}/convite/email")
def convite_por_email(uid: int, conn: Conn, u: User) -> dict[str, str]:
    """O link segue para a caixa da pessoa; quem o pede não o vê."""
    exigir(u, Acao.GERIR_UTILIZADORES)
    return {"enviado_para": cm.enviar_convite(conn, utilizador_id=uid, autor=u, canal=canal_cliente())}


@router.post("/utilizadores/{uid}/repor-2fa", status_code=204)
def repor_2fa(uid: int, conn: Conn, u: User) -> None:
    acesso.repor_segundo_fator(conn, utilizador_id=uid, autor=u)


class AlteracaoUtilizador(BaseModel):
    nome: str | None = Field(default=None, max_length=120)
    papeis: PAPEIS | None = None
    ativo: bool | None = None


@router.patch("/utilizadores/{uid}")
def atualizar(uid: int, body: AlteracaoUtilizador, conn: Conn, u: User) -> dict[str, int]:
    usr.atualizar(conn, utilizador_id=uid, autor=u, nome=body.nome, papeis=body.papeis, ativo=body.ativo)
    return {"id": uid}
