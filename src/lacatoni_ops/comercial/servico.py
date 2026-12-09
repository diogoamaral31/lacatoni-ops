"""Casos de uso do módulo comercial (PE-103/104). Cada operação é uma só transação: o facto, a
validação da transição e o evento confirmam-se (ou desfazem-se) juntos."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from zoneinfo import ZoneInfo

import psycopg

from lacatoni_ops.catalogo import aa_da_aprovacao
from lacatoni_ops.platform.authz import (
    Acao,
    Utilizador,
    exigir,
    exigir_dono,
)

from .estados import (
    EstadoProposta,
    EstadoVersao,
    FactosExternos,
    TransicaoInvalida,
    estado_proposta,
    validar_transicao_proposta,
    validar_transicao_versao,
)
from .eventos import emitir_evento
from .personalizacoes import validar_personalizacoes
from .repo import carregar_factos, carregar_snapshot

LISBOA = ZoneInfo("Europe/Lisbon")


class ErroComercial(Exception):
    pass


class Conflito(ErroComercial):
    """A operação já não é possível porque o estado mudou (ou outra decisão ganhou)."""


class ExcecaoAprovacao(Conflito):
    """C01: decisão sobre uma versão que já não é a pendente. O comercial decide a exceção."""


class Decisao(StrEnum):
    APROVAR = "aprovar"
    NAO_APROVAR = "nao_aprovar"


@dataclass(frozen=True)
class PropostaRef:
    id: int
    numero: str


def estado_proposta_db(
    conn: psycopg.Connection, proposta_id: int, externos: FactosExternos | None = None
) -> EstadoProposta:
    return estado_proposta(carregar_factos(conn, proposta_id, externos))


def _bloquear_proposta(conn: psycopg.Connection, proposta_id: int) -> tuple[int, bool]:
    """Lock por proposta (C16): serializa decisões. Devolve (comercial_id, cancelada)."""
    row = conn.execute("SELECT comercial_id, cancelada_em IS NOT NULL FROM proposta"
                       " WHERE id = %s FOR UPDATE", (proposta_id,)).fetchone()
    if row is None:
        raise LookupError(f"proposta {proposta_id} não existe")
    return int(row[0]), bool(row[1])


def _versao(conn: psycopg.Connection, versao_id: int) -> tuple[int, int, EstadoVersao]:
    """Devolve (proposta_id, n, estado) sem bloquear."""
    row = conn.execute("SELECT proposta_id, n, estado FROM proposta_versao WHERE id = %s",
                       (versao_id,)).fetchone()
    if row is None:
        raise LookupError(f"versão {versao_id} não existe")
    return int(row[0]), int(row[1]), EstadoVersao(row[2])


def _transitar(conn: psycopg.Connection, proposta_id: int, antes: EstadoProposta) -> EstadoProposta:
    depois = estado_proposta_db(conn, proposta_id)
    if depois != antes:
        validar_transicao_proposta(antes, depois)
    return depois


def criar_proposta(
    conn: psycopg.Connection, *, cliente_id: int, comercial: Utilizador,
    agora: datetime | None = None,
) -> PropostaRef:
    exigir(comercial, Acao.CRIAR_PROPOSTA)
    ano = (agora or datetime.now(LISBOA)).astimezone(LISBOA).year
    with conn.transaction():
        numero = conn.execute("SELECT proximo_numero_proposta(%s)", (ano,)).fetchone()
        row = conn.execute(
            "INSERT INTO proposta (numero, cliente_id, comercial_id) VALUES (%s, %s, %s)"
            " RETURNING id", (numero[0] if numero else None, cliente_id, comercial.id)).fetchone()
        if row is None or numero is None:
            raise RuntimeError("falha ao criar proposta")
        pid = int(row[0])
        emitir_evento(conn, tipo="proposta_criada", chave=str(pid), proposta_id=pid,
                      para=EstadoProposta.EM_PREPARACAO, autor=comercial.id)
        return PropostaRef(pid, str(numero[0]))


def criar_versao(
    conn: psycopg.Connection, *, proposta_id: int, autor: Utilizador,
    origem: str = "MANUAL", interpretacao_id: int | None = None,
) -> int:
    """Abre o rascunho N+1, copiando as linhas da versão anterior (mesmas `linha_key`)."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    with conn.transaction():
        dono, cancelada = _bloquear_proposta(conn, proposta_id)
        exigir_dono(autor, dono)
        if cancelada:
            raise Conflito("proposta cancelada")
        antes = estado_proposta_db(conn, proposta_id)
        aberta = conn.execute("SELECT n FROM proposta_versao WHERE proposta_id = %s"
                              " AND estado IN ('rascunho', 'pendente')", (proposta_id,)).fetchone()
        if aberta:
            raise Conflito(f"a versão {aberta[0]} ainda está aberta")
        anterior = conn.execute("SELECT id, n FROM proposta_versao WHERE proposta_id = %s"
                                " ORDER BY n DESC LIMIT 1", (proposta_id,)).fetchone()
        n = (anterior[1] + 1) if anterior else 1
        row = conn.execute(
            "INSERT INTO proposta_versao (proposta_id, n, origem, interpretacao_id)"
            " VALUES (%s, %s, %s, %s) RETURNING id", (proposta_id, n, origem, interpretacao_id)
        ).fetchone()
        if row is None:
            raise RuntimeError("falha ao criar versão")
        vid = int(row[0])
        if anterior:
            _copiar_linhas(conn, int(anterior[0]), vid)
        conn.execute("UPDATE proposta SET versao_vigente_id = %s WHERE id = %s", (vid, proposta_id))
        emitir_evento(conn, tipo="versao_criada", chave=str(vid), proposta_id=proposta_id,
                      versao_id=vid, para=EstadoVersao.RASCUNHO, autor=autor.id, dados={"n": n})
        _transitar(conn, proposta_id, antes)
        return vid


def _copiar_linhas(conn: psycopg.Connection, origem: int, destino: int) -> None:
    conn.execute(
        "INSERT INTO proposta_linha (versao_id, linha_key, ordem, sku_id, pedido_artigo_id, cor,"
        " tamanho, qtd, preco_unit, preco_tabela_id, preco_tabela_valor, preco_editado_por,"
        " preco_aprovado_por)"
        " SELECT %s, linha_key, ordem, sku_id, pedido_artigo_id, cor, tamanho, qtd, preco_unit,"
        " preco_tabela_id, preco_tabela_valor, preco_editado_por, preco_aprovado_por FROM proposta_linha WHERE versao_id = %s",
        (destino, origem))
    conn.execute(
        "INSERT INTO personalizacao (linha_id, ordem, codigo, valor)"
        " SELECT n.id, p.ordem, p.codigo, p.valor FROM personalizacao p"
        " JOIN proposta_linha o ON o.id = p.linha_id AND o.versao_id = %s"
        " JOIN proposta_linha n ON n.versao_id = %s AND n.linha_key = o.linha_key",
        (origem, destino))


def enviar_versao(
    conn: psycopg.Connection, *, versao_id: int, autor: Utilizador, email_envio_id: str
) -> None:
    """rascunho -> pendente. Grava o `internetMessageId` do envio (sem ele o C01 não se resolve)."""
    exigir(autor, Acao.ENVIAR_VERSAO)
    if not email_envio_id.strip():
        raise ValueError("email_envio_id obrigatório")
    with conn.transaction():
        pid, n, _ = _versao(conn, versao_id)
        dono, cancelada = _bloquear_proposta(conn, pid)
        exigir_dono(autor, dono)
        if cancelada:
            raise Conflito("proposta cancelada")
        _, _, estado = _versao(conn, versao_id)
        if estado != EstadoVersao.RASCUNHO:
            raise Conflito(f"a versão está {estado}, não rascunho")
        if not conn.execute("SELECT 1 FROM proposta_linha WHERE versao_id = %s LIMIT 1",
                            (versao_id,)).fetchone():
            raise Conflito("versão sem linhas não se envia")
        rel = validar_personalizacoes(carregar_snapshot(conn, versao_id).values())
        if rel.bloqueia_envio:
            raise Conflito("personalizações divergentes das quantidades (C09): "
                           + "; ".join(str(d) for d in rel.divergencias))
        antes = estado_proposta_db(conn, pid)
        validar_transicao_versao(EstadoVersao.RASCUNHO, EstadoVersao.PENDENTE)
        conn.execute(
            "UPDATE proposta_versao SET estado = 'pendente', enviada_por = %s, enviada_em = now(),"
            " email_envio_id = %s WHERE id = %s", (autor.id, email_envio_id, versao_id))
        emitir_evento(conn, tipo="versao_enviada", chave=str(versao_id), proposta_id=pid,
                      versao_id=versao_id, de="rascunho", para="pendente", autor=autor.id,
                      dados={"n": n, "email_envio_id": email_envio_id})
        _transitar(conn, pid, antes)


def decidir_versao(
    conn: psycopg.Connection, *, versao_id: int, decisao: Decisao, autor: Utilizador,
    evidencia: str, agora: datetime | None = None,
) -> None:
    """pendente -> aprovada | nao_aprovada. Sem aprovação parcial (D13). Com lock por proposta:
    de duas decisões simultâneas uma ganha e a outra recebe `Conflito`."""
    exigir(autor, Acao.DECIDIR_VERSAO)
    if not evidencia.strip():
        raise ValueError("evidência obrigatória (email ou nota)")
    with conn.transaction():
        pid, n, _ = _versao(conn, versao_id)
        dono, _ = _bloquear_proposta(conn, pid)
        exigir_dono(autor, dono)
        _, _, estado = _versao(conn, versao_id)  # relido já com o lock
        if estado != EstadoVersao.PENDENTE:
            raise ExcecaoAprovacao(
                f"versão {n} está {estado}: já não é a pendente; decisão manual do comercial")
        antes = estado_proposta_db(conn, pid)
        novo = EstadoVersao.APROVADA if decisao == Decisao.APROVAR else EstadoVersao.NAO_APROVADA
        validar_transicao_versao(EstadoVersao.PENDENTE, novo)
        if novo == EstadoVersao.APROVADA:
            # C04: a anterior só é substituída agora. Primeiro ela, por causa do índice parcial.
            anterior = conn.execute(
                "UPDATE proposta_versao SET estado = 'substituida' WHERE proposta_id = %s"
                " AND estado = 'aprovada' RETURNING id", (pid,)).fetchone()
            if anterior:
                emitir_evento(conn, tipo="versao_substituida", chave=str(anterior[0]),
                              proposta_id=pid, versao_id=int(anterior[0]), de="aprovada",
                              para="substituida", autor=autor.id, dados={"por": versao_id})
        conn.execute(
            "UPDATE proposta_versao SET estado = %s, decidida_por = %s, decidida_em = now(),"
            " evidencia = %s, aa = %s WHERE id = %s",
            (novo.value, autor.id, evidencia.strip(),
             aa_da_aprovacao(agora or datetime.now(ZoneInfo("UTC"))) if novo == EstadoVersao.APROVADA else None,
             versao_id))
        if novo == EstadoVersao.APROVADA:
            conn.execute("UPDATE proposta SET versao_aprovada_id = %s WHERE id = %s",
                         (versao_id, pid))
        emitir_evento(conn, tipo="versao_decidida", chave=str(versao_id), proposta_id=pid,
                      versao_id=versao_id, de="pendente", para=novo.value, autor=autor.id,
                      dados={"n": n})
        _transitar(conn, pid, antes)


def pedir_alteracao(
    conn: psycopg.Connection, *, versao_id: int, autor: Utilizador, evidencia: str
) -> int:
    """O cliente pede alterações (C02): N fica `nao_aprovada` e abre-se a N+1 (cópia de N)."""
    with conn.transaction():
        pid, _, _ = _versao(conn, versao_id)
        decidir_versao(conn, versao_id=versao_id, decisao=Decisao.NAO_APROVAR, autor=autor,
                       evidencia=evidencia)
        return criar_versao(conn, proposta_id=pid, autor=autor)


def cancelar_proposta(
    conn: psycopg.Connection, *, proposta_id: int, motivo: str, autor: Utilizador,
    externos: FactosExternos | None = None,
) -> None:
    """Estado `cancelada`, com motivo obrigatório (C23). Em produção já não se cancela aqui."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    if not motivo.strip():
        raise ValueError("motivo obrigatório")
    with conn.transaction():
        dono, cancelada = _bloquear_proposta(conn, proposta_id)
        exigir_dono(autor, dono)
        if cancelada:
            raise Conflito("proposta já cancelada")
        antes = estado_proposta_db(conn, proposta_id, externos)
        validar_transicao_proposta(antes, EstadoProposta.CANCELADA)
        conn.execute("UPDATE proposta SET cancelada_em = now(), motivo_cancelamento = %s"
                     " WHERE id = %s", (motivo.strip(), proposta_id))
        emitir_evento(conn, tipo="proposta_cancelada", chave=str(proposta_id),
                      proposta_id=proposta_id, de=antes, para=EstadoProposta.CANCELADA,
                      autor=autor.id, dados={"motivo": motivo.strip()})
        # TODO(PE-201): cancelar os sage_comando PENDENTE (politica_comando_em_voo).


__all__ = ["Conflito", "Decisao", "ErroComercial", "ExcecaoAprovacao", "PropostaRef",
           "TransicaoInvalida", "cancelar_proposta", "criar_proposta", "criar_versao",
           "decidir_versao", "enviar_versao", "estado_proposta_db", "pedir_alteracao"]
