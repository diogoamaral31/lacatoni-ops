"""Experimentar o LLM no ecrã, só em desenvolvimento: um email inventado entra por uma caixa própria, segue a
ingestão a sério e vai ao Gemini. Em produção, ou sem chave, estas rotas respondem como se não existissem."""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import psycopg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from lacatoni_ops import comercial as com
from lacatoni_ops import ingestao as ing
from lacatoni_ops import interpretacao as inter
from lacatoni_ops.platform.authz import Acao, exigir, exigir_dono
from lacatoni_ops.platform.segredos import SegredoEmFalta, em_producao, ler_segredo
from lacatoni_ops.platform.storage import armazem_do_ambiente

from .comum import Conn, User, proposta_ou_404

router = APIRouter(prefix="/api/experiencia")
CAIXA = "experiencias@lacatoni.local"
QUOTA = Path("golden/quota-gemini.json")        # a mesma conta do comando `interpretacao.gravar`
GRATIS = inter.PrecoModelo(Decimal(0), Decimal(0))
MOTIVOS = {"QuotaDiariaEsgotada": "a quota gratuita de hoje acabou: há mais amanhã, por volta das 8h",
           "FornecedorIndisponivel": "a Google não respondeu a tempo: tentar daqui a um minuto",
           "ErroDoFornecedor": "a Google recusou o pedido: confirmar a chave (o código do erro está nos registos da app)"}


def disponivel() -> bool:
    try:
        return not em_producao() and bool(ler_segredo("LACATONI_LLM_API_KEY"))
    except SegredoEmFalta:
        return False


@lru_cache(maxsize=1)
def interpretador() -> inter.InterpretadorMensagens:
    return inter.gemini_do_ambiente(ficheiro_quota=QUOTA)     # um só, para os limites por minuto valerem para todos


class _UmEmail:
    def __init__(self, mime: bytes) -> None:
        self._mime = mime

    def ler(self, caixa: str, pasta: str, cursor: str | None) -> ing.Lote:
        return ing.Lote((ing.MensagemBruta(self._mime),), "experiencia")


class Experiencia(BaseModel):
    proposta_id: int
    texto: str = Field(min_length=1, max_length=8000)
    inventado: Literal[True]


def _receber(conn: psycopg.Connection, pid: int, numero: str, texto: str) -> int:
    """O email como se o cliente tivesse respondido à última versão. Devolve o id da mensagem."""
    row = conn.execute("SELECT cliente_id, (SELECT email_envio_id FROM proposta_versao v WHERE v.proposta_id = p.id"
                       " AND email_envio_id IS NOT NULL ORDER BY n DESC LIMIT 1) FROM proposta p WHERE id = %s", (pid,)).fetchone()
    contactos = com.contactos_do_cliente(conn, int(row[0])) if row else []
    if row is None or not contactos:
        raise com.Conflito("o cliente desta proposta não tem contactos: escolher outra")
    caixa = conn.execute("SELECT id FROM caixa_email WHERE endereco = %s", (CAIXA,)).fetchone()
    caixa_id = int(caixa[0]) if caixa else ing.adicionar_caixa(conn, endereco=CAIXA, tipo="PARTILHADA", pastas=("INBOX",))
    mid = f"<experiencia-{uuid4().hex}@exemplo>"
    ing.ingerir_caixa(conn, caixa_id, armazem=armazem_do_ambiente(), fonte=_UmEmail(ing.email_falso(
        mid=mid, de=contactos[0][2], para=CAIXA, assunto=f"Re: [{numero}] Proposta", corpo=texto, in_reply_to=row[1])))
    lida = conn.execute("SELECT id FROM mensagem WHERE internet_message_id = %s AND proposta_id = %s AND estado = 'associada'",
                        (mid, pid)).fetchone()
    if lida is None:
        raise com.Conflito("o email não ficou associado a esta proposta: enviar primeiro a versão ao cliente")
    return int(lida[0])


@router.post("", status_code=201)
def experimentar(body: Experiencia, conn: Conn, u: User) -> dict[str, Any]:
    if not disponivel() or not inter.assistido_ligado(conn):
        raise HTTPException(404, "não encontrado")
    exigir(u, Acao.EDITAR_PROPOSTA)
    pid, numero, _, dono = proposta_ou_404(conn, u, body.proposta_id)
    exigir_dono(u, dono)
    r = inter.interpretar_ingerida(conn, mensagem_id=_receber(conn, pid, numero, body.texto), interpretador=interpretador(),
                                   armazem=armazem_do_ambiente(), preco=GRATIS)
    if r is None:
        raise com.Conflito("esta mensagem não vai ao LLM")
    erro = MOTIVOS.get(r.motivo.removeprefix("fornecedor: "), r.motivo)
    return {"sugestao_id": r.id if r.estado == "pendente" else None, "motivo": "" if r.estado == "pendente" else erro}
