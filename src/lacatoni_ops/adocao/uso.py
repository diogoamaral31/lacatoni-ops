"""Uso da app por semana: propostas criadas na app ÷ pedidos de clientes recebidos (KN6).

Os pedidos contam-se à mão enquanto o correio não estiver ligado. As propostas importadas no arranque não contam."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import psycopg

from lacatoni_ops.comercial import Conflito
from lacatoni_ops.platform.auditoria import registar
from lacatoni_ops.platform.authz import Acao, Utilizador, exigir
from lacatoni_ops.platform.janela import hoje

PEDIDOS_MAX = 100_000


@dataclass(frozen=True)
class Semana:
    semana: date                        # a segunda-feira
    criadas: int
    pedidos: int | None                 # None: por registar
    por_comercial: dict[str, int]

    @property
    def taxa(self) -> float | None:
        return self.criadas / self.pedidos if self.pedidos else None


def _segunda(dia: date) -> date:
    return dia - timedelta(days=dia.weekday())


def registar_pedidos(conn: psycopg.Connection, *, semana: date, pedidos: int, autor: Utilizador) -> None:
    """Guarda (ou corrige) os pedidos recebidos na semana a que o dia pertence."""
    exigir(autor, Acao.GERIR_ADOCAO)
    if not 0 <= pedidos <= PEDIDOS_MAX:
        raise ValueError(f"número de pedidos inválido: {pedidos}")
    inicio = _segunda(semana)
    if inicio > hoje():
        raise Conflito("essa semana ainda não começou")
    with conn.transaction():
        conn.execute("INSERT INTO uso_semana (semana, pedidos, por) VALUES (%s, %s, %s) ON CONFLICT (semana)"
                     " DO UPDATE SET pedidos = EXCLUDED.pedidos, por = EXCLUDED.por, em = now()",
                     (inicio, pedidos, autor.id))
        registar(conn, utilizador_id=autor.id, acao="registar_pedidos_da_semana", objeto_tipo="uso_semana",
                 objeto_id=inicio.isoformat(), dados={"pedidos": pedidos})


def uso_semanal(conn: psycopg.Connection, dia: date, *, autor: Utilizador, semanas: int = 8) -> list[Semana]:
    """As últimas semanas até à de `dia`, a mais recente primeiro. A semana muda à segunda-feira, hora de Lisboa."""
    exigir(autor, Acao.GERIR_ADOCAO)
    inicios = [_segunda(dia) - timedelta(weeks=i) for i in range(semanas)]
    criadas: dict[date, dict[str, int]] = {}
    for semana, nome, uid, n in conn.execute(
            "SELECT date_trunc('week', p.criada_em AT TIME ZONE 'Europe/Lisbon')::date AS s, u.nome, u.id, count(*)"
            " FROM proposta p JOIN utilizador u ON u.id = p.comercial_id"
            " WHERE p.criada_em >= (%s::timestamp AT TIME ZONE 'Europe/Lisbon')"
            " AND NOT EXISTS (SELECT 1 FROM proposta_em_curso e WHERE e.proposta_id = p.id)"
            " GROUP BY s, u.id, u.nome ORDER BY u.nome, u.id", (inicios[-1],)):
        da_semana = criadas.setdefault(semana, {})
        da_semana[f"{nome} ({uid})" if nome in da_semana else nome] = int(n)
    pedidos = {r[0]: int(r[1]) for r in conn.execute("SELECT semana, pedidos FROM uso_semana WHERE semana >= %s",
                                                     (inicios[-1],))}
    return [Semana(s, sum(criadas.get(s, {}).values()), pedidos.get(s), criadas.get(s, {})) for s in inicios]


def semana_por_registar(conn: psycopg.Connection, dia: date) -> date | None:
    """A última semana completa, se faltarem os pedidos. Só depois de se registar a primeira semana."""
    ultima = _segunda(dia) - timedelta(weeks=1)
    row = conn.execute("SELECT min(semana) < %(s)s AND NOT bool_or(semana = %(s)s) FROM uso_semana",
                       {"s": ultima}).fetchone()
    return ultima if row and row[0] else None
