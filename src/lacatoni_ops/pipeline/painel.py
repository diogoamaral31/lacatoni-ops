"""PE-108: pipeline comercial. Cada proposta ativa com o estado, de quem se espera uma ação, há
quantas horas úteis, e um realce por limiares configuráveis por estado.

O estado calcula-se em lote (poucos pedidos, sem N+1). "Desde quando" é a data do último evento de
*transição* da proposta (ou a criação); eventos que não mudam o estado (preço editado, lembrete,
dúvida, flag...) não repõem o relógio. Limites conhecidos: a validação de SKUs só deixa rasto na
auditoria, por isso o tempo em `em_producao` pode contar desde a geração dos SKUs; `a_registar_sage` conta
desde o fim da produção (evento `producao_concluida`, ADR-0006). As propostas não canceladas
carregam-se todas e filtram-se em Python: aceitável ao volume atual (medido em test_pipeline).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

import psycopg

from lacatoni_ops.comercial import EstadoProposta
from lacatoni_ops.design import estados_em_lote
from lacatoni_ops.platform import auditoria
from lacatoni_ops.platform.authz import VE_TODAS_AS_PROPOSTAS, Acao, Utilizador, exigir
from lacatoni_ops.platform.calendario import horas_uteis_entre

EP = EstadoProposta
# Eventos que mudam o estado de uma proposta (os outros não repõem o relógio da espera).
EVENTOS_DE_TRANSICAO = ("proposta_criada", "versao_criada", "versao_enviada", "versao_decidida",
                        "versao_substituida", "maquete_pedida", "maquete_entregue", "skus_gerados",
                        "skus_rejeitados", "proposta_cancelada", "alteracao_desistida",
                        "proposta_registada", "excecao_sage", "sage_repetido")
LIMITE_HORAS = 10_000.0
# Estados em que a proposta ainda precisa de alguém; o resto (cancelada, registada, em produção) sai do pipeline.
ATIVOS = (EP.EM_PREPARACAO, EP.AGUARDA_DESIGN, EP.AGUARDA_CLIENTE, EP.A_CODIFICAR,
          EP.AGUARDA_VALIDACAO_SKU, EP.A_REGISTAR_SAGE, EP.ERRO_SAGE)
# Quem tem a bola (None = o comercial dono; "cliente" = o nome do cliente).
ESPERA_DE: dict[EstadoProposta, str] = {
    EP.EM_PREPARACAO: "comercial", EP.AGUARDA_DESIGN: "Design", EP.AGUARDA_CLIENTE: "cliente",
    EP.A_CODIFICAR: "comercial", EP.AGUARDA_VALIDACAO_SKU: "Validador de SKU",
    EP.A_REGISTAR_SAGE: "Faturação (Sage)", EP.ERRO_SAGE: "Administração",
}


class Nivel(StrEnum):
    OK = "ok"
    ATENCAO = "atencao"
    CRITICO = "critico"


@dataclass(frozen=True)
class Limiar:
    estado: str
    atencao_h: float
    critico_h: float


@dataclass(frozen=True)
class LinhaPipeline:
    id: int
    numero: str
    cliente: str
    comercial: str
    estado: str
    espera_de: str
    desde: datetime
    horas_uteis: float
    nivel: Nivel


@dataclass(frozen=True)
class Pagina:
    itens: list[LinhaPipeline]
    total: int
    pagina: int
    tam: int


def limiares(conn: psycopg.Connection) -> dict[str, Limiar]:
    return {r[0]: Limiar(r[0], float(r[1]), float(r[2])) for r in conn.execute(
        "SELECT estado, atencao_h, critico_h FROM pipeline_limiar")}


def definir_limiar(conn: psycopg.Connection, *, autor: Utilizador, estado: str, atencao_h: float,
                   critico_h: float) -> None:
    exigir(autor, Acao.GERIR_PIPELINE)
    if estado not in {e.value for e in ATIVOS}:
        raise ValueError(f"estado sem limiar: {estado}")
    atencao_h, critico_h = round(atencao_h, 1), round(critico_h, 1)    # a coluna tem 1 casa decimal
    if not 0 < atencao_h < critico_h <= LIMITE_HORAS:
        raise ValueError(f"é preciso 0 < atenção < crítico ≤ {LIMITE_HORAS:g}")
    with conn.transaction():
        conn.execute(
            "INSERT INTO pipeline_limiar (estado, atencao_h, critico_h, atualizado_por) VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (estado) DO UPDATE SET atencao_h = EXCLUDED.atencao_h, critico_h = EXCLUDED.critico_h,"
            " atualizado_por = EXCLUDED.atualizado_por, atualizado_em = now()",
            (estado, atencao_h, critico_h, autor.id))
        auditoria.registar(conn, utilizador_id=autor.id, acao="definir_limiar", objeto_tipo="pipeline_limiar",
                           objeto_id=estado, dados={"atencao_h": atencao_h, "critico_h": critico_h})


def nivel_de(horas: float, lim: Limiar | None) -> Nivel:
    if lim is None:
        return Nivel.OK
    if horas >= lim.critico_h:
        return Nivel.CRITICO
    return Nivel.ATENCAO if horas >= lim.atencao_h else Nivel.OK


def pipeline(conn: psycopg.Connection, utilizador: Utilizador, *, comercial_id: int | None = None,
             cliente_id: int | None = None, estado: str | None = None, pagina: int = 1, tam: int = 50,
             agora: datetime | None = None) -> Pagina:
    """Propostas ativas visíveis a `utilizador`, as mais paradas primeiro."""
    exigir(utilizador, Acao.VER_PROPOSTA)
    if pagina < 1 or not 1 <= tam <= 200:
        raise ValueError("paginação inválida")
    if estado is not None and estado not in {e.value for e in ATIVOS}:
        raise ValueError(f"estado inválido: {estado}")
    agora = agora or datetime.now(UTC)
    so_do_utilizador = None if utilizador.papeis & VE_TODAS_AS_PROPOSTAS else utilizador.id
    rows = conn.execute(
        """
        SELECT p.id, p.numero, c.nome, u.nome,
               coalesce((SELECT max(e.ocorrido_em) FROM evento e WHERE e.proposta_id = p.id
                         AND e.tipo = ANY(%(tipos)s)), p.criada_em)
        FROM proposta p JOIN cliente c ON c.id = p.cliente_id JOIN utilizador u ON u.id = p.comercial_id
        WHERE p.cancelada_em IS NULL
          AND (%(c)s::bigint IS NULL OR p.comercial_id = %(c)s)
          AND (%(cli)s::bigint IS NULL OR p.cliente_id = %(cli)s)
          AND (%(so)s::bigint IS NULL OR p.comercial_id = %(so)s)
        """, {"c": comercial_id, "cli": cliente_id, "so": so_do_utilizador,
              "tipos": list(EVENTOS_DE_TRANSICAO)}).fetchall()
    estados = estados_em_lote(conn, [r[0] for r in rows])
    ativos = [(r, estados[r[0]]) for r in rows if estados[r[0]] in ATIVOS and (estado is None or estados[r[0]] == estado)]
    ativos.sort(key=lambda x: (x[0][4], x[0][0]))
    fatia = ativos[(pagina - 1) * tam: pagina * tam]
    lim = limiares(conn)
    itens = []
    for (pid, numero, cliente, comercial, desde), est in fatia:
        h = horas_uteis_entre(desde, max(desde, agora))
        espera = ESPERA_DE[est]
        itens.append(LinhaPipeline(
            id=pid, numero=numero, cliente=cliente, comercial=comercial, estado=est.value,
            espera_de={"comercial": comercial, "cliente": cliente}.get(espera, espera),
            desde=desde, horas_uteis=round(h, 1), nivel=nivel_de(h, lim.get(est.value))))
    return Pagina(itens, len(ativos), pagina, tam)
