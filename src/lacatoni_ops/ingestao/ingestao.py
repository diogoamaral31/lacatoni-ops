"""PE-301: ingestão de N caixas. Um cursor por caixa e pasta, que só avança com o commit das
mensagens; o original fica imutável no armazém; o `internetMessageId` é único entre caixas."""
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import psycopg

from lacatoni_ops.comercial import sugerir_clientes_por_email
from lacatoni_ops.platform.storage import ArmazemObjetos, ConteudoRecusado

from .autenticacao import autenticar
from .correlacao import correlacionar
from .filtro import motivo_de_filtro
from .fonte import CaixaIndisponivel, CursorExpirado, FonteCorreio, MensagemBruta
from .mime import AnexoLido, MensagemLida, ler_mime

LOG = logging.getLogger("lacatoni.ingestao")
PASTAS = ("INBOX", "SentItems")
PASTA_ENVIADOS = "SentItems"


@dataclass
class ResultadoIngestao:
    novas: int = 0
    repetidas: int = 0
    falhas: dict[int, str] = field(default_factory=dict)      # caixa -> erro


def adicionar_caixa(conn: psycopg.Connection, *, endereco: str, tipo: str, dono_id: int | None = None,
                    pastas: Sequence[str] = PASTAS, sintetica: bool = False) -> int:
    """Acrescentar uma caixa é só configuração. `sintetica`: uma caixa de teste, só com emails inventados (PE-602)."""
    with conn.transaction():
        row = conn.execute("INSERT INTO caixa_email (endereco, tipo, dono_id, sintetica) VALUES (%s, %s, %s, %s)"
                           " RETURNING id", (endereco.strip().lower(), tipo, dono_id, sintetica)).fetchone()
        if row is None:
            raise RuntimeError("sem resultado")
        for pasta in pastas:
            conn.execute("INSERT INTO caixa_pasta (caixa_id, pasta) VALUES (%s, %s)", (row[0], pasta))
        return int(row[0])


def _guardar_objeto(armazem: ArmazemObjetos, conteudo: bytes, tipo: str, nome: str) -> tuple[str | None, str]:
    try:
        return armazem.guardar(conteudo, tipo=tipo, nome=nome).sha256, ""
    except ConteudoRecusado as e:
        return None, str(e)


def _gravar_anexos(conn: psycopg.Connection, mensagem_id: int, anexos: Sequence[AnexoLido],
                   armazem: ArmazemObjetos) -> None:
    for a in anexos:
        sha, aviso = _guardar_objeto(armazem, a.conteudo, a.tipo, a.nome)
        conn.execute("INSERT INTO mensagem_anexo (mensagem_id, nome, tipo, sha256, tamanho, aviso)"
                     " VALUES (%s, %s, %s, %s, %s, %s)", (mensagem_id, a.nome, a.tipo, sha, len(a.conteudo), aviso))


def _gravar(conn: psycopg.Connection, bruta: MensagemBruta, *, pasta_id: int, saida: bool,
            armazem: ArmazemObjetos, authserv_id: str | None) -> bool:
    """True se a mensagem é nova. Uma repetida (outra caixa, ressincronização) só ganha a ligação."""
    m: MensagemLida = ler_mime(bruta.mime)
    existente = conn.execute("SELECT id FROM mensagem WHERE internet_message_id = %s", (m.message_id,)).fetchone()
    if existente:
        conn.execute("INSERT INTO mensagem_caixa VALUES (%s, %s) ON CONFLICT DO NOTHING", (existente[0], pasta_id))
        return False
    sha, problema = _guardar_objeto(armazem, bruta.mime, "message/rfc822", "mensagem.eml")
    avisos = [f"original não guardado: {problema}"] if problema else []
    autenticada, motivo = (True, "") if saida else autenticar(
        m.cabecalhos.get("authentication-results", []), m.remetente, authserv_id=authserv_id)
    corr = correlacionar(conn, in_reply_to=m.in_reply_to, referencias=m.referencias, assunto=m.assunto,
                         thread_ref=bruta.thread_ref, remetente=m.remetente, saida=saida)
    filtro = "" if saida else motivo_de_filtro(
        m.cabecalhos, m.remetente,
        conhecido=corr.proposta_id is not None or bool(sugerir_clientes_por_email(conn, m.remetente)))
    associar = corr.associar and not filtro and autenticada
    if saida:
        estado = "enviada"
    elif filtro:
        estado = "filtrada"
    else:
        estado = "associada" if associar else "por_triar"
        if not autenticada:
            avisos.append(f"remetente não autenticado: {motivo}")
    row = conn.execute(
        "INSERT INTO mensagem (internet_message_id, in_reply_to, referencias, thread_ref, direcao, remetente,"
        " assunto, corpo, raw_sha, autenticada, estado, filtro, aviso, proposta_id, proposta_sugerida_id,"
        " versao_alvo_id, associacao_origem, correlacao_via) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
        " %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (internet_message_id) DO NOTHING RETURNING id",
        (m.message_id, m.in_reply_to, list(m.referencias), bruta.thread_ref, "SAIDA" if saida else "ENTRADA",
         m.remetente, m.assunto, m.corpo, sha, autenticada, estado, filtro or None, "; ".join(avisos),
         corr.proposta_id if associar else None, None if associar else corr.proposta_id, corr.versao_id,
         "AUTO" if associar else None, corr.via or None)).fetchone()
    if row is None:          # outro worker inseriu-a entretanto (outra caixa)
        return _gravar(conn, bruta, pasta_id=pasta_id, saida=saida, armazem=armazem, authserv_id=authserv_id)
    conn.execute("INSERT INTO mensagem_caixa VALUES (%s, %s)", (row[0], pasta_id))
    _gravar_anexos(conn, int(row[0]), m.anexos, armazem)
    return True


def _ler_pasta(conn: psycopg.Connection, *, endereco: str, pasta_id: int, pasta: str, fonte: FonteCorreio,
               armazem: ArmazemObjetos, authserv_id: str | None, r: ResultadoIngestao) -> None:
    while True:
        with conn.transaction():          # lock da pasta: um só leitor, e o cursor avança com as mensagens
            row = conn.execute("SELECT delta_cursor FROM caixa_pasta WHERE id = %s FOR UPDATE", (pasta_id,)).fetchone()
            if row is None:
                raise RuntimeError("sem resultado")
            try:
                lote = fonte.ler(endereco, pasta, row[0])
            except CursorExpirado:        # ressincroniza: o internetMessageId evita duplicados
                lote = fonte.ler(endereco, pasta, None)
            for bruta in lote.mensagens:
                if _gravar(conn, bruta, pasta_id=pasta_id, saida=pasta == PASTA_ENVIADOS, armazem=armazem,
                           authserv_id=authserv_id):
                    r.novas += 1
                else:
                    r.repetidas += 1
            conn.execute("UPDATE caixa_pasta SET delta_cursor = %s, lida_em = now(), erro = NULL WHERE id = %s",
                         (lote.cursor, pasta_id))
        if not lote.ha_mais:
            return


def ingerir_caixa(conn: psycopg.Connection, caixa_id: int, *, fonte: FonteCorreio, armazem: ArmazemObjetos,
                  authserv_id: str | None = None) -> ResultadoIngestao:
    """Lê todas as pastas da caixa. A falha de uma fica registada e não impede as outras; no fim
    levanta `CaixaIndisponivel` se alguma falhou."""
    r = ResultadoIngestao()
    pastas = conn.execute(
        "SELECT p.id, p.pasta, c.endereco FROM caixa_pasta p JOIN caixa_email c ON c.id = p.caixa_id"
        " WHERE c.id = %s AND c.ativa ORDER BY p.pasta", (caixa_id,)).fetchall()
    erros: list[str] = []
    for pasta_id, pasta, endereco in pastas:
        try:
            _ler_pasta(conn, endereco=endereco, pasta_id=pasta_id, pasta=pasta, fonte=fonte, armazem=armazem,
                       authserv_id=authserv_id, r=r)
        except CaixaIndisponivel as e:
            conn.execute("UPDATE caixa_pasta SET erro = %s WHERE id = %s", (str(e)[:500], pasta_id))
            erros.append(str(e))
    if erros:
        raise CaixaIndisponivel("; ".join(erros))
    return r


def ingerir_todas(conn: psycopg.Connection, *, fonte: FonteCorreio, armazem: ArmazemObjetos,
                  authserv_id: str | None = None) -> ResultadoIngestao:
    """Uma caixa em erro não atrasa as outras."""
    total = ResultadoIngestao()
    for (caixa_id,) in conn.execute("SELECT id FROM caixa_email WHERE ativa ORDER BY id").fetchall():
        try:
            r = ingerir_caixa(conn, caixa_id, fonte=fonte, armazem=armazem, authserv_id=authserv_id)
        except Exception as e:  # noqa: BLE001 - qualquer falha de uma caixa fica nela
            LOG.warning("falha na ingestão", extra={"caixa": caixa_id}, exc_info=True)
            total.falhas[caixa_id] = type(e).__name__
            conn.execute("UPDATE caixa_pasta SET erro = %s WHERE caixa_id = %s AND erro IS NULL",
                         (type(e).__name__, caixa_id))
            continue
        total.novas += r.novas
        total.repetidas += r.repetidas
    return total


def erros_de_ingestao(conn: psycopg.Connection) -> Mapping[str, str]:
    """Caixas com a última leitura falhada (para os alertas, PE-126)."""
    return {f"{r[0]}/{r[1]}": r[2] for r in conn.execute(
        "SELECT c.endereco, p.pasta, p.erro FROM caixa_pasta p JOIN caixa_email c ON c.id = p.caixa_id"
        " WHERE p.erro IS NOT NULL AND c.ativa")}
