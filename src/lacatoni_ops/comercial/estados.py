"""Máquina de estados da versão e da proposta (PE-104, arquitetura 3.2).

Tabelas únicas de transições. O estado da PROPOSTA é derivado de factos, num só sítio
(`estado_proposta`); não existe coluna para ele.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class TransicaoInvalida(ValueError):
    pass


# ---------------------------------------------------------------- versão (D13)
class EstadoVersao(StrEnum):
    RASCUNHO = "rascunho"
    PENDENTE = "pendente"
    APROVADA = "aprovada"
    NAO_APROVADA = "nao_aprovada"
    SUBSTITUIDA = "substituida"
    DESISTIDA = "desistida"          # parte de uma alteração que o cliente abandonou (C04)


EV = EstadoVersao
TRANSICOES_VERSAO: frozenset[tuple[EstadoVersao, EstadoVersao]] = frozenset({
    (EV.RASCUNHO, EV.PENDENTE),
    (EV.PENDENTE, EV.APROVADA),
    (EV.PENDENTE, EV.NAO_APROVADA),
    (EV.APROVADA, EV.SUBSTITUIDA),
    (EV.RASCUNHO, EV.DESISTIDA),
    (EV.PENDENTE, EV.DESISTIDA),
})
ESTADOS_DECIDIDOS = frozenset({EV.APROVADA, EV.NAO_APROVADA, EV.SUBSTITUIDA})


def validar_transicao_versao(de: EstadoVersao, para: EstadoVersao) -> None:
    if (de, para) not in TRANSICOES_VERSAO:
        raise TransicaoInvalida(f"versão: {de} -> {para} não permitida")


class TipoVersao(StrEnum):
    ORCAMENTO = "orcamento"
    PROVISORIA = "provisoria"
    DEFINITIVA = "definitiva"


def tipo_versao(n: int, estado: EstadoVersao) -> TipoVersao:
    """O tipo é derivado, nunca guardado (A8): aprovada (ou já substituída) é definitiva,
    n = 1 é orçamento, o resto é provisória."""
    if estado in (EV.APROVADA, EV.SUBSTITUIDA):
        return TipoVersao.DEFINITIVA
    return TipoVersao.ORCAMENTO if n == 1 else TipoVersao.PROVISORIA


# ---------------------------------------------------------------- proposta
class EstadoProposta(StrEnum):
    EM_PREPARACAO = "em_preparacao"
    AGUARDA_DESIGN = "aguarda_design"
    AGUARDA_CLIENTE = "aguarda_cliente"
    A_CODIFICAR = "a_codificar"
    AGUARDA_VALIDACAO_SKU = "aguarda_validacao_sku"
    A_REGISTAR_SAGE = "a_registar_sage"
    ERRO_SAGE = "erro_sage"
    REGISTADA = "registada"
    EM_PRODUCAO = "em_producao"
    CANCELADA = "cancelada"


EP = EstadoProposta
# ADR-0006: aprovada e codificada vai para a produção; só quando a produção termina segue para o Sage
# (faturação). A `cancelada` pode vir de qualquer estado até `em_producao` (a encomenda de produção suspende-se);
# pronta a faturar já não se cancela.
_PRE_PRODUCAO = (EP.EM_PREPARACAO, EP.AGUARDA_DESIGN, EP.AGUARDA_CLIENTE, EP.A_CODIFICAR,
                 EP.AGUARDA_VALIDACAO_SKU)
TRANSICOES_PROPOSTA: frozenset[tuple[EstadoProposta, EstadoProposta]] = frozenset({
    (EP.EM_PREPARACAO, EP.AGUARDA_DESIGN),
    (EP.EM_PREPARACAO, EP.AGUARDA_CLIENTE),
    (EP.AGUARDA_DESIGN, EP.EM_PREPARACAO),
    (EP.AGUARDA_CLIENTE, EP.EM_PREPARACAO),
    (EP.AGUARDA_CLIENTE, EP.A_CODIFICAR),
    (EP.AGUARDA_CLIENTE, EP.EM_PRODUCAO),
    (EP.A_CODIFICAR, EP.AGUARDA_VALIDACAO_SKU),
    (EP.A_CODIFICAR, EP.EM_PRODUCAO),
    (EP.A_CODIFICAR, EP.EM_PREPARACAO),             # C04 antes de haver SKUs
    (EP.AGUARDA_VALIDACAO_SKU, EP.EM_PREPARACAO),   # C04 com SKUs por validar
    (EP.AGUARDA_VALIDACAO_SKU, EP.A_CODIFICAR),
    (EP.AGUARDA_VALIDACAO_SKU, EP.EM_PRODUCAO),
    (EP.EM_PRODUCAO, EP.A_REGISTAR_SAGE),        # produção concluída: pronta a faturar
    (EP.A_REGISTAR_SAGE, EP.REGISTADA),
    (EP.A_REGISTAR_SAGE, EP.ERRO_SAGE),
    (EP.A_REGISTAR_SAGE, EP.EM_PREPARACAO),   # alteração pós-aprovação (C04)
    (EP.ERRO_SAGE, EP.A_REGISTAR_SAGE),
    (EP.ERRO_SAGE, EP.EM_PREPARACAO),         # C04
    (EP.REGISTADA, EP.EM_PREPARACAO),         # C04
    (EP.EM_PRODUCAO, EP.EM_PREPARACAO),       # C04
}) | frozenset((de, EP.CANCELADA) for de in (*_PRE_PRODUCAO, EP.EM_PRODUCAO))   # em produção: a encomenda suspende-se


def validar_transicao_proposta(de: EstadoProposta, para: EstadoProposta) -> None:
    if (de, para) not in TRANSICOES_PROPOSTA:
        raise TransicaoInvalida(f"proposta: {de} -> {para} não permitida")


@dataclass(frozen=True)
class FactosExternos:
    """Factos que não vêm das versões: design, validação de SKUs, Sage e produção (`producao_concluida`).
    Quem os projeta (design, sage, produção) preenche-os; por omissão, nada aconteceu."""

    sem_maquete: bool = False
    skus_validados: bool = False
    guardrail_ativa: bool = True
    erro_sage: bool = False
    registada: bool = False
    producao_concluida: bool = False


@dataclass(frozen=True)
class FactosProposta:
    cancelada: bool = False
    versao_rascunho: bool = False
    versao_pendente: bool = False
    mais_recente_aprovada: bool = False   # a última versão (maior n) está aprovada
    artigos_novos: bool = False           # a versão aprovada tem pedidos de artigo novo
    skus_gerados: bool = False
    skus_validados: bool = False
    skus_rejeitados: bool = False         # a guardrail rejeitou SKUs: voltam a `a_codificar`
    guardrail_ativa: bool = True
    sem_maquete: bool = False
    erro_sage: bool = False
    registada: bool = False
    producao_concluida: bool = False      # a encomenda de produção da versão aprovada terminou


def estado_proposta(f: FactosProposta) -> EstadoProposta:
    """Único sítio onde se calcula o estado da proposta (ADR-25)."""
    if f.cancelada:
        return EP.CANCELADA
    if f.versao_pendente:
        return EP.AGUARDA_CLIENTE
    if f.versao_rascunho:
        return EP.AGUARDA_DESIGN if f.sem_maquete else EP.EM_PREPARACAO
    if not f.mais_recente_aprovada:
        # sem versões, ou a última não foi aprovada: a alteração continua em preparação (C04)
        return EP.EM_PREPARACAO
    if f.registada:
        return EP.REGISTADA
    if f.erro_sage:
        return EP.ERRO_SAGE
    codificada = not f.artigos_novos or (
        f.skus_gerados and (not f.guardrail_ativa or f.skus_validados))
    if not codificada:
        if f.skus_gerados and f.guardrail_ativa and not f.skus_validados and not f.skus_rejeitados:
            return EP.AGUARDA_VALIDACAO_SKU
        return EP.A_CODIFICAR
    return EP.A_REGISTAR_SAGE if f.producao_concluida else EP.EM_PRODUCAO


# Abandonar uma alteração (C04) repõe o estado da versão aprovada. É uma tabela à parte: nenhuma outra
# operação pode saltar de uma versão em preparação para "a registar".
_ALTERACAO_ABERTA = (EP.EM_PREPARACAO, EP.AGUARDA_DESIGN, EP.AGUARDA_CLIENTE)
_COM_APROVADA = (EP.A_CODIFICAR, EP.AGUARDA_VALIDACAO_SKU, EP.A_REGISTAR_SAGE, EP.ERRO_SAGE, EP.REGISTADA,
                 EP.EM_PRODUCAO)
REGRESSOS = frozenset((de, para) for de in _ALTERACAO_ABERTA for para in _COM_APROVADA)


def validar_regresso(de: EstadoProposta, para: EstadoProposta) -> None:
    if (de, para) not in REGRESSOS:
        raise TransicaoInvalida(f"proposta: {de} -> {para} não é um regresso à versão aprovada")


# ---------------------------------------------------------------- comandos em voo (C04)
class PoliticaComando(StrEnum):
    CANCELAR = "cancelar"
    ESPERAR = "esperar"
    NADA = "nada"


def politica_comando_em_voo(estado: str) -> PoliticaComando:
    """Comandos Sage da versão anterior numa alteração pós-aprovação: os por executar cancelam-se
    (PENDENTE; LEASED ainda não passou a EXECUTANDO, e o fencing protege a corrida); os que podem
    estar a escrever no Sage (EXECUTANDO, INCERTO) esperam pelo resultado."""
    if estado in ("PENDENTE", "LEASED"):
        return PoliticaComando.CANCELAR
    if estado in ("EXECUTANDO", "INCERTO"):
        return PoliticaComando.ESPERAR
    if estado in ("CONFIRMADO", "FALHADO", "CANCELADO"):
        return PoliticaComando.NADA
    raise ValueError(f"estado de comando desconhecido: {estado}")
