"""O agente de pedidos (ADR-0007): lê os emails que podem ser pedidos novos, extrai as linhas pelo LLM, resolve-as de
forma determinística e deixa um rascunho para o comercial confirmar. Não envia nada. Só cria a proposta quando o
comercial confirma, e em nome dele."""
from .estados import FILA_EXTRAIR, FILA_RESOLVER, PENDENTES, EstadoPedido
from .extracao import passo_extrair
from .pedidos import (
    AlteracaoLinhaPedido,
    ConfirmacaoBloqueada,
    RascunhoDesatualizado,
    agente_ligado,
    confirmar_pedido,
    descartar_pedido,
    editar_rascunho,
    estado_do_pedido,
    ler_pedido,
    listar_pedidos,
    pedidos_das_mensagens,
)
from .resolucao import passo_resolver
from .retencao import apagar_rascunhos_antigos
from .semeador import escolher_comercial, semear

__all__ = ["FILA_EXTRAIR", "FILA_RESOLVER", "PENDENTES", "AlteracaoLinhaPedido", "ConfirmacaoBloqueada", "EstadoPedido",
           "RascunhoDesatualizado", "agente_ligado", "apagar_rascunhos_antigos", "confirmar_pedido", "descartar_pedido",
           "editar_rascunho", "escolher_comercial", "estado_do_pedido", "ler_pedido", "listar_pedidos", "passo_extrair",
           "pedidos_das_mensagens",
           "passo_resolver", "semear"]
