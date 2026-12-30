"""PE-008: o link para definir a palavra-passe, enviado para a caixa da pessoa. O endereço da app vem só da
configuração: usar o cabeçalho `Host` do pedido deixava quem o controla receber o link."""
from __future__ import annotations

import os
from collections.abc import Mapping
from urllib.parse import urlsplit

import psycopg

from lacatoni_ops.platform import acesso
from lacatoni_ops.platform.auditoria import registar
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir

from .envio import EnvioFalhou
from .portas import CanalCliente, CanalIndisponivel, MensagemSaida

HORAS = int(acesso.DURACAO_CONVITE.total_seconds() // 3600)


def url_publica(env: Mapping[str, str] | None = None) -> str:
    valor = ((env if env is not None else os.environ).get("LACATONI_URL_PUBLICA") or "").strip()
    u = urlsplit(valor)
    if u.scheme != "https" or not u.hostname or u.query or u.fragment or u.username:
        raise EnvioFalhou("falta LACATONI_URL_PUBLICA (o endereço https da app)")
    return valor.rstrip("/")


def enviar_convite(conn: psycopg.Connection, *, utilizador_id: int, autor: Utilizador, canal: CanalCliente) -> str:
    """Cria um link novo (o anterior deixa de servir) e envia-o. Devolve o endereço para onde seguiu."""
    exigir(autor, Acao.GERIR_UTILIZADORES)
    base = url_publica()
    row = conn.execute("SELECT email, ativo FROM utilizador WHERE id = %s", (utilizador_id,)).fetchone()
    if row is None:
        raise LookupError(f"utilizador {utilizador_id} não existe")
    if not row[1]:
        raise ValueError("a conta está desativada")
    para = str(row[0])
    token = acesso.criar_convite(conn, utilizador_id=utilizador_id, autor=autor)
    try:
        canal.enviar(MensagemSaida(
            f"convite:{token}", para, "Define a tua palavra-passe · Lacatoni",
            f"Olá,\n\nAbre este link para definires a tua palavra-passe na app de pré-encomendas:\n\n"
            f"{base}/#/definir/{token}\n\nO link só serve uma vez e acaba ao fim de {HORAS} horas. Não o passes a ninguém."
            " Se não esperavas este email, avisa a administração.\n"))
    except CanalIndisponivel as e:
        raise EnvioFalhou(str(e)) from e
    registar(conn, utilizador_id=autor.id, acao="convite_enviado_por_email", objeto_tipo="utilizador",
             objeto_id=utilizador_id)
    return para
