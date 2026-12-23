"""PE-104: máquina de estados da versão e da proposta (tabela única, teste exaustivo)."""
from __future__ import annotations

from itertools import product

import pytest

from lacatoni_ops.comercial import (
    EstadoProposta as EP,
)
from lacatoni_ops.comercial import (
    EstadoVersao as EV,
)
from lacatoni_ops.comercial import (
    FactosProposta,
    PoliticaComando,
    TipoVersao,
    TransicaoInvalida,
    estado_proposta,
    politica_comando_em_voo,
    tipo_versao,
    validar_regresso,
    validar_transicao_proposta,
    validar_transicao_versao,
)

# Tabelas esperadas, escritas à mão a partir da arquitetura 3.2 (independentes da implementação).
VERSAO_OK = {(EV.RASCUNHO, EV.PENDENTE), (EV.PENDENTE, EV.APROVADA),
             (EV.PENDENTE, EV.NAO_APROVADA), (EV.APROVADA, EV.SUBSTITUIDA),
             (EV.RASCUNHO, EV.DESISTIDA), (EV.PENDENTE, EV.DESISTIDA)}

# ADR-0006: depois de aprovada e codificada vai para a produção; o Sage só recebe no fim (faturação).
PRE_PRODUCAO = [EP.EM_PREPARACAO, EP.AGUARDA_DESIGN, EP.AGUARDA_CLIENTE, EP.A_CODIFICAR,
                EP.AGUARDA_VALIDACAO_SKU]
PROPOSTA_OK = {
    (EP.EM_PREPARACAO, EP.AGUARDA_DESIGN), (EP.EM_PREPARACAO, EP.AGUARDA_CLIENTE),
    (EP.AGUARDA_DESIGN, EP.EM_PREPARACAO),
    (EP.AGUARDA_CLIENTE, EP.EM_PREPARACAO), (EP.AGUARDA_CLIENTE, EP.A_CODIFICAR),
    (EP.AGUARDA_CLIENTE, EP.EM_PRODUCAO),
    (EP.A_CODIFICAR, EP.AGUARDA_VALIDACAO_SKU), (EP.A_CODIFICAR, EP.EM_PRODUCAO),
    (EP.AGUARDA_VALIDACAO_SKU, EP.A_CODIFICAR), (EP.AGUARDA_VALIDACAO_SKU, EP.EM_PRODUCAO),
    (EP.EM_PRODUCAO, EP.A_REGISTAR_SAGE),
    (EP.A_REGISTAR_SAGE, EP.REGISTADA), (EP.A_REGISTAR_SAGE, EP.ERRO_SAGE),
    (EP.A_REGISTAR_SAGE, EP.EM_PREPARACAO),
    (EP.A_CODIFICAR, EP.EM_PREPARACAO), (EP.AGUARDA_VALIDACAO_SKU, EP.EM_PREPARACAO),
    (EP.ERRO_SAGE, EP.A_REGISTAR_SAGE), (EP.ERRO_SAGE, EP.EM_PREPARACAO),
    (EP.REGISTADA, EP.EM_PREPARACAO),
    (EP.EM_PRODUCAO, EP.EM_PREPARACAO),
} | {(de, EP.CANCELADA) for de in [*PRE_PRODUCAO, EP.EM_PRODUCAO]}


@pytest.mark.parametrize(("de", "para"), list(product(EV, EV)))
def test_version_transitions_exhaustive(de: EV, para: EV) -> None:
    if (de, para) in VERSAO_OK:
        validar_transicao_versao(de, para)
    else:
        with pytest.raises(TransicaoInvalida):
            validar_transicao_versao(de, para)


@pytest.mark.parametrize(("de", "para"), list(product(EP, EP)))
def test_proposal_transitions_exhaustive(de: EP, para: EP) -> None:
    if (de, para) in PROPOSTA_OK:
        validar_transicao_proposta(de, para)
    else:
        with pytest.raises(TransicaoInvalida):
            validar_transicao_proposta(de, para)


def test_cancelled_is_terminal_and_what_is_ready_to_invoice_cannot_be_cancelled() -> None:
    assert not any(de == EP.CANCELADA for de, _ in PROPOSTA_OK)
    validar_transicao_proposta(EP.EM_PRODUCAO, EP.CANCELADA)     # o cliente desiste: a encomenda fica suspensa
    for de in (EP.A_REGISTAR_SAGE, EP.REGISTADA):
        with pytest.raises(TransicaoInvalida):
            validar_transicao_proposta(de, EP.CANCELADA)


def test_derivation_covers_every_fact_combination() -> None:
    nomes = ["cancelada", "versao_rascunho", "versao_pendente", "mais_recente_aprovada",
             "artigos_novos", "skus_gerados", "skus_validados", "guardrail_ativa", "sem_maquete",
             "erro_sage", "registada", "producao_concluida"]
    for valores in product([False, True], repeat=len(nomes)):
        f = FactosProposta(**dict(zip(nomes, valores, strict=True)))
        e = estado_proposta(f)
        assert isinstance(e, EP)
        if f.cancelada:
            assert e == EP.CANCELADA
        elif f.versao_pendente:
            assert e == EP.AGUARDA_CLIENTE


def test_happy_path_walkthrough_only_uses_allowed_transitions() -> None:
    base = FactosProposta()
    passos = [
        base,
        FactosProposta(versao_rascunho=True, sem_maquete=True),
        FactosProposta(versao_rascunho=True),
        FactosProposta(versao_pendente=True),
        FactosProposta(mais_recente_aprovada=True, artigos_novos=True),
        FactosProposta(mais_recente_aprovada=True, artigos_novos=True, skus_gerados=True),
        FactosProposta(mais_recente_aprovada=True, artigos_novos=True, skus_gerados=True,
                       skus_validados=True),
        FactosProposta(mais_recente_aprovada=True, producao_concluida=True),
        FactosProposta(mais_recente_aprovada=True, producao_concluida=True, registada=True),
        # C04: alteração pós-aprovação, e depois nova aprovação sem artigos novos
        FactosProposta(versao_rascunho=True, producao_concluida=True),
        FactosProposta(versao_pendente=True, producao_concluida=True),
        FactosProposta(mais_recente_aprovada=True),
    ]
    esperados = [EP.EM_PREPARACAO, EP.AGUARDA_DESIGN, EP.EM_PREPARACAO, EP.AGUARDA_CLIENTE,
                 EP.A_CODIFICAR, EP.AGUARDA_VALIDACAO_SKU, EP.EM_PRODUCAO, EP.A_REGISTAR_SAGE,
                 EP.REGISTADA, EP.EM_PREPARACAO, EP.AGUARDA_CLIENTE, EP.EM_PRODUCAO]
    estados = [estado_proposta(p) for p in passos]
    assert estados == esperados
    for de, para in zip(estados, estados[1:], strict=False):
        if de != para:
            validar_transicao_proposta(de, para)


def test_without_guardrail_skips_sku_validation() -> None:
    f = FactosProposta(mais_recente_aprovada=True, artigos_novos=True, skus_gerados=True,
                       guardrail_ativa=False)
    assert estado_proposta(f) == EP.EM_PRODUCAO


def test_error_and_retry_and_unapproved_latest() -> None:
    pronta = FactosProposta(mais_recente_aprovada=True, producao_concluida=True)
    com_erro = FactosProposta(mais_recente_aprovada=True, producao_concluida=True, erro_sage=True)
    assert estado_proposta(com_erro) == EP.ERRO_SAGE
    assert estado_proposta(pronta) == EP.A_REGISTAR_SAGE  # reprocessar
    assert estado_proposta(FactosProposta(mais_recente_aprovada=True)) == EP.EM_PRODUCAO
    # última versão não aprovada e sem rascunho: a alteração continua em preparação (C04)
    assert estado_proposta(FactosProposta(producao_concluida=True)) == EP.EM_PREPARACAO


@pytest.mark.parametrize(("n", "estado", "esperado"), [
    (1, EV.RASCUNHO, TipoVersao.ORCAMENTO), (1, EV.PENDENTE, TipoVersao.ORCAMENTO),
    (1, EV.NAO_APROVADA, TipoVersao.ORCAMENTO), (2, EV.PENDENTE, TipoVersao.PROVISORIA),
    (3, EV.NAO_APROVADA, TipoVersao.PROVISORIA), (1, EV.APROVADA, TipoVersao.DEFINITIVA),
    (4, EV.APROVADA, TipoVersao.DEFINITIVA), (2, EV.SUBSTITUIDA, TipoVersao.DEFINITIVA),
])
def test_type_is_derived_never_stored(n: int, estado: EV, esperado: TipoVersao) -> None:
    assert tipo_versao(n, estado) == esperado


@pytest.mark.parametrize(("estado", "politica"), [
    ("PENDENTE", PoliticaComando.CANCELAR), ("LEASED", PoliticaComando.CANCELAR),
    ("EXECUTANDO", PoliticaComando.ESPERAR), ("INCERTO", PoliticaComando.ESPERAR),
    ("CONFIRMADO", PoliticaComando.NADA), ("FALHADO", PoliticaComando.NADA),
    ("CANCELADO", PoliticaComando.NADA),
])
def test_in_flight_command_policy(estado: str, politica: PoliticaComando) -> None:
    assert politica_comando_em_voo(estado) == politica


def test_unknown_command_state_is_an_error() -> None:
    with pytest.raises(ValueError, match="desconhecido"):
        politica_comando_em_voo("XPTO")


ALTERACAO_ABERTA = {EP.EM_PREPARACAO, EP.AGUARDA_DESIGN, EP.AGUARDA_CLIENTE}
COM_APROVADA = {EP.A_CODIFICAR, EP.AGUARDA_VALIDACAO_SKU, EP.A_REGISTAR_SAGE, EP.ERRO_SAGE, EP.REGISTADA,
                EP.EM_PRODUCAO}


@pytest.mark.parametrize(("de", "para"), list(product(EP, EP)))
def test_going_back_from_an_abandoned_alteration_is_its_own_table(de: EP, para: EP) -> None:
    if de in ALTERACAO_ABERTA and para in COM_APROVADA:
        validar_regresso(de, para)
    else:
        with pytest.raises(TransicaoInvalida):
            validar_regresso(de, para)
