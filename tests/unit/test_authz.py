from __future__ import annotations

from decimal import Decimal
from itertools import product

import pytest

from lacatoni_ops.platform.authz import (
    Acao,
    Papel,
    Recusado,
    Utilizador,
    desligar_flag_autorizado,
    exigir,
    pode,
    pode_editar_proposta,
    pode_validar_sku,
    pode_ver_caixa,
    pode_ver_proposta,
    preco_requer_aprovacao,
)


def u(id_: int, *papeis: Papel, ativo: bool = True) -> Utilizador:
    return Utilizador(id_, frozenset(papeis), ativo)


# Matriz esperada, escrita à mão e independente da implementação (testa também as recusas).
ESPERADO = {
    Papel.COMERCIAL: {Acao.CRIAR_PROPOSTA, Acao.EDITAR_PROPOSTA, Acao.ENVIAR_VERSAO,
                      Acao.DECIDIR_VERSAO, Acao.VER_PROPOSTA, Acao.VER_PEDIDOS, Acao.CONFIRMAR_PEDIDO},
    Papel.DESIGN: {Acao.GERIR_TAREFA_DESIGN, Acao.VER_PROPOSTA},
    Papel.VALIDADOR_SKU: {Acao.VALIDAR_SKU, Acao.VER_PROPOSTA},
    Papel.PLANEAMENTO: {Acao.VER_PROPOSTA, Acao.VER_PRODUCAO, Acao.REGISTAR_PRODUCAO, Acao.PLANEAR_PRODUCAO,
                        Acao.REGISTAR_FATURA, Acao.VER_KPIS},
    Papel.ADMINISTRACAO: {Acao.GERIR_CATALOGOS, Acao.GERIR_PRECOS, Acao.GERIR_PIPELINE, Acao.ALTERAR_FLAG,
                          Acao.GERIR_UTILIZADORES, Acao.VER_AUDITORIA, Acao.VER_PROPOSTA,
                          Acao.GERIR_BRIDGE, Acao.GERIR_ADOCAO, Acao.VER_PRODUCAO, Acao.PLANEAR_PRODUCAO,
                          Acao.REGISTAR_FATURA, Acao.VER_KPIS, Acao.VER_PEDIDOS},
    Papel.PRODUCAO: {Acao.VER_PRODUCAO, Acao.REGISTAR_PRODUCAO},
}


@pytest.mark.parametrize(("papel", "acao"), list(product(Papel, Acao)))
def test_matrix_papel_x_acao(papel: Papel, acao: Acao) -> None:
    assert pode(u(1, papel), acao) is (acao in ESPERADO[papel])


def test_no_role_and_inactive_user_are_refused() -> None:
    assert not pode(u(1), Acao.VER_PROPOSTA)
    assert not pode(u(1, Papel.COMERCIAL, ativo=False), Acao.CRIAR_PROPOSTA)
    with pytest.raises(Recusado):
        exigir(u(1, Papel.DESIGN), Acao.DECIDIR_VERSAO)


def test_idor_commercial_cannot_see_or_edit_another_commercials_proposal() -> None:
    ana, rui = u(1, Papel.COMERCIAL), u(2, Papel.COMERCIAL)
    assert pode_ver_proposta(ana, comercial_id=1)
    assert not pode_ver_proposta(rui, comercial_id=1)
    assert not pode_editar_proposta(rui, comercial_id=1)
    assert pode_ver_proposta(u(3, Papel.PLANEAMENTO), comercial_id=1)
    assert not pode_editar_proposta(u(3, Papel.ADMINISTRACAO), comercial_id=1)


def test_personal_mailbox_only_visible_to_owner() -> None:
    dono, admin = u(1, Papel.COMERCIAL), u(9, Papel.ADMINISTRACAO)
    assert pode_ver_caixa(dono, tipo="PESSOAL", dono_id=1)
    assert not pode_ver_caixa(admin, tipo="PESSOAL", dono_id=1)
    assert not pode_ver_caixa(dono, tipo="PESSOAL", dono_id=None)
    assert pode_ver_caixa(admin, tipo="PARTILHADA", dono_id=None)
    assert not pode_ver_caixa(u(5), tipo="PARTILHADA", dono_id=None)


def test_sku_validator_cannot_be_the_version_approver() -> None:
    v = u(4, Papel.VALIDADOR_SKU, Papel.COMERCIAL)
    assert not pode_validar_sku(v, aprovador_da_versao_id=4)
    assert pode_validar_sku(v, aprovador_da_versao_id=7)
    assert not pode_validar_sku(u(5, Papel.COMERCIAL), aprovador_da_versao_id=7)


def test_disabling_guardrail_needs_two_distinct_admins() -> None:
    a1, a2 = u(1, Papel.ADMINISTRACAO), u(2, Papel.ADMINISTRACAO)
    assert not desligar_flag_autorizado([a1])
    assert not desligar_flag_autorizado([a1, a1])
    assert not desligar_flag_autorizado([a1, u(3, Papel.COMERCIAL)])
    assert desligar_flag_autorizado([a1, a2])


def test_price_override_cap() -> None:
    tabela, teto = Decimal("10.00"), Decimal("10")
    assert not preco_requer_aprovacao(Decimal("10.00"), tabela, teto)
    assert not preco_requer_aprovacao(Decimal("11.00"), tabela, teto)  # = teto
    assert preco_requer_aprovacao(Decimal("11.01"), tabela, teto)
    assert preco_requer_aprovacao(Decimal("8.99"), tabela, teto)
    assert preco_requer_aprovacao(Decimal("5"), Decimal("0"), teto)  # sem preço de tabela
