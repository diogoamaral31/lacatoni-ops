"""Os estados de um pedido do agente (ADR-0007) e as filas. Depois de `confirmado`, a fase calcula-se (PE-609)."""
from __future__ import annotations

from enum import StrEnum

FILA_EXTRAIR = "agente.extrair"
FILA_RESOLVER = "agente.resolver"


class EstadoPedido(StrEnum):
    POR_CLASSIFICAR = "por_classificar"
    NAO_PEDIDO = "nao_pedido"
    POR_RESOLVER = "por_resolver"
    RASCUNHO_PRONTO = "rascunho_pronto"
    CONFIRMADO = "confirmado"
    DESCARTADO = "descartado"
    FALHOU = "falhou"


# Trabalho pendente do comercial (distribuição, PE-615)
PENDENTES = (EstadoPedido.POR_CLASSIFICAR, EstadoPedido.POR_RESOLVER, EstadoPedido.RASCUNHO_PRONTO)
