"""Módulo produção (ADR-0006): encomendas de produção a partir da versão aprovada, carteira por área e fecho que
deixa a proposta pronta a faturar."""
from .roteiros import AREAS, NOMES, ROTEIROS, passos, roteiro
from .servico import (
    Movimento,
    Operacao,
    Ordem,
    carteira,
    concluir,
    lancar,
    lancar_pendentes,
    mover,
    movimentos,
    operacoes,
    ordens,
    pendentes_por_area,
    proposta_de,
    reverter,
)

__all__ = ["AREAS", "NOMES", "ROTEIROS", "Movimento", "Operacao", "Ordem", "carteira", "concluir", "lancar",
           "lancar_pendentes", "movimentos", "mover", "operacoes", "ordens", "passos", "pendentes_por_area", "proposta_de", "reverter",
           "roteiro"]
