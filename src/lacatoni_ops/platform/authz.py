"""Autorização (PE-008): matriz papel × ação, propriedade do objeto e segregação de funções.

Funções puras: recebem factos e decidem. A recusa é o comportamento por omissão.
"""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class Papel(StrEnum):
    COMERCIAL = "comercial"
    DESIGN = "design"
    VALIDADOR_SKU = "validador_sku"
    PLANEAMENTO = "planeamento"
    ADMINISTRACAO = "administracao"
    PRODUCAO = "producao"                 # regista o trabalho feito nas áreas (ADR-0006)


class Acao(StrEnum):
    CRIAR_PROPOSTA = "criar_proposta"
    EDITAR_PROPOSTA = "editar_proposta"
    ENVIAR_VERSAO = "enviar_versao"
    DECIDIR_VERSAO = "decidir_versao"
    VER_PROPOSTA = "ver_proposta"
    GERIR_TAREFA_DESIGN = "gerir_tarefa_design"
    VALIDAR_SKU = "validar_sku"
    GERIR_CATALOGOS = "gerir_catalogos"
    GERIR_PRECOS = "gerir_precos"
    GERIR_PIPELINE = "gerir_pipeline"
    ALTERAR_FLAG = "alterar_flag"
    GERIR_UTILIZADORES = "gerir_utilizadores"
    VER_AUDITORIA = "ver_auditoria"
    GERIR_BRIDGE = "gerir_bridge"
    GERIR_ADOCAO = "gerir_adocao"
    VER_PRODUCAO = "ver_producao"
    REGISTAR_PRODUCAO = "registar_producao"
    PLANEAR_PRODUCAO = "planear_producao"
    REGISTAR_FATURA = "registar_fatura"   # opção A do ADR-0006: a fatura foi criada no Sage por uma pessoa
    VER_KPIS = "ver_kpis"                 # indicadores da empresa toda (privilégio mínimo: não é do comercial)
    VER_PEDIDOS = "ver_pedidos"           # ADR-0007: os rascunhos do agente (o comercial só os seus)
    CONFIRMAR_PEDIDO = "confirmar_pedido"  # só o comercial: a confirmação cria a proposta em seu nome


P = Papel
A = Acao

MATRIZ: dict[Acao, frozenset[Papel]] = {
    A.CRIAR_PROPOSTA: frozenset({P.COMERCIAL}),
    A.EDITAR_PROPOSTA: frozenset({P.COMERCIAL}),
    A.ENVIAR_VERSAO: frozenset({P.COMERCIAL}),
    A.DECIDIR_VERSAO: frozenset({P.COMERCIAL}),
    A.VER_PROPOSTA: frozenset({P.COMERCIAL, P.DESIGN, P.VALIDADOR_SKU, P.PLANEAMENTO,
                               P.ADMINISTRACAO}),
    A.GERIR_TAREFA_DESIGN: frozenset({P.DESIGN}),
    A.VALIDAR_SKU: frozenset({P.VALIDADOR_SKU}),
    A.GERIR_CATALOGOS: frozenset({P.ADMINISTRACAO}),
    A.GERIR_PRECOS: frozenset({P.ADMINISTRACAO}),
    A.GERIR_PIPELINE: frozenset({P.ADMINISTRACAO}),
    A.ALTERAR_FLAG: frozenset({P.ADMINISTRACAO}),
    A.GERIR_UTILIZADORES: frozenset({P.ADMINISTRACAO}),
    A.VER_AUDITORIA: frozenset({P.ADMINISTRACAO}),
    A.GERIR_BRIDGE: frozenset({P.ADMINISTRACAO}),
    A.GERIR_ADOCAO: frozenset({P.ADMINISTRACAO}),
    # Privilégio mínimo: a produção mostra encomendas de todos os clientes; o comercial segue as suas
    # propostas pelo estado ("Em produção", "Pronta a faturar"), sem ver as dos colegas.
    A.VER_PRODUCAO: frozenset({P.PLANEAMENTO, P.ADMINISTRACAO, P.PRODUCAO}),
    A.REGISTAR_PRODUCAO: frozenset({P.PRODUCAO, P.PLANEAMENTO}),
    A.PLANEAR_PRODUCAO: frozenset({P.PLANEAMENTO, P.ADMINISTRACAO}),
    A.REGISTAR_FATURA: frozenset({P.PLANEAMENTO, P.ADMINISTRACAO}),
    A.VER_KPIS: frozenset({P.PLANEAMENTO, P.ADMINISTRACAO}),
    A.VER_PEDIDOS: frozenset({P.COMERCIAL, P.ADMINISTRACAO}),
    A.CONFIRMAR_PEDIDO: frozenset({P.COMERCIAL}),
}

# Quem vê propostas de qualquer comercial (o comercial só vê as suas).
VE_TODAS_AS_PROPOSTAS = frozenset({P.DESIGN, P.VALIDADOR_SKU, P.PLANEAMENTO, P.ADMINISTRACAO})
# Quem vê os pedidos do agente de qualquer comercial (menos os das caixas pessoais de outras pessoas).
VE_TODOS_OS_PEDIDOS = frozenset({P.ADMINISTRACAO})


class Recusado(PermissionError):
    pass


@dataclass(frozen=True)
class Utilizador:
    id: int
    papeis: frozenset[Papel]
    ativo: bool = True


def pode(u: Utilizador, acao: Acao) -> bool:
    return u.ativo and bool(u.papeis & MATRIZ[acao])


def exigir(u: Utilizador, acao: Acao) -> None:
    if not pode(u, acao):
        raise Recusado(f"utilizador {u.id} não pode {acao}")


def pode_ver_proposta(u: Utilizador, comercial_id: int) -> bool:
    """Propriedade do objeto: sem IDOR entre comerciais."""
    if not pode(u, Acao.VER_PROPOSTA):
        return False
    return u.id == comercial_id or bool(u.papeis & VE_TODAS_AS_PROPOSTAS)


def pode_editar_proposta(u: Utilizador, comercial_id: int) -> bool:
    return pode(u, Acao.EDITAR_PROPOSTA) and u.id == comercial_id


def exigir_dono(u: Utilizador, comercial_id: int) -> None:
    """Recusa se `u` não for o comercial dono da proposta (propriedade do objeto)."""
    if not pode_editar_proposta(u, comercial_id):
        raise Recusado(f"utilizador {u.id} não é o comercial da proposta ({comercial_id})")


def pode_ver_caixa(u: Utilizador, *, tipo: str, dono_id: int | None) -> bool:
    """Caixas PESSOAL só são visíveis ao dono (nem a administração); PARTILHADA a quem trabalha
    com propostas."""
    if not u.ativo:
        return False
    if tipo == "PESSOAL":
        return dono_id is not None and u.id == dono_id
    if tipo == "PARTILHADA":
        return pode(u, Acao.VER_PROPOSTA)
    raise ValueError(f"tipo de caixa desconhecido: {tipo}")


def pode_validar_sku(u: Utilizador, *, aprovador_da_versao_id: int | None) -> bool:
    """Segregação: quem validou SKUs não pode ser quem aprovou a versão."""
    return pode(u, Acao.VALIDAR_SKU) and u.id != aprovador_da_versao_id


def desligar_flag_autorizado(aprovadores: Collection[Utilizador]) -> bool:
    """Desligar a guardrail exige duas pessoas distintas com permissão."""
    ids = {u.id for u in aprovadores if pode(u, Acao.ALTERAR_FLAG)}
    return len(ids) >= 2


def preco_requer_aprovacao(preco: Decimal, preco_tabela: Decimal, teto_pct: Decimal) -> bool:
    """O preço editável tem teto: desvio acima de `teto_pct` % da tabela exige aprovação."""
    if preco_tabela <= 0:
        return True
    return abs(preco - preco_tabela) / preco_tabela * 100 > teto_pct
