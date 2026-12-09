"""Painel de KPIs: valor, n, baseline, meta e janela; assinala amostra insuficiente (< 20)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import psycopg

from lacatoni_ops.platform.estatistica import AMOSTRA_MINIMA

from . import queries as q


@dataclass(frozen=True)
class Definicao:
    id: str
    nome: str
    versao: int            # versão da query
    meta: str
    janela_dias: int
    amostra_minima: int = AMOSTRA_MINIMA


DEFINICOES = (
    Definicao("KN2", "Tempo de criação de códigos", 1,
              "Com guardrail: p50 ≤ 1 h, p90 ≤ 4 h · sem guardrail: p95 ≤ 1 min", 28),
    Definicao("KN4", "Correção humana de SKUs", 1, "0 durante 4 semanas e ≥ 200 SKUs", 28, 200),
    Definicao("KN7", "Lead time da pré-encomenda", 1, "p50 −20 % sem contar a espera do cliente", 90),
    Definicao("KN8", "Resposta a um pedido de alteração", 1, "p50 −30 % (F1), −50 % (F4)", 28),
    Definicao("KN9", "Versões por proposta aprovada", 1, "Informativo", 30, 1),
)
_FUNCS = {"KN2": q.kn2_tempo_de_codigos, "KN4": q.kn4_correcao_humana, "KN7": q.kn7_lead_time,
          "KN8": q.kn8_resposta_a_alteracao, "KN9": q.kn9_versoes_por_proposta}


@dataclass(frozen=True)
class LinhaPainel:
    id: str
    nome: str
    versao_query: int
    medida: q.Medida
    baseline: float | None
    baseline_definida: bool
    meta: str
    janela_dias: int
    amostra_suficiente: bool


def definir_baseline(conn: psycopg.Connection, *, kpi: str, valor: float | None, nota: str,
                     autor_id: int) -> None:
    """`valor=None` regista que a baseline não é mensurável (a meta passa a absoluta)."""
    if kpi not in _FUNCS:
        raise ValueError(f"KPI desconhecido: {kpi}")
    if not nota.strip():
        raise ValueError("nota obrigatória")
    conn.execute("INSERT INTO kpi_baseline (kpi, valor, nota, definida_por) VALUES (%s, %s, %s, %s)",
                 (kpi, valor, nota.strip(), autor_id))


def painel(conn: psycopg.Connection, agora: datetime) -> list[LinhaPainel]:
    linhas = []
    for d in DEFINICOES:
        medida = _FUNCS[d.id](conn, agora - timedelta(days=d.janela_dias), agora)
        b = conn.execute("SELECT valor FROM kpi_baseline WHERE kpi = %s ORDER BY id DESC LIMIT 1",
                         (d.id,)).fetchone()
        linhas.append(LinhaPainel(d.id, d.nome, d.versao, medida, b[0] if b else None, b is not None,
                                  d.meta, d.janela_dias, medida.n >= d.amostra_minima))
    return linhas
