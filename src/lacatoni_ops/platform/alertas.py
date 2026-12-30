"""PE-126: alertas que a operação precisa de ver (fila parada, credenciais a expirar, erros).

Funções puras sobre a base de dados e sobre factos que o chamador junta (notificações falhadas, erros
5xx recentes), para o endpoint de alertas, o /metrics e um verificador externo usarem a mesma lógica.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum

import psycopg

FILA_PARADA_MIN = 15          # um job pendente há mais de 15 min sem ser pegado
WORKER_PARADO_MIN = 15        # um ciclo por minuto; a margem cobre um deploy e uma ingestão grande
CREDENCIAL_AVISO_DIAS = 30
CREDENCIAL_CRITICO_DIAS = 7
ERROS_5XX_LIMITE = 5          # na janela abaixo
ERROS_5XX_JANELA_S = 15 * 60


class Gravidade(StrEnum):
    AVISO = "aviso"
    CRITICO = "critico"


@dataclass(frozen=True)
class Alerta:
    codigo: str
    gravidade: Gravidade
    mensagem: str
    alvo: str = ""            # a fila, credencial ou caixa em causa (para não repetir o aviso)


def alertas_da_fila(conn: psycopg.Connection, agora: datetime | None = None) -> list[Alerta]:
    agora = agora or datetime.now(UTC)
    out: list[Alerta] = []
    parados = conn.execute(
        "SELECT fila, count(*), min(disponivel_em) FROM job WHERE estado = 'pendente' AND disponivel_em <= %s"
        " GROUP BY fila", (agora - timedelta(minutes=FILA_PARADA_MIN),)).fetchall()
    for fila, n, desde in parados:
        out.append(Alerta("fila_parada", Gravidade.CRITICO,
                          f"fila '{fila}': {n} job(s) à espera desde {desde:%Y-%m-%d %H:%M} (sem worker?)", fila))
    presos = conn.execute("SELECT fila, count(*) FROM job WHERE estado = 'a_correr' AND lease_ate < %s GROUP BY fila",
                          (agora,)).fetchall()
    for fila, n in presos:
        out.append(Alerta("job_com_lease_expirado", Gravidade.AVISO, f"fila '{fila}': {n} job(s) com lease expirado", fila))
    falhados = conn.execute("SELECT fila, count(*) FROM job WHERE estado = 'falhado' GROUP BY fila").fetchall()
    for fila, n in falhados:
        out.append(Alerta("jobs_falhados", Gravidade.AVISO, f"fila '{fila}': {n} job(s) falhados", fila))
    return out


def registar_batimento(conn: psycopg.Connection) -> None:
    conn.execute("UPDATE worker_batimento SET em = now()")


def alertas_do_worker(conn: psycopg.Connection) -> list[Alerta]:
    """O worker lê o correio e entrega os avisos: parado, não pode ser ele a avisar. Vê-se aqui e no /metrics."""
    row = conn.execute("SELECT em AT TIME ZONE 'UTC' FROM worker_batimento WHERE em < now() - %s * interval '1 minute'",
                       (WORKER_PARADO_MIN,)).fetchone()
    return [Alerta("worker_parado", Gravidade.CRITICO, f"o worker não termina um ciclo desde {row[0]:%Y-%m-%d %H:%M} UTC:"
                   " não se lê correio nem se entregam avisos")] if row else []


def alertas_de_credenciais(expiram: dict[str, date], hoje: date | None = None) -> list[Alerta]:
    """`expiram`: nome da credencial (ex.: "graph") -> data de expiração."""
    hoje = hoje or datetime.now(UTC).date()
    out: list[Alerta] = []
    for nome, data in sorted(expiram.items()):
        dias = (data - hoje).days
        if dias < 0:
            out.append(Alerta("credencial_expirada", Gravidade.CRITICO, f"a credencial '{nome}' expirou há {-dias} dia(s)", nome))
        elif dias <= CREDENCIAL_CRITICO_DIAS:
            out.append(Alerta("credencial_a_expirar", Gravidade.CRITICO, f"a credencial '{nome}' expira em {dias} dia(s)", nome))
        elif dias <= CREDENCIAL_AVISO_DIAS:
            out.append(Alerta("credencial_a_expirar", Gravidade.AVISO, f"a credencial '{nome}' expira em {dias} dia(s)", nome))
    return out


def alerta_de_erros(erros_5xx: float) -> list[Alerta]:
    """`erros_5xx`: quantos 5xx na janela de `ERROS_5XX_JANELA_S` (o alerta limpa-se sozinho)."""
    if erros_5xx >= ERROS_5XX_LIMITE:
        return [Alerta("erros_da_aplicacao", Gravidade.CRITICO,
                       f"{erros_5xx:g} erros 5xx nos últimos {ERROS_5XX_JANELA_S // 60} minutos")]
    return []


def credenciais_do_ambiente(valor: str | None) -> dict[str, date]:
    """`LACATONI_CREDENCIAIS_EXPIRAM="graph=2027-03-01,sage=2027-06-30"`."""
    out: dict[str, date] = {}
    for par in (valor or "").split(","):
        if "=" in par:
            nome, _, dia = par.partition("=")
            try:
                out[nome.strip()] = date.fromisoformat(dia.strip())
            except ValueError:      # uma data mal escrita não pode deitar abaixo /alertas e /metrics
                out[nome.strip()] = date.min
    return out
