"""PE-303: triagem. Uma pessoa cria a proposta, associa, descarta ou recupera. Uma caixa pessoal
só é visível ao dono. As sugestões usam só o histórico do cliente sugerido (C05)."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

import psycopg

from lacatoni_ops.comercial import criar_proposta, criar_versao, resolver_versao, sugerir_clientes_por_emails
from lacatoni_ops.platform import auditoria
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir, exigir_dono

ESTADOS = ("por_triar", "filtrada", "associada", "descartada")
# caixas que este utilizador vê: as partilhadas e as suas (nem a administração vê as pessoais)
_VISIVEL = ("EXISTS (SELECT 1 FROM mensagem_caixa mc JOIN caixa_pasta p ON p.id = mc.pasta_id JOIN caixa_email c"
            " ON c.id = p.caixa_id WHERE mc.mensagem_id = m.id AND (c.tipo = 'PARTILHADA' OR c.dono_id = %s))")


@dataclass(frozen=True)
class ItemTriagem:
    id: int
    remetente: str
    assunto: str
    corpo: str
    recebida_em: datetime
    estado: str
    aviso: str
    filtro: str | None
    proposta_id: int | None
    clientes_sugeridos: tuple[int, ...]
    propostas_sugeridas: tuple[tuple[int, str], ...]
    anexos: tuple[tuple[str, str], ...]          # (nome, aviso)


@dataclass(frozen=True)
class MensagemVisivel:
    id: int
    ref: str
    remetente: str
    assunto: str
    corpo: str
    recebida_em: datetime
    autenticada: bool
    anexos: tuple[str, ...]


def mensagens_visiveis(conn: psycopg.Connection, autor: Utilizador, refs: Iterable[str]) -> dict[str, MensagemVisivel]:
    """As mensagens pedidas que o utilizador pode ver (caixas partilhadas e as suas), por `internet_message_id`."""
    rows = conn.execute(
        "SELECT m.id, m.internet_message_id, m.remetente, m.assunto, m.corpo, m.recebida_em, m.autenticada,"  # noqa: S608
        " coalesce((SELECT array_agg(a.nome ORDER BY a.id) FROM mensagem_anexo a WHERE a.mensagem_id = m.id), '{}')"
        f" FROM mensagem m WHERE m.internet_message_id = ANY(%s) AND {_VISIVEL}", (list(refs), autor.id)).fetchall()
    return {str(r[1]): MensagemVisivel(int(r[0]), str(r[1]), str(r[2]), str(r[3]), str(r[4]), r[5], bool(r[6]), tuple(r[7]))
            for r in rows}


def listar_triagem(conn: psycopg.Connection, autor: Utilizador, *, estado: str = "por_triar",
                   limite: int = 100) -> list[ItemTriagem]:
    exigir(autor, Acao.EDITAR_PROPOSTA)
    if estado not in ESTADOS:
        raise ValueError(f"estado de triagem desconhecido: {estado}")
    # associadas: só as das propostas do próprio
    so_minhas = (" AND EXISTS (SELECT 1 FROM proposta pr WHERE pr.id = m.proposta_id AND pr.comercial_id = %s)"
                 if estado == "associada" else "")
    args: list[object] = [estado, autor.id, *([autor.id] if so_minhas else []), max(1, min(limite, 200))]
    rows = conn.execute(
        "SELECT m.id, m.remetente, m.assunto, left(m.corpo, 4000), m.recebida_em, m.estado, m.aviso, m.filtro,"  # noqa: S608
        f" m.proposta_id, m.proposta_sugerida_id FROM mensagem m WHERE m.estado = %s AND {_VISIVEL}{so_minhas}"
        " ORDER BY m.id DESC LIMIT %s", args).fetchall()
    clientes = sugerir_clientes_por_emails(conn, {str(r[1]) for r in rows})
    anexos: dict[int, list[tuple[str, str]]] = {}
    for mid, nome, aviso in conn.execute("SELECT mensagem_id, nome, aviso FROM mensagem_anexo WHERE mensagem_id = ANY(%s)"
                                         " ORDER BY id", ([r[0] for r in rows],)):
        anexos.setdefault(mid, []).append((str(nome), str(aviso)))
    # as propostas vivas do próprio, da mais recente para a mais antiga; por mensagem, a que a correlação indica vai à frente
    propostas = conn.execute(
        "SELECT id, numero, cliente_id FROM proposta WHERE comercial_id = %s AND cancelada_em IS NULL"
        " AND (cliente_id = ANY(%s) OR id = ANY(%s)) ORDER BY id DESC",
        (autor.id, sorted({c for cs in clientes.values() for c in cs}), [r[9] for r in rows if r[9]])).fetchall()

    def sugeridas(remetente: str, indicada: int | None) -> tuple[tuple[int, str], ...]:
        suas = [p for p in propostas if p[0] == indicada or p[2] in clientes[remetente]]
        suas.sort(key=lambda p: p[0] != indicada)
        return tuple((int(p[0]), str(p[1])) for p in suas[:10])
    return [ItemTriagem(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], tuple(clientes[r[1]]), sugeridas(r[1], r[9]),
                        tuple(anexos.get(r[0], ()))) for r in rows]


def _bloquear(conn: psycopg.Connection, mensagem_id: int, autor: Utilizador) -> tuple[str, int | None, str | None]:
    """(estado, proposta, origem). Uma mensagem que o utilizador não vê "não existe"."""
    exigir(autor, Acao.EDITAR_PROPOSTA)
    row = conn.execute(f"SELECT m.estado, m.proposta_id, m.associacao_origem FROM mensagem m WHERE m.id = %s"  # noqa: S608
                       f" AND {_VISIVEL} FOR UPDATE OF m", (mensagem_id, autor.id)).fetchone()
    if row is None:
        raise LookupError(f"mensagem {mensagem_id} não existe")
    return str(row[0]), row[1], row[2]


def associar(conn: psycopg.Connection, *, mensagem_id: int, proposta_id: int, autor: Utilizador) -> None:
    """Associação humana: prevalece sobre a automática. Mudar de proposta regista o erro (KI7)."""
    with conn.transaction():
        estado, anterior, origem = _bloquear(conn, mensagem_id, autor)
        row = conn.execute("SELECT comercial_id FROM proposta WHERE id = %s", (proposta_id,)).fetchone()
        if row is None:
            raise LookupError(f"proposta {proposta_id} não existe")
        exigir_dono(autor, int(row[0]))
        if anterior is not None and anterior != proposta_id:
            conn.execute("INSERT INTO associacao_erro (mensagem_id, proposta_anterior_id, proposta_nova_id,"
                         " origem_anterior, corrigido_por) VALUES (%s, %s, %s, %s, %s)",
                         (mensagem_id, anterior, proposta_id, origem, autor.id))
        msg = conn.execute("SELECT in_reply_to, referencias FROM mensagem WHERE id = %s", (mensagem_id,)).fetchone()
        if msg is None:
            raise RuntimeError("sem resultado")
        versao = resolver_versao(conn, proposta_id, msg[0], msg[1])
        conn.execute("UPDATE mensagem SET proposta_id = %s, proposta_sugerida_id = NULL, versao_alvo_id = %s,"
                     " associacao_origem = 'HUMANA', estado = CASE WHEN estado = 'enviada' THEN estado"
                     " ELSE 'associada' END WHERE id = %s", (proposta_id, versao, mensagem_id))
        auditoria.registar(conn, utilizador_id=autor.id, acao="associar_mensagem", objeto_tipo="mensagem",
                           objeto_id=mensagem_id, dados={"de": anterior, "para": proposta_id, "estado": estado})


def criar_proposta_de_mensagem(conn: psycopg.Connection, *, mensagem_id: int, cliente_id: int,
                               autor: Utilizador) -> int:
    """Cria (ou reutiliza, se a thread já tiver uma) a proposta e associa a mensagem."""
    with conn.transaction():
        _, atual, _ = _bloquear(conn, mensagem_id, autor)
        if atual is not None:
            return int(atual)
        row = conn.execute("SELECT thread_ref FROM mensagem WHERE id = %s", (mensagem_id,)).fetchone()
        thread = row[0] if row else None
        if thread:           # serializa duas pessoas a triar mensagens da mesma thread
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 303))", (thread,))
            outra = conn.execute("SELECT proposta_id FROM mensagem WHERE thread_ref = %s AND proposta_id IS NOT NULL"
                                 " LIMIT 1", (thread,)).fetchone()
            if outra:
                associar(conn, mensagem_id=mensagem_id, proposta_id=int(outra[0]), autor=autor)
                return int(outra[0])
        pid = criar_proposta(conn, cliente_id=cliente_id, comercial=autor).id
        criar_versao(conn, proposta_id=pid, autor=autor)
        associar(conn, mensagem_id=mensagem_id, proposta_id=pid, autor=autor)
        return pid


def descartar(conn: psycopg.Connection, *, mensagem_id: int, motivo: str, autor: Utilizador) -> None:
    if not motivo.strip():
        raise ValueError("motivo obrigatório")
    with conn.transaction():
        estado, _, _ = _bloquear(conn, mensagem_id, autor)
        if estado not in ("por_triar", "filtrada"):
            raise ValueError(f"a mensagem está {estado}: não se descarta")
        conn.execute("UPDATE mensagem SET estado = 'descartada', motivo_descarte = %s WHERE id = %s",
                     (motivo.strip()[:500], mensagem_id))
        auditoria.registar(conn, utilizador_id=autor.id, acao="descartar_mensagem", objeto_tipo="mensagem",
                           objeto_id=mensagem_id, dados={"motivo": motivo.strip()[:500]})


def recuperar(conn: psycopg.Connection, *, mensagem_id: int, autor: Utilizador) -> None:
    with conn.transaction():
        estado, _, _ = _bloquear(conn, mensagem_id, autor)
        if estado not in ("filtrada", "descartada"):
            raise ValueError(f"a mensagem está {estado}: não há nada a recuperar")
        conn.execute("UPDATE mensagem SET estado = 'por_triar', motivo_descarte = NULL WHERE id = %s", (mensagem_id,))
        auditoria.registar(conn, utilizador_id=autor.id, acao="recuperar_mensagem", objeto_tipo="mensagem",
                           objeto_id=mensagem_id, dados={})
