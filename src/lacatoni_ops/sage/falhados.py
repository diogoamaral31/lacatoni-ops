"""PE-208: os comandos que falharam de vez, com a causa, e como repeti-los depois de a resolver no Sage.

Repetir é seguro: o comando é o mesmo (assinado, com a mesma referência) e o escritor lê o Sage antes de escrever."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import psycopg

from lacatoni_ops.comercial import Conflito, limpar_erro_sage, marcar_erro_sage
from lacatoni_ops.platform.auditoria import registar
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir

from .bridge import _afetadas, _bloquear_propostas
from .comandos import sincronizar_comandos

ACAO_REPETIDO = "sage.comando_repetido"


@dataclass(frozen=True)
class ComandoFalhado:
    id: int
    tipo: str
    referencia: str
    erro: str
    falhou_em: datetime
    propostas: list[int]                # as que estão paradas por causa dele
    repetivel: bool


def comandos_falhados(conn: psycopg.Connection, *, autor: Utilizador) -> list[ComandoFalhado]:
    exigir(autor, Acao.GERIR_BRIDGE)
    return [ComandoFalhado(i, t, ref, erro or "sem mensagem", em, [p for p, _ in _afetadas(conn, i)], t == "CRIAR_ARTIGO")
            for i, t, ref, erro, em in conn.execute(
                "SELECT id, tipo, referencia, erro, atualizado_em FROM sage_comando WHERE estado = 'FALHADO'"
                " ORDER BY seq").fetchall()]


def repetir_comando(conn: psycopg.Connection, comando_id: int, *, autor: Utilizador) -> None:
    """Volta a pôr na fila um artigo que falhou. As propostas que ele parou voltam a "pronta a faturar", exceto se
    outro comando falhado ainda as parar."""
    exigir(autor, Acao.GERIR_BRIDGE)
    with conn.transaction():
        _bloquear_propostas(conn, comando_id)
        row = conn.execute("SELECT tipo, estado, erro, proposta_id FROM sage_comando WHERE id = %s FOR NO KEY UPDATE",
                           (comando_id,)).fetchone()
        if row is None:
            raise LookupError(f"comando {comando_id} não existe")
        tipo, estado, erro, proposta_id = row
        if estado != "FALHADO":
            raise Conflito(f"o comando está {estado}: só se repete um que falhou")
        if tipo != "CRIAR_ARTIGO":
            raise Conflito("uma encomenda falhada confere-se à mão no Sage: pode existir com outro total")
        afetadas = _afetadas(conn, comando_id)
        conn.execute("UPDATE sage_comando SET estado = 'PENDENTE', tentativas = 0, erro = NULL, disponivel_em = now()"
                     " WHERE id = %s", (comando_id,))
        registar(conn, utilizador_id=autor.id, acao=ACAO_REPETIDO, objeto_tipo="sage_comando", objeto_id=comando_id,
                 dados={"erro": erro or ""})
        outros = {versao: f"{ref}: {msg}" for cid, ref, msg in conn.execute(
            "SELECT id, referencia, erro FROM sage_comando WHERE estado = 'FALHADO' ORDER BY seq DESC").fetchall()
            for _, versao in _afetadas(conn, cid)}
        for pid, vid in afetadas:
            if limpar_erro_sage(conn, proposta_id=pid, versao_id=vid, autor=autor.id) and vid in outros:
                marcar_erro_sage(conn, proposta_id=pid, versao_id=vid, mensagem=outros[vid])
        sincronizar_comandos(conn, proposta_id)       # de uma proposta cancelada ou alterada: cancela-se, não se escreve
