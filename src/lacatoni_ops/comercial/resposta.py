"""Registo da resposta do cliente (PE-113): trabalha sem LLM; a interpretação automática, se
existir, só preenche os mesmos campos. Nunca há aprovação parcial (D13)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

import psycopg

from lacatoni_ops.platform.authz import Acao, Utilizador, exigir, exigir_dono

from .clientes import contacto_pode_aprovar
from .diff import Diff
from .eventos import emitir_evento
from .repo import diff_versoes
from .servico import (
    Conflito,
    Decisao,
    _bloquear_proposta,
    decidir_versao,
    pedir_alteracao,
)


class VersaoNaoResolvida(Conflito):
    """C01: a resposta não se liga a nenhuma versão conhecida: o comercial decide a exceção."""


class TipoResposta(StrEnum):
    APROVACAO = "aprovacao"
    ALTERACAO = "alteracao"      # inclui "só com as camisolas" (C03)
    DUVIDA = "duvida"


@dataclass(frozen=True)
class RespostaCliente:
    tipo: TipoResposta
    evidencia: str                          # email (id/trecho) ou nota do comercial
    in_reply_to: str | None = None
    references: Sequence[str] = ()
    versao_id: int | None = None            # decisão manual: o comercial indica a versão
    remetente_email: str | None = None
    justificacao: str | None = None         # obrigatória se o remetente não "pode aprovar"
    com_alteracoes: bool = False            # "ok, mas mude o 10 para 12" (C02): não é aprovação
    interpretacao_id: int | None = None     # veio de uma sugestão revista por uma pessoa (PE-402)


@dataclass(frozen=True)
class ResultadoResposta:
    versao_id: int
    tipo: TipoResposta                      # o que ficou efetivamente registado
    nova_versao_id: int | None = None


def resolver_versao(conn: psycopg.Connection, proposta_id: int, in_reply_to: str | None,
                    references: Sequence[str] = ()) -> int | None:
    """Versão cujo email de envio é o citado: primeiro `In-Reply-To`, depois `References` do mais
    recente para o mais antigo. O token do assunto não chega: só identifica a proposta."""
    for mid in [m for m in (in_reply_to, *reversed(list(references))) if m]:
        row = conn.execute("SELECT id FROM proposta_versao WHERE proposta_id = %s AND email_envio_id = %s",
                           (proposta_id, mid)).fetchone()
        if row:
            return int(row[0])
    return None


def versao_anterior(conn: psycopg.Connection, versao_id: int) -> int | None:
    row = conn.execute(
        "SELECT a.id FROM proposta_versao v JOIN proposta_versao a"
        " ON a.proposta_id = v.proposta_id AND a.n < v.n"
        # uma alteração abandonada não conta como "anterior" das versões que vieram depois dela
        " AND (a.desistida_em IS NULL OR v.desistida_em IS NOT NULL)"
        " WHERE v.id = %s ORDER BY a.n DESC LIMIT 1", (versao_id,)).fetchone()
    return int(row[0]) if row else None


def diff_para_decisao(conn: psycopg.Connection, versao_id: int) -> Diff | None:
    """Diferenças da versão face à anterior, para quem decide. A v1 não tem anterior.
    Não vê maquetes (são do módulo `design`): a app usa `design.diff_para_decisao`."""
    anterior = versao_anterior(conn, versao_id)
    return diff_versoes(conn, anterior, versao_id) if anterior is not None else None


def registar_resposta(conn: psycopg.Connection, *, proposta_id: int, resposta: RespostaCliente,
                      autor: Utilizador) -> ResultadoResposta:
    exigir(autor, Acao.EDITAR_PROPOSTA)
    evidencia = resposta.evidencia.strip()
    if not evidencia:
        raise ValueError("evidência obrigatória (email ou nota)")
    with conn.transaction():
        dono, _ = _bloquear_proposta(conn, proposta_id)
        exigir_dono(autor, dono)
        versao_id = resposta.versao_id or resolver_versao(
            conn, proposta_id, resposta.in_reply_to, resposta.references)
        if versao_id is None:
            raise VersaoNaoResolvida("a resposta não se liga a nenhuma versão: decisão manual do comercial")
        row = conn.execute("SELECT proposta_id FROM proposta_versao WHERE id = %s", (versao_id,)).fetchone()
        if row is None or row[0] != proposta_id:
            raise VersaoNaoResolvida(f"versão {versao_id} não pertence à proposta {proposta_id}")
        tipo = resposta.tipo
        if tipo == TipoResposta.APROVACAO and resposta.com_alteracoes:
            tipo = TipoResposta.ALTERACAO
        justificacao = (resposta.justificacao or "").strip()
        if tipo == TipoResposta.APROVACAO and resposta.remetente_email:
            cliente = conn.execute("SELECT cliente_id FROM proposta WHERE id = %s", (proposta_id,)).fetchone()
            if cliente and not contacto_pode_aprovar(conn, int(cliente[0]), resposta.remetente_email) \
                    and not justificacao:
                raise ValueError("o remetente não pode aprovar: justificação obrigatória")
        completa = evidencia + (f"\n[justificação: {justificacao}]" if justificacao else "")
        nova: int | None = None
        if tipo == TipoResposta.APROVACAO:
            decidir_versao(conn, versao_id=versao_id, decisao=Decisao.APROVAR, autor=autor, evidencia=completa)
        elif tipo == TipoResposta.ALTERACAO:
            nova = pedir_alteracao(conn, versao_id=versao_id, autor=autor, evidencia=completa,
                                   origem="LLM" if resposta.interpretacao_id else "MANUAL",
                                   interpretacao_id=resposta.interpretacao_id)
        emitir_evento(
            conn, tipo="duvida_registada" if tipo == TipoResposta.DUVIDA else "resposta_registada",
            chave=f"{versao_id}:{tipo.value}:{evidencia[:60]}", proposta_id=proposta_id,
            versao_id=versao_id, autor=autor.id,
            dados={"tipo": tipo.value, "remetente": resposta.remetente_email,
                   "justificacao": justificacao or None, "nova_versao_id": nova,
                   "interpretacao_id": resposta.interpretacao_id})
        return ResultadoResposta(versao_id, tipo, nova)
