"""PE-202: as rotas que a Bridge chama (contracts/bridge.openapi.yaml) e a gestão da sua autorização.

A Bridge entra com o seu token, que só serve aqui; um utilizador com sessão não entra nestas rotas."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from decimal import Decimal
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, model_validator

from lacatoni_ops import producao, sage

from .comum import Conn, User

router = APIRouter(prefix="/bridge/v0")
gestao = APIRouter(prefix="/api/bridge")

Ref = Annotated[str, Field(min_length=1, max_length=60)]
LeaseToken = Annotated[int, Field(ge=1, le=2**62)]


@contextmanager
def com_sage(conn: psycopg.Connection, *propostas: int) -> Iterator[None]:
    """O que muda a proposta, a encomenda de produção e os comandos para o Sage gravam-se juntos, ou nenhum (A1):
    a proposta que entra em produção ganha a encomenda; a que é cancelada suspende-a (ADR-0006)."""
    with conn.transaction():
        yield
        for pid in sorted(set(propostas)):
            producao.lancar(conn, pid)
            sage.sincronizar_comandos(conn, pid)


def _dispositivo(conn: Conn, authorization: Annotated[str, Header()] = "") -> int:
    esquema, _, token = authorization.partition(" ")
    did = sage.autenticar_dispositivo(conn, token.strip()) if esquema.lower() == "bearer" and token.strip() else None
    if did is None:
        raise HTTPException(401, "dispositivo não autorizado", headers={"WWW-Authenticate": "Bearer"})
    return did


Dispositivo = Annotated[int, Depends(_dispositivo)]


class PedidoLease(BaseModel):
    contract_version: str = Field(max_length=40)


class LeaseRef(BaseModel):
    lease_token: LeaseToken


class Erro(BaseModel):
    classe: Literal["transitorio", "definitivo", "resultado_desconhecido"]
    mensagem: str = Field(max_length=2000)


class Resultado(LeaseRef):
    estado: Literal["CONFIRMADO", "FALHADO"]
    referencia: Ref | None = None
    ref_sage: Ref | None = None
    erro: Erro | None = None

    @model_validator(mode="after")
    def _completo(self) -> Resultado:
        if self.estado == "CONFIRMADO" and not (self.referencia and self.ref_sage):
            raise ValueError("CONFIRMADO exige referencia e ref_sage")
        if self.estado == "FALHADO" and self.erro is None:
            raise ValueError("FALHADO exige erro")
        return self


class Item(BaseModel):
    referencia: Ref
    ref_sage: Ref | None = None
    total: Annotated[Decimal, Field(max_digits=14, decimal_places=4, allow_inf_nan=False)] | None = None


class Leitura(BaseModel):
    itens: Annotated[list[Item], Field(max_length=5000)]
    nao_encontrados: Annotated[list[Ref], Field(max_length=5000)] = []


@router.post("/lease", response_model=None)
def lease(body: PedidoLease, conn: Conn, d: Dispositivo) -> Response:
    if body.contract_version != sage.CONTRATO:
        raise HTTPException(409, f"versão de contrato não suportada: a app fala {sage.CONTRATO}")
    cmd = sage.obter_comando(conn)
    return JSONResponse(cmd) if cmd else Response(status_code=204)


@router.post("/comandos/{id}/renovar")
def renovar(id: int, body: LeaseRef, conn: Conn, d: Dispositivo) -> dict[str, int]:
    sage.renovar_lease(conn, id, body.lease_token)
    return {"segundos": int(sage.LEASE.total_seconds())}


@router.post("/comandos/{id}/executando", status_code=204)
def executando(id: int, body: LeaseRef, conn: Conn, d: Dispositivo) -> None:
    sage.marcar_executando(conn, id, body.lease_token)


@router.post("/comandos/{id}/resultado", status_code=204)
def resultado(id: int, body: Resultado, conn: Conn, d: Dispositivo) -> None:
    if body.estado == "FALHADO" and body.erro is not None:
        sage.falhar_comando(conn, id, lease_token=body.lease_token, classe=body.erro.classe,
                            mensagem=body.erro.mensagem)
    else:
        sage.confirmar_comando(conn, id, lease_token=body.lease_token, referencia=body.referencia or "",
                               ref_sage=body.ref_sage or "")


@router.post("/leituras/{tipo}", status_code=204)
def leitura(tipo: Literal["encomendas", "artigos", "clientes"], body: Leitura, conn: Conn, d: Dispositivo) -> None:
    sage.registar_leitura(conn, dispositivo_id=d, tipo=tipo, nao_encontrados=body.nao_encontrados,
                          itens=[sage.ItemLido(i.referencia, i.ref_sage, i.total) for i in body.itens])


@router.post("/heartbeat")
def heartbeat(conn: Conn, d: Dispositivo) -> dict[str, list[dict[str, str]]]:
    return {"ler": sage.heartbeat(conn, d)}


@router.post("/token")
def token(conn: Conn, d: Dispositivo) -> dict[str, str]:
    return {"token": sage.rodar_token(conn, d)}


# ------------------------------------------------------------------ administração
class NovoDispositivo(BaseModel):
    nome: str = Field(min_length=1, max_length=80)


@gestao.get("/dispositivos")
def listar(conn: Conn, u: User) -> list[dict[str, Any]]:
    return [asdict(x) for x in sage.listar_dispositivos(conn, autor=u)]


@gestao.get("/falhados")
def falhados(conn: Conn, u: User) -> list[dict[str, Any]]:
    out = sage.comandos_falhados(conn, autor=u)
    numeros: dict[int, str] = dict(conn.execute("SELECT id, numero FROM proposta WHERE id = ANY(%s)",
                                ([p for f in out for p in f.propostas],)).fetchall())
    return [{**asdict(f), "propostas": [{"id": p, "numero": numeros[p]} for p in f.propostas]} for f in out]


@gestao.post("/comandos/{cid}/repetir", status_code=204)
def repetir(cid: int, conn: Conn, u: User) -> None:
    sage.repetir_comando(conn, cid, autor=u)


@gestao.post("/dispositivos", status_code=201)
def autorizar(body: NovoDispositivo, conn: Conn, u: User) -> dict[str, str]:
    return {"token": sage.criar_dispositivo(conn, nome=body.nome, autor=u)}


@gestao.delete("/dispositivos/{did}", status_code=204)
def revogar(did: int, conn: Conn, u: User) -> None:
    sage.revogar_dispositivo(conn, dispositivo_id=did, autor=u)
