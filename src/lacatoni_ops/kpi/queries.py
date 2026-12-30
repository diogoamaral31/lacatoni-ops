"""Queries dos KPIs de negócio (arquitetura 2.2). Cada uma tem versão: se a fórmula mudar, sobe.
Fonte: factos imutáveis (versões enviadas/decididas, SKUs, eventos). Durações em horas úteis."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

import psycopg

from lacatoni_ops.catalogo import kn4
from lacatoni_ops.design import tempos_em_design
from lacatoni_ops.interpretacao import custo_por_email, recall_aprovacao
from lacatoni_ops.platform.calendario import horas_uteis_entre, minutos_uteis
from lacatoni_ops.platform.estatistica import percentil, wilson
from lacatoni_ops.sage import divergencias_das_encomendas, resultado_dos_comandos

EVENTOS_DE_DECISAO = ("versao_decidida", "versao_substituida", "proposta_cancelada", "alteracao_desistida",
                      "skus_rejeitados")


@dataclass(frozen=True)
class Medida:
    n: int
    p50: float | None = None
    p90: float | None = None
    extra: dict[str, float | None] | None = None


def _medida(valores: list[float], extra: dict[str, float | None] | None = None) -> Medida:
    return Medida(len(valores), percentil(valores, 50), percentil(valores, 90), extra)


def kn2_tempo_de_codigos(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Da aprovação da versão até todos os SKUs novos estarem validados (versões aprovadas na janela,
    com SKUs gerados e todos validados; SKU automático conta no instante em que foi gerado)."""
    rows = conn.execute(
        "SELECT v.decidida_em, max(coalesce(s.validado_em, s.gerado_em)) FROM proposta_versao v"
        " JOIN proposta_linha l ON l.versao_id = v.id JOIN linha_sku ls ON ls.linha_id = l.id"
        " JOIN sku s ON s.id = ls.sku_id WHERE v.estado IN ('aprovada', 'substituida')"
        " AND v.decidida_em >= %s AND v.decidida_em < %s GROUP BY v.id, v.decidida_em"
        " HAVING bool_and(s.validacao IN ('aprovado', 'corrigido'))", (desde, ate)).fetchall()
    return _medida([horas_uteis_entre(a, b) for a, b in rows if b >= a])


def kn4_correcao_humana(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    k = kn4(conn, desde, ate)
    if not k.gerados:
        return Medida(0)
    corr = k.corrigidos + k.rejeitados
    lo, hi = wilson(corr, k.gerados)
    return Medida(k.gerados, extra={"taxa": corr / k.gerados, "ic_inferior": lo, "ic_superior": hi})


def kn7_lead_time(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Do primeiro pedido (criação da proposta) até à 1.ª versão aprovada, sem contar a espera do
    cliente; decomposto em espera do cliente, do Design e do comercial (o resto)."""
    props = conn.execute(
        "SELECT p.id, p.criada_em, min(v.decidida_em) FROM proposta p JOIN proposta_versao v"
        " ON v.proposta_id = p.id AND v.estado IN ('aprovada', 'substituida')"
        " GROUP BY p.id, p.criada_em HAVING min(v.decidida_em) >= %s AND min(v.decidida_em) < %s",
        (desde, ate)).fetchall()
    sem_cliente: list[float] = []
    cli: list[float] = []
    des: list[float] = []
    com: list[float] = []
    fim: dict[int, datetime] = {pid: aprovada for pid, _, aprovada in props}
    no_design = tempos_em_design(conn, fim)
    no_cliente = dict.fromkeys(fim, 0.0)
    for pid, enviada, decidida in conn.execute(
            "SELECT proposta_id, enviada_em, decidida_em FROM proposta_versao WHERE proposta_id = ANY(%s)"
            " AND enviada_em IS NOT NULL AND decidida_em IS NOT NULL", (list(fim),)):
        if decidida <= fim[pid]:
            no_cliente[pid] += horas_uteis_entre(enviada, decidida)
    for pid, inicio, aprovada in props:
        total = horas_uteis_entre(inicio, aprovada)
        espera_cliente, espera_design = no_cliente[pid], no_design[pid]
        interno = total - espera_cliente
        sem_cliente.append(interno)
        cli.append(espera_cliente)
        des.append(min(espera_design, interno))
        com.append(max(interno - des[-1], 0.0))
    return _medida(sem_cliente, {"cliente_p50": percentil(cli, 50), "design_p50": percentil(des, 50),
                                 "comercial_p50": percentil(com, 50)})


def kn8_resposta_a_alteracao(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Do registo do pedido de alteração (evento `resposta_registada`) até ao envio da versão N+1."""
    rows = conn.execute(
        "SELECT e.ocorrido_em, min(v2.enviada_em) FROM evento e"
        " JOIN proposta_versao v1 ON v1.id = e.versao_id"
        " JOIN proposta_versao v2 ON v2.proposta_id = v1.proposta_id AND v2.n = v1.n + 1"
        " WHERE e.tipo = 'resposta_registada' AND e.dados->>'tipo' = 'alteracao'"
        " AND e.ocorrido_em >= %s AND e.ocorrido_em < %s AND v2.enviada_em IS NOT NULL"
        " GROUP BY e.id, e.ocorrido_em", (desde, ate)).fetchall()
    return _medida([horas_uteis_entre(a, b) for a, b in rows if b >= a])


def kn9_versoes_por_proposta(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Informativo: `n` da versão na aprovação (média no `extra`, p90 em `p90`)."""
    ns = [float(n) for (n,) in conn.execute(
        "SELECT n FROM proposta_versao WHERE estado IN ('aprovada', 'substituida')"
        " AND decidida_em >= %s AND decidida_em < %s", (desde, ate))]
    media = sum(ns) / len(ns) if ns else None
    return _medida(ns, {"media": media})


def kp4_transicoes_sem_autor(conn: psycopg.Connection) -> int:
    """Decisões sem utilizador: tem de ser 0. A base já o impede nas versões e nos SKUs; a verificação
    apanha também os cancelamentos, desistências e rejeições, que só deixam autor no evento."""
    row = conn.execute(
        "SELECT (SELECT count(*) FROM proposta_versao WHERE estado IN ('aprovada', 'nao_aprovada', 'substituida')"
        " AND decidida_por IS NULL)"
        " + (SELECT count(*) FROM sku WHERE validacao IN ('aprovado', 'corrigido', 'rejeitado')"
        " AND NOT validacao_automatica AND validado_por IS NULL)"
        " + (SELECT count(*) FROM evento WHERE autor IS NULL AND tipo = ANY(%s))", (list(EVENTOS_DE_DECISAO),)).fetchone()
    return int(row[0]) if row else 0


def verificar_kp4(conn: psycopg.Connection, dia: date) -> int | None:
    """A verificação diária: corre na primeira chamada de cada dia e guarda o resultado. None se já correu."""
    if conn.execute("SELECT 1 FROM kpi_verificacao WHERE kpi = 'KP4' AND dia = %s", (dia,)).fetchone():
        return None
    valor = kp4_transicoes_sem_autor(conn)
    conn.execute("INSERT INTO kpi_verificacao (kpi, dia, valor) VALUES ('KP4', %s, %s) ON CONFLICT DO NOTHING",
                 (dia, valor))
    return valor


def ultima_verificacao_kp4(conn: psycopg.Connection) -> tuple[date, int] | None:
    row = conn.execute("SELECT dia, valor FROM kpi_verificacao WHERE kpi = 'KP4' ORDER BY dia DESC LIMIT 1").fetchone()
    return (row[0], int(row[1])) if row else None


def kp4_diario(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """`n` = dias verificados na janela; `valor` = resultado da última verificação."""
    row = conn.execute("SELECT count(*), (array_agg(valor ORDER BY dia DESC))[1] FROM kpi_verificacao"
                       " WHERE kpi = 'KP4' AND dia >= %s::date AND dia <= %s::date", (desde, ate)).fetchone()
    if not row or not row[0]:
        return Medida(0)
    return Medida(int(row[0]), extra={"valor": float(row[1])})


def ki3_recall_de_aprovacao(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Aprovações registadas pelo comercial que a sugestão também leu como aprovação (PE-314)."""
    lidas, total = recall_aprovacao(conn, desde, ate)
    return Medida(total, extra={"taxa": lidas / total if total else None})


def ki4_aceites_sem_edicao(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Sugestões aceites tal como vieram sobre as decididas; o gate usa o limite inferior do IC. As mensagens sem
    nada a fazer não contam: não há o que editar."""
    aceites, n = conn.execute(
        "SELECT count(*) FILTER (WHERE sem_edicao), count(*) FROM sugestao_decisao WHERE acao <> 'sem_acao'"
        " AND decidida_em >= %s AND decidida_em < %s", (desde, ate)).fetchone() or (0, 0)
    if not n:
        return Medida(0)
    lo, hi = wilson(aceites, n)
    return Medida(n, extra={"taxa": aceites / n, "ic_inferior": lo, "ic_superior": hi})


def ki4_tempo_de_revisao(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Minutos desde que o comercial abriu a sugestão até decidir, para as que têm até 10 operações (PE-401)."""
    rows = conn.execute(
        "SELECT extract(epoch FROM d.decidida_em - i.aberta_em) / 60 FROM sugestao_decisao d JOIN interpretacao i"
        " ON i.id = d.interpretacao_id WHERE d.acao = 'alteracao' AND jsonb_array_length(i.sugestao->'operacoes') <= 10"
        " AND i.aberta_em IS NOT NULL AND d.decidida_em >= %s AND d.decidida_em < %s", (desde, ate)).fetchall()
    return _medida([float(r[0]) for r in rows])


def ki4_respostas_sem_edicao(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Rascunhos de resposta enviados como o modelo os escreveu (PE-403)."""
    intactas, n = conn.execute(
        "SELECT count(*) FILTER (WHERE NOT editada), count(*) FROM sugestao_resposta WHERE estado = 'enviada'"
        " AND em >= %s AND em < %s", (desde, ate)).fetchone() or (0, 0)
    return Medida(n, extra={"taxa": intactas / n} if n else None)


def ki5_erros_escapados(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """`n` = sugestões aceites na janela; `valor` = as que tiveram um erro detetado depois."""
    n, erradas = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE EXISTS (SELECT 1 FROM sugestao_erro e WHERE e.interpretacao_id ="
        " d.interpretacao_id)) FROM sugestao_decisao d WHERE acao <> 'rejeitada' AND decidida_em >= %s AND decidida_em < %s",
        (desde, ate)).fetchone() or (0, 0)
    return Medida(n, extra={"valor": float(erradas)} if n else None)


def ki7_associacao_automatica(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Respostas do cliente ligadas sozinhas à proposta certa, sobre todas as respostas ligadas."""
    row = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE associacao_origem = 'AUTO' AND NOT EXISTS (SELECT 1 FROM"
        " associacao_erro e WHERE e.mensagem_id = m.id)), count(*) FILTER (WHERE EXISTS (SELECT 1 FROM"
        " associacao_erro e WHERE e.mensagem_id = m.id AND e.origem_anterior = 'AUTO')) FROM mensagem m"
        " WHERE direcao = 'ENTRADA' AND in_reply_to IS NOT NULL AND proposta_id IS NOT NULL"
        " AND recebida_em >= %s AND recebida_em < %s", (desde, ate)).fetchone()
    total, certas, erradas = (int(x) for x in row) if row else (0, 0, 0)
    if not total:
        return Medida(0)
    return Medida(total, extra={"taxa": certas / total, "taxa_errada": erradas / total})


def ki8_custo_do_llm(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    custo, emails, por_email = custo_por_email(conn, desde, ate)
    return Medida(emails, extra={"eur_total": float(custo),
                                 "eur_por_email": float(por_email) if por_email is not None else None})


def ks3_tempo_ate_ao_registo(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Minutos de relógio de `a_registar_sage` até `proposta_registada` (a leitura viu o documento no Sage), para
    os registos da janela; p95 no `extra`. Não desconta o tempo com o escritor parado."""
    rows = conn.execute(
        "SELECT min(a.ocorrido_em), r.ocorrido_em FROM evento r JOIN evento a ON a.versao_id = r.versao_id"
        " AND a.para = 'a_registar_sage' AND a.ocorrido_em <= r.ocorrido_em"
        " WHERE r.tipo = 'proposta_registada' AND r.ocorrido_em >= %s AND r.ocorrido_em < %s"
        " GROUP BY r.id, r.ocorrido_em", (desde, ate)).fetchall()
    minutos = [(b - a).total_seconds() / 60 for a, b in rows]
    return _medida(minutos, {"p95": percentil(minutos, 95)})


def ks4_sucesso_sem_intervencao(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Comandos confirmados sobre os terminados (confirmados e falhados) na janela."""
    confirmados, terminados = resultado_dos_comandos(conn, desde, ate)
    if not terminados:
        return Medida(0)
    lo, hi = wilson(confirmados, terminados)
    return Medida(terminados, extra={"taxa": confirmados / terminados, "ic_inferior": lo, "ic_superior": hi})


def ks7_divergencias(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """`n` = leituras de encomendas na janela; `valor` = divergências da última."""
    leituras, ultima = divergencias_das_encomendas(conn, desde, ate)
    if not leituras:
        return Medida(0)
    return Medida(leituras, extra={"valor": float(ultima or 0)})


def ks5_disponibilidade_do_escritor(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Minutos úteis com pelo menos um heartbeat sobre os minutos úteis, desde a primeira batida de sempre (antes
    de haver Bridge não se mede) até ao fim da janela ou agora."""
    row = conn.execute("SELECT min(em), now() FROM sage_heartbeat").fetchone()
    if row is None or row[0] is None:
        return Medida(0)
    inicio, fim = max(desde, row[0]), min(ate, row[1])
    if fim <= inicio:
        return Medida(0)
    uteis = minutos_uteis(inicio, fim)
    if not uteis:
        return Medida(0)
    com = {r[0] for r in conn.execute(
        "SELECT DISTINCT date_trunc('minute', em) FROM sage_heartbeat WHERE em >= %s AND em < %s", (inicio, fim))}
    return Medida(len(uteis), extra={"taxa": sum(m in com for m in uteis) / len(uteis)})


def ks6_detecao_de_falha(conn: psycopg.Connection, desde: datetime, ate: datetime) -> Medida:
    """Por incidente (aviso de silêncio da Bridge entregue na janela): minutos do último heartbeat antes do aviso
    até à entrega. O pior fica em `max`."""
    minutos = [float(r[0]) for r in conn.execute(
        "SELECT extract(epoch FROM n.enviada_em - (SELECT max(b.em) FROM sage_heartbeat b WHERE b.em <= n.criada_em))"
        " / 60 FROM notificacao n WHERE n.chave LIKE 'alerta:bridge\\_em\\_silencio:%%' AND n.estado = 'enviada'"
        " AND n.enviada_em >= %s AND n.enviada_em < %s", (desde, ate)) if r[0] is not None]
    return _medida(minutos, {"max": max(minutos) if minutos else None})
