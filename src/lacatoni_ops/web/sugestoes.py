"""Rotas da revisão de sugestões (PE-401 a PE-404). Finas: as regras estão em `interpretacao.revisao`.
Com a flag `llm.assistido` desligada respondem como se não existissem."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter
from pydantic import BaseModel, Field

from lacatoni_ops import comunicacao as cm
from lacatoni_ops import interpretacao as inter
from lacatoni_ops.platform.authz import Utilizador

from .bridge import com_sage
from .comum import Conn, User, canal_cliente, diff_json, proposta_ou_404

router = APIRouter(prefix="/api")
TEXTO = Annotated[str, Field(max_length=8000)]


class Item(BaseModel):
    acao: Literal["aceitar", "editar", "rejeitar"]
    cor: str | None = Field(default=None, max_length=8)
    tamanho: str | None = Field(default=None, max_length=8)
    quantidade: Annotated[int, Field(ge=1, le=100_000)] | None = None
    valor: str | None = Field(default=None, max_length=60)
    sku_codigo: str | None = Field(default=None, max_length=15)


class Decisoes(BaseModel):
    operacoes: Annotated[list[Item], Field(max_length=200)]
    personalizacoes: Annotated[list[Item], Field(max_length=1000)] = []
    revisao: str = Field(max_length=64)
    problemas_vistos: bool = False

    def dominio(self) -> inter.Decisoes:
        return inter.Decisoes([inter.DecisaoItem(**i.model_dump()) for i in self.operacoes],
                              [inter.DecisaoItem(**i.model_dump()) for i in self.personalizacoes])


class Rejeicao(BaseModel):
    tipo_erro: str = Field(max_length=40)
    motivo: str = Field(default="", max_length=1000)


class Erro(BaseModel):
    descricao: str = Field(max_length=1000)


class Corpo(BaseModel):
    corpo: TEXTO


class RespostaCliente(Corpo):
    para: str = Field(max_length=320)
    confirmados: Annotated[list[Annotated[str, Field(max_length=40)]], Field(max_length=200)] = []


@contextmanager
def _na_proposta(conn: psycopg.Connection, sid: int, u: Utilizador) -> Iterator[None]:
    """A decisão, a encomenda de produção e os comandos do Sage juntos. A marca de obsoleta fica, mesmo que se desfaça."""
    try:
        with com_sage(conn, inter.proposta_da_sugestao(conn, sid, u)):
            yield
    except inter.SugestaoObsoleta:
        inter.marcar_obsoleta(conn, sid)
        raise


@router.get("/sugestoes")
def listar(conn: Conn, u: User) -> list[dict[str, Any]]:
    return [asdict(i) for i in inter.listar_sugestoes(conn, u)]


@router.get("/propostas/{pid}/sugestoes")
def da_proposta(pid: int, conn: Conn, u: User) -> list[dict[str, Any]]:
    proposta_ou_404(conn, u, pid)
    return [asdict(i) for i in inter.sugestoes_da_proposta(conn, pid, u)]


@router.get("/sugestoes/{sid}")
def abrir(sid: int, conn: Conn, u: User) -> dict[str, Any]:
    return asdict(inter.abrir_sugestao(conn, sid, u))


@router.post("/sugestoes/{sid}/pre-visualizar")
def pre_visualizar(sid: int, body: Decisoes, conn: Conn, u: User) -> dict[str, Any]:
    r = inter.pre_visualizar_sugestao(conn, interpretacao_id=sid, autor=u, decisoes=body.dominio(), revisao=body.revisao)
    return {"diff": diff_json(conn, r.diff), "problemas": r.problemas, "avisos": r.avisos}


@router.post("/sugestoes/{sid}/aplicar")
def aplicar(sid: int, body: Decisoes, conn: Conn, u: User) -> dict[str, Any]:
    with _na_proposta(conn, sid, u):
        r = inter.aplicar_sugestao(conn, interpretacao_id=sid, autor=u, decisoes=body.dominio(), revisao=body.revisao,
                                   problemas_vistos=body.problemas_vistos)
    return {"versao_id": r.versao_id, "avisos": r.avisos}


@router.post("/sugestoes/{sid}/aprovar")
def aprovar(sid: int, conn: Conn, u: User) -> dict[str, int]:
    with _na_proposta(conn, sid, u):
        return {"versao_id": inter.aprovar_sugestao(conn, interpretacao_id=sid, autor=u)}


@router.post("/sugestoes/{sid}/duvida")
def duvida(sid: int, conn: Conn, u: User) -> dict[str, str]:
    inter.fechar_sugestao(conn, interpretacao_id=sid, autor=u, acao="duvida")
    return {"estado": "aceite"}


@router.post("/sugestoes/{sid}/sem-acao")
def sem_acao(sid: int, conn: Conn, u: User) -> dict[str, str]:
    inter.fechar_sugestao(conn, interpretacao_id=sid, autor=u, acao="sem_acao")
    return {"estado": "aceite"}


@router.post("/sugestoes/{sid}/rejeitar")
def rejeitar(sid: int, body: Rejeicao, conn: Conn, u: User) -> dict[str, str]:
    inter.rejeitar_sugestao(conn, interpretacao_id=sid, autor=u, tipo_erro=body.tipo_erro, motivo=body.motivo)
    return {"estado": "rejeitada"}


@router.post("/sugestoes/{sid}/erro", status_code=201)
def erro(sid: int, body: Erro, conn: Conn, u: User) -> dict[str, str]:
    inter.registar_erro_escapado(conn, interpretacao_id=sid, autor=u, descricao=body.descricao)
    return {"estado": "registado"}


@router.post("/sugestoes/{sid}/resposta/verificar")
def verificar(sid: int, body: Corpo, conn: Conn, u: User) -> dict[str, list[str]]:
    return {"por_confirmar": inter.valores_por_confirmar(conn, interpretacao_id=sid, autor=u, corpo=body.corpo)}


@router.post("/sugestoes/{sid}/resposta")
def responder(sid: int, body: RespostaCliente, conn: Conn, u: User) -> dict[str, str]:
    def enviar(chave: str, para: str, assunto: str, corpo: str, em_resposta_a: str) -> str:
        try:
            return canal_cliente().enviar(cm.MensagemSaida(chave, para, assunto, corpo, in_reply_to=em_resposta_a))
        except cm.CanalIndisponivel as e:
            raise cm.EnvioFalhou(str(e)) from e

    return {"message_id": inter.responder_ao_cliente(
        conn, interpretacao_id=sid, autor=u, para=body.para, corpo=body.corpo, enviar=enviar, confirmados=body.confirmados)}
