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
    unidade: str = "h"     # "h", "min", "%", "€", "n" (o último valor) ou "" (contagem)


DEFINICOES = (
    Definicao("KN2", "Tempo de criação de códigos", 1,
              "Com guardrail: p50 ≤ 1 h, p90 ≤ 4 h · sem guardrail: p95 ≤ 1 min", 28),
    Definicao("KN4", "Correção humana de SKUs", 1, "0 durante 4 semanas e ≥ 200 SKUs", 28, 200, "%"),
    Definicao("KN7", "Lead time da pré-encomenda", 1, "p50 −20 % sem contar a espera do cliente", 90),
    Definicao("KN8", "Resposta a um pedido de alteração", 1, "p50 −30 % (F1), −50 % (F4)", 28),
    Definicao("KN9", "Versões por proposta aprovada", 1, "Informativo", 30, 1, ""),
    Definicao("KP4", "Decisões sem autor humano", 1, "0 (verificado todos os dias)", 30, 1, "n"),
    Definicao("KI3R", "Recall de aprovação", 1, "Informativo (o veto prefere perguntar)", 28, unidade="%"),
    Definicao("KI4", "Sugestões aceites sem edição", 1, "≥ 70 % pelo limite inferior do IC, n ≥ 100", 28, 100, "%"),
    Definicao("KI4T", "Tempo de revisão de uma sugestão", 1, "Mediana ≤ 2 min até 10 operações", 28, unidade="min"),
    Definicao("KI4R", "Rascunhos enviados sem edição", 1, "Informativo", 28, unidade="%"),
    Definicao("KI5", "Erros escapados", 1, "0, com auditoria aleatória semanal", 28, 1, "n"),
    Definicao("KI7", "Associação automática", 1, "≥ 90 %; associação errada ≤ 0,5 %", 28, unidade="%"),
    Definicao("KI8", "Custo do LLM", 1, "≤ 40 €/mês, cerca de 0,01 € por email", 30, 1, "€"),
    Definicao("KS3", "Tempo até ao registo no Sage", 1, "p95 ≤ 10 min de relógio", 28, unidade="min"),
    Definicao("KS4", "Comandos do Sage sem intervenção", 1, "≥ 98 %", 28, unidade="%"),
    Definicao("KS5", "Disponibilidade do escritor", 1, "≥ 99 % dos minutos úteis", 30, 1, "%"),
    Definicao("KS6", "Deteção de falha do escritor", 1, "≤ 6 min do último sinal ao aviso entregue", 30, 1, "min"),
    Definicao("KS7", "Divergências app e Sage", 1, "0 por resolver há mais de 1 dia útil", 7, 1, "n"),
)
_POR_DECIDIR = "precisa do golden set e do shadow (Q13 em aberto)"
_SEM_SAGE = "precisa da leitura diária do Sage (PE-207)"
_SEM_CAIXA = "precisa de uma caixa de correio real"
_SEM_ESCRITOR = "precisa do escritor do Sage a correr (ADR-0006)"
POR_MEDIR: tuple[tuple[str, str, str], ...] = (
    ("KN1", "Anulações pré-aprovação", _SEM_SAGE), ("KN3", "Colisões de SKU", _SEM_SAGE),
    ("KN5", "Artigos pendentes na conversão", _SEM_SAGE), ("KN6", "Cobertura do pipeline", _SEM_SAGE),
    ("KI1", "Exatidão da intenção", _POR_DECIDIR), ("KI2", "Linhas exatas", _POR_DECIDIR),
    ("KI3", "Falsas aprovações", _POR_DECIDIR),
    ("KI6", "Latência da ingestão", _SEM_CAIXA),
    ("KI9", "Mensagens perdidas", _SEM_CAIXA), ("KS1", "Encomendas digitadas à mão", _SEM_ESCRITOR),
    ("KS2", "Duplicados no Sage", _SEM_SAGE),
)
_FUNCS = {"KN2": q.kn2_tempo_de_codigos, "KN4": q.kn4_correcao_humana, "KN7": q.kn7_lead_time,
          "KN8": q.kn8_resposta_a_alteracao, "KN9": q.kn9_versoes_por_proposta, "KP4": q.kp4_diario,
          "KI4": q.ki4_aceites_sem_edicao, "KI4T": q.ki4_tempo_de_revisao, "KI4R": q.ki4_respostas_sem_edicao,
          "KI5": q.ki5_erros_escapados, "KI3R": q.ki3_recall_de_aprovacao, "KI7": q.ki7_associacao_automatica, "KI8": q.ki8_custo_do_llm,
          "KS3": q.ks3_tempo_ate_ao_registo, "KS4": q.ks4_sucesso_sem_intervencao,
          "KS5": q.ks5_disponibilidade_do_escritor, "KS6": q.ks6_detecao_de_falha, "KS7": q.ks7_divergencias}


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
    unidade: str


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
                                  d.meta, d.janela_dias, medida.n >= d.amostra_minima, d.unidade))
    return linhas
