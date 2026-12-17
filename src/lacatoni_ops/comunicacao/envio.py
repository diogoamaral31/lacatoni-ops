"""Envio da versão ao cliente (PE-112): pré-visualização, confirmação humana e envio idempotente.

Passos, com a ordem a proteger duas coisas: o email não sai duas vezes, e a versão só passa a
`pendente` depois de o envio estar confirmado pelo canal.

1. `preparar_envio`: gera o PDF, guarda-o (o hash identifica o que se envia) e mostra a pré-visualização.
2. `confirmar_envio` (ação humana): reconfirma que a versão não mudou; chama o canal **fora** de
   qualquer transação, com chave de idempotência; só então marca a versão `pendente` e grava o
   `email_envio_id`. Se o canal falha, nada muda; se a base falha depois do canal, repetir não
   reenvia (a chave devolve o mesmo `internetMessageId`)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime

import psycopg

from lacatoni_ops.comercial import (
    Conflito,
    carregar_snapshot,
    contactos_do_cliente,
    emitir_evento,
    tipo_versao,
)
from lacatoni_ops.comercial import EstadoVersao as EV
from lacatoni_ops.design import (
    MaquetePendente,
    enviar_versao_com_maquetes,
    maquetes_vigentes,
    sem_maquete,
)
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir, exigir_dono
from lacatoni_ops.platform.storage import ArmazemObjetos

from .pdf import DadosPdf, LinhaPdf, MaquetePdf, gerar_pdf
from .portas import AnexoSaida, CanalCliente, CanalIndisponivel, MensagemSaida


class EnvioFalhou(Exception):
    """O canal não enviou. A versão continua em rascunho e pode repetir-se a confirmação."""


@dataclass(frozen=True)
class PreVisualizacaoEnvio:
    envio_id: int
    para: str
    assunto: str
    corpo: str
    pdf_hash: str
    maquetes: int


@dataclass(frozen=True)
class ResultadoEnvio:
    envio_id: int
    message_id: str
    ja_enviado: bool = False


def assunto_da(numero: str, n: int) -> str:
    """O token `LAC-P-…` no assunto identifica a proposta nas respostas (a versão resolve-se por
    `In-Reply-To`, não pelo assunto)."""
    return f"[{numero}] Proposta {numero} · versão {n}"


def _chave(hash_: str) -> str:
    return f"{hash_[:2]}/{hash_}"


def _contexto(conn: psycopg.Connection, versao_id: int) -> tuple[int, int, str, str, int, str]:
    row = conn.execute(
        "SELECT p.id, v.n, p.numero, c.nome, p.cliente_id, v.estado FROM proposta_versao v JOIN proposta p"
        " ON p.id = v.proposta_id JOIN cliente c ON c.id = p.cliente_id WHERE v.id = %s", (versao_id,)).fetchone()
    if row is None:
        raise LookupError(f"versão {versao_id} não existe")
    return int(row[0]), int(row[1]), str(row[2]), str(row[3]), int(row[4]), str(row[5])


def _exigir_viva(conn: psycopg.Connection, proposta_id: int) -> None:
    """Nada sai para o cliente numa proposta cancelada. Bloqueia-a: um cancelamento em simultâneo ou já
    se vê aqui, ou espera que o envio fique marcado."""
    row = conn.execute("SELECT cancelada_em IS NOT NULL FROM proposta WHERE id = %s FOR UPDATE",
                       (proposta_id,)).fetchone()
    if row is None or row[0]:
        raise Conflito("proposta cancelada: não se envia nada ao cliente")


def _linhas_pdf(conn: psycopg.Connection, versao_id: int) -> tuple[LinhaPdf, ...]:
    pers: dict[int, list[str]] = {}
    for lid, cod, val in conn.execute(
            "SELECT p.linha_id, p.codigo, p.valor FROM personalizacao p JOIN proposta_linha l ON l.id = p.linha_id"
            " WHERE l.versao_id = %s ORDER BY p.linha_id, p.ordem", (versao_id,)):
        pers.setdefault(lid, []).append(f"{cod}: {val}")
    return tuple(
        LinhaPdf(str(r[1] or f"Artigo novo: {r[2]}"), str(r[3]), str(r[4]), int(r[5]), r[6], tuple(pers.get(r[0], ())))
        for r in conn.execute(
            "SELECT l.id, s.codigo, pa.descricao, l.cor, l.tamanho, l.qtd, l.preco_unit FROM proposta_linha l"
            " LEFT JOIN sku s ON s.id = l.sku_id LEFT JOIN pedido_artigo pa ON pa.id = l.pedido_artigo_id"
            " WHERE l.versao_id = %s ORDER BY l.ordem, l.id", (versao_id,)))


def _conteudo_hash(conn: psycopg.Connection, versao_id: int) -> str:
    """Identifica o conteúdo da versão e as maquetes vigentes: se mudar, a pré-visualização caducou."""
    snap = carregar_snapshot(conn, versao_id)
    partes = [repr(snap[k]) for k in sorted(snap)] + [m.hash for m in maquetes_vigentes(conn, versao_id)]
    return hashlib.sha256("\n".join(partes).encode()).hexdigest()


def preparar_envio(conn: psycopg.Connection, *, versao_id: int, para: str, autor: Utilizador,
                   armazem: ArmazemObjetos, agora: datetime | None = None) -> PreVisualizacaoEnvio:
    exigir(autor, Acao.ENVIAR_VERSAO)
    para = para.strip().lower()
    with conn.transaction():
        pid, n, numero, cliente, cliente_id, estado = _contexto(conn, versao_id)
        dono = conn.execute("SELECT comercial_id FROM proposta WHERE id = %s", (pid,)).fetchone()
        exigir_dono(autor, int(dono[0]) if dono else -1)
        _exigir_viva(conn, pid)
        if estado != EV.RASCUNHO:
            raise Conflito(f"a versão está {estado}: só se envia um rascunho")
        if not conn.execute("SELECT 1 FROM proposta_linha WHERE versao_id = %s LIMIT 1", (versao_id,)).fetchone():
            raise Conflito("versão sem linhas não se envia")
        if sem_maquete(conn, pid):
            raise MaquetePendente("há artigos novos sem maquete entregue")
        if para not in {c[2] for c in contactos_do_cliente(conn, cliente_id)}:
            raise ValueError(f"{para} não é um contacto ativo de {cliente}")
        maquetes = maquetes_vigentes(conn, versao_id)
        pdf_maq = tuple(MaquetePdf(f"{m.artigo} (maquete {m.n})",
                                   "application/pdf" if armazem.ler(_chave(m.hash)).startswith(b"%PDF") else
                                   "image/jpeg" if armazem.ler(_chave(m.hash)).startswith(b"\xff\xd8") else "image/png",
                                   armazem.ler(_chave(m.hash))) for m in maquetes)
        pdf = gerar_pdf(DadosPdf(numero, cliente, n, tipo_versao(n, EV.RASCUNHO).value,
                                 agora or datetime.now(UTC), _linhas_pdf(conn, versao_id), pdf_maq))
        obj = armazem.guardar(pdf, tipo="application/pdf", nome=f"{numero}-v{n}.pdf")
        nome = conn.execute("SELECT nome FROM utilizador WHERE id = %s", (autor.id,)).fetchone()
        corpo = (f"Bom dia,\n\nSegue em anexo a proposta {numero} (versão {n}). Para aprovar ou pedir "
                 f"alterações, basta responder a este email.\n\nObrigado,\n{nome[0] if nome else ''}")
        conn.execute("UPDATE envio_versao SET estado = 'substituido' WHERE versao_id = %s"
                     " AND estado IN ('preparado', 'falhado')", (versao_id,))
        row = conn.execute(
            "INSERT INTO envio_versao (versao_id, para, assunto, corpo, pdf_hash, conteudo_hash, preparado_por)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (versao_id, para, assunto_da(numero, n), corpo, obj.sha256, _conteudo_hash(conn, versao_id),
             autor.id)).fetchone()
        if row is None:
            raise RuntimeError("falha ao preparar o envio")
        return PreVisualizacaoEnvio(int(row[0]), para, assunto_da(numero, n), corpo, obj.sha256, len(maquetes))


def confirmar_envio(conn: psycopg.Connection, *, envio_id: int, autor: Utilizador, armazem: ArmazemObjetos,
                    canal: CanalCliente) -> ResultadoEnvio:
    exigir(autor, Acao.ENVIAR_VERSAO)
    with conn.transaction():
        row = conn.execute(
            "SELECT e.versao_id, e.para, e.assunto, e.corpo, e.pdf_hash, e.conteudo_hash, e.estado, e.message_id,"
            " p.comercial_id FROM envio_versao e JOIN proposta_versao v ON v.id = e.versao_id JOIN proposta p"
            " ON p.id = v.proposta_id WHERE e.id = %s FOR UPDATE OF e", (envio_id,)).fetchone()
        if row is None:
            raise LookupError(f"envio {envio_id} não existe")
        versao_id, para, assunto, corpo, pdf_hash, conteudo_hash, estado, message_id, dono = row
        exigir_dono(autor, int(dono))
        if estado == "enviado":
            return ResultadoEnvio(envio_id, str(message_id), ja_enviado=True)
        if estado == "substituido":
            raise Conflito("esta pré-visualização foi substituída por outra mais recente")
        if estado != "enviado_canal":
            pid = _contexto(conn, versao_id)[0]
            _exigir_viva(conn, pid)
            est_versao = _contexto(conn, versao_id)[5]        # lida já com a proposta bloqueada
            if est_versao != EV.RASCUNHO:
                raise Conflito(f"a versão está {est_versao}: já não se envia")
            if _conteudo_hash(conn, versao_id) != conteudo_hash:
                raise Conflito("a versão mudou desde a pré-visualização: prepara o envio de novo")
            if sem_maquete(conn, pid):
                raise MaquetePendente("há artigos novos sem maquete entregue")
            pdf = armazem.ler(_chave(pdf_hash))
            if hashlib.sha256(pdf).hexdigest() != pdf_hash:
                raise Conflito("o PDF guardado não corresponde ao hash: envio recusado")
            conn.execute("UPDATE envio_versao SET estado = 'a_enviar', tentativas = tentativas + 1,"
                         " confirmado_por = %s, confirmado_em = now(), erro = NULL WHERE id = %s", (autor.id, envio_id))
    if estado != "enviado_canal":
        anexos = [AnexoSaida(f"{assunto.split('] ')[0].strip('[')}.pdf", "application/pdf", pdf)]
        for m in maquetes_vigentes(conn, versao_id):
            conteudo = armazem.ler(_chave(m.hash))
            if conteudo.startswith(b"%PDF"):
                anexos.append(AnexoSaida(m.nome, "application/pdf", conteudo))
        try:   # I/O externo: fora de qualquer transação
            message_id = canal.enviar(MensagemSaida(f"envio:{envio_id}", para, assunto, corpo, anexos=tuple(anexos)))
        except CanalIndisponivel as exc:
            conn.execute("UPDATE envio_versao SET estado = 'falhado', erro = %s WHERE id = %s", (str(exc)[:500], envio_id))
            raise EnvioFalhou(str(exc)) from exc
        conn.execute("UPDATE envio_versao SET estado = 'enviado_canal', message_id = %s WHERE id = %s",
                     (message_id, envio_id))
    with conn.transaction():
        enviar_versao_com_maquetes(conn, versao_id=versao_id, autor=autor, email_envio_id=str(message_id))
        conn.execute("UPDATE envio_versao SET estado = 'enviado' WHERE id = %s", (envio_id,))
        emitir_evento(conn, tipo="email_enviado", chave=str(envio_id), proposta_id=_contexto(conn, versao_id)[0],
                      versao_id=versao_id, autor=autor.id,
                      dados={"message_id": message_id, "para": para, "pdf_hash": pdf_hash})
    return ResultadoEnvio(envio_id, str(message_id))
