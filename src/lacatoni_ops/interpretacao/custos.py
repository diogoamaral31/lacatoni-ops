"""PE-311: custo por chamada, orçamentos e retenção das sugestões.

O custo é reservado antes da chamada (entrada estimada + saída máxima) e acertado depois: chamadas em
paralelo não ultrapassam o orçamento. Os preços por omissão são um valor de trabalho; os reais vêm
do fornecedor escolhido (Q13)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

import psycopg

FINALIDADES = ("producao", "avaliacao")
_SEIS = Decimal("0.000001")
_HOJE = "(em AT TIME ZONE 'Europe/Lisbon')::date = (now() AT TIME ZONE 'Europe/Lisbon')::date"


class OrcamentoEsgotado(Exception):
    pass


@dataclass(frozen=True)
class Limites:
    dia_eur: Decimal = Decimal("2.00")           # ~40 €/mês
    caixa_dia_eur: Decimal = Decimal("1.00")
    avaliacao_dia_eur: Decimal = Decimal("5.00")  # orçamento à parte, fora do KI8
    tokens_entrada_max: int = 8000
    tokens_saida_max: int = 2000
    recalculos_max: int = 3
    alerta: float = 0.75


@dataclass(frozen=True)
class PrecoModelo:
    entrada_eur_por_milhao: Decimal
    saida_eur_por_milhao: Decimal

    def custo(self, entrada: int, saida: int) -> Decimal:
        total = (self.entrada_eur_por_milhao * entrada + self.saida_eur_por_milhao * saida) / Decimal(1_000_000)
        return total.quantize(_SEIS, rounding=ROUND_HALF_UP)


PRECO_OMISSAO = PrecoModelo(Decimal("0.50"), Decimal("2.00"))


@dataclass(frozen=True)
class EstadoOrcamento:
    gasto_eur: Decimal
    limite_eur: Decimal
    fracao: float
    aviso: bool


def estimar_tokens(texto: str) -> int:
    return len(texto) // 3 + 1          # por excesso, para o português


def _gasto(conn: psycopg.Connection, finalidade: str, caixa_id: int | None = None) -> Decimal:
    row = conn.execute(
        f"SELECT coalesce(sum(custo_eur), 0) FROM llm_uso WHERE finalidade = %s AND {_HOJE}"  # noqa: S608
        " AND (%s::bigint IS NULL OR caixa_id = %s)", (finalidade, caixa_id, caixa_id)).fetchone()
    return Decimal(row[0]) if row else Decimal(0)


def reservar(conn: psycopg.Connection, *, finalidade: str, caixa_id: int | None, mensagem_ref: str, modelo: str,
             tokens_entrada: int, limites: Limites, preco: PrecoModelo) -> int:
    if finalidade not in FINALIDADES:
        raise ValueError(f"finalidade desconhecida: {finalidade}")
    previsto = preco.custo(tokens_entrada, limites.tokens_saida_max)
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(311)")
        if finalidade == "producao":
            row = conn.execute("SELECT count(*) FROM llm_uso WHERE mensagem_ref = %s AND finalidade = 'producao'"
                               " AND tokens_entrada > 0", (mensagem_ref,)).fetchone()    # num plano gratuito o custo é 0
            if row and row[0] > limites.recalculos_max:
                raise OrcamentoEsgotado("limite de recálculos desta mensagem atingido")
            if _gasto(conn, finalidade) + previsto > limites.dia_eur:
                raise OrcamentoEsgotado("orçamento diário esgotado")
            if caixa_id is not None and _gasto(conn, finalidade, caixa_id) + previsto > limites.caixa_dia_eur:
                raise OrcamentoEsgotado("orçamento diário da caixa esgotado")
        elif _gasto(conn, finalidade) + previsto > limites.avaliacao_dia_eur:
            raise OrcamentoEsgotado("orçamento de avaliação esgotado")
        novo = conn.execute(
            "INSERT INTO llm_uso (finalidade, caixa_id, mensagem_ref, modelo, tokens_entrada, tokens_saida, custo_eur)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (finalidade, caixa_id, mensagem_ref, modelo, tokens_entrada, limites.tokens_saida_max, previsto)).fetchone()
        if novo is None:
            raise RuntimeError("sem resultado")
        return int(novo[0])


def acertar(conn: psycopg.Connection, uso_id: int, entrada: int, saida: int, preco: PrecoModelo) -> None:
    conn.execute("UPDATE llm_uso SET tokens_entrada = %s, tokens_saida = %s, custo_eur = %s WHERE id = %s",
                 (entrada, saida, preco.custo(entrada, saida), uso_id))


def estado_orcamento(conn: psycopg.Connection, limites: Limites | None = None) -> EstadoOrcamento:
    lim = limites or Limites()
    gasto = _gasto(conn, "producao")
    fracao = float(gasto / lim.dia_eur) if lim.dia_eur else 0.0
    return EstadoOrcamento(gasto, lim.dia_eur, fracao, fracao >= lim.alerta)


def custo_por_email(conn: psycopg.Connection, desde: datetime, ate: datetime) -> tuple[Decimal, int, Decimal | None]:
    """(custo de produção, emails com chamada paga, custo por email). Meta: cerca de 0,01 €."""
    row = conn.execute("SELECT coalesce(sum(custo_eur), 0), count(DISTINCT mensagem_ref) FROM llm_uso WHERE"
                       " finalidade = 'producao' AND custo_eur > 0 AND em >= %s AND em < %s", (desde, ate)).fetchone()
    if row is None:
        raise RuntimeError("sem resultado")
    custo, n = Decimal(row[0]), int(row[1])
    return custo, n, (custo / n).quantize(_SEIS, rounding=ROUND_HALF_UP) if n else None


def apagar_interpretacoes_antigas(conn: psycopg.Connection, *, dias: int = 90) -> int:
    """Apaga o que tem dados pessoais (sugestão, relatório, correções e resposta) passados `dias`, menos o
    golden set. As linhas ficam, para os indicadores."""
    with conn.transaction():
        ids = [r[0] for r in conn.execute(
            "UPDATE interpretacao SET sugestao = NULL, relatorio = NULL, apagada_em = now() WHERE NOT golden"
            " AND apagada_em IS NULL AND criada_em < now() - make_interval(days => %s) RETURNING id", (dias,))]
        conn.execute("UPDATE sugestao_decisao SET diff_humano = NULL, motivo = '' WHERE interpretacao_id = ANY(%s)", (ids,))
        conn.execute("UPDATE sugestao_erro SET descricao = '' WHERE interpretacao_id = ANY(%s)", (ids,))
        conn.execute("UPDATE sugestao_resposta SET para = '', assunto = '', corpo = '', por_confirmar = '[]', erro = NULL"
                     " WHERE interpretacao_id = ANY(%s)", (ids,))
    return len(ids)
