"""PE-126: a lista única de alertas, para o `/api/alertas` e para os avisos do worker."""
from __future__ import annotations

from datetime import date

import psycopg

from lacatoni_ops.comunicacao import notificacoes_falhadas, notificacoes_paradas
from lacatoni_ops.ingestao import erros_de_ingestao
from lacatoni_ops.interpretacao import estado_orcamento
from lacatoni_ops.platform.alertas import (
    Alerta,
    Gravidade,
    alerta_de_erros,
    alertas_da_fila,
    alertas_de_credenciais,
)
from lacatoni_ops.sage import alertas_do_sage


def alertas_da_operacao(conn: psycopg.Connection, *, expiram: dict[str, date], erros_5xx: float = 0) -> list[Alerta]:
    """`erros_5xx` vem de quem os conta (o processo web); o resto lê-se da base."""
    out = alertas_da_fila(conn) + alertas_de_credenciais(expiram) + alerta_de_erros(erros_5xx)
    if falhadas := notificacoes_falhadas(conn):
        out.append(Alerta("notificacoes_falhadas", Gravidade.AVISO, f"{falhadas} notificação(ões) falhadas"))
    orcamento = estado_orcamento(conn)
    if orcamento.aviso:
        out.append(Alerta("orcamento_llm", Gravidade.CRITICO if orcamento.fracao >= 1 else Gravidade.AVISO,
                          f"orçamento diário do LLM a {orcamento.fracao:.0%}"))
    out += [Alerta("erro_de_ingestao", Gravidade.AVISO, f"a caixa {caixa} não foi lida: {erro}", caixa)
            for caixa, erro in erros_de_ingestao(conn).items()]
    if paradas := notificacoes_paradas(conn):
        out.append(Alerta("notificacoes_por_enviar", Gravidade.AVISO,
                          f"{paradas} notificação(ões) por enviar há mais de 15 min (worker parado?)"))
    return out + alertas_do_sage(conn)
