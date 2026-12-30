"""Interpretação de mensagens (F3 e F4): porta do LLM, contrato de saída, validação determinística, veto, custos
e revisão por uma pessoa. Só se vê com a flag `llm.assistido` ligada: no shadow nada disto é visível."""
from .contrato import Intent, OperacaoSugerida, PersonalizacaoSugerida, Sugestao, esquema, ler_sugestao
from .contrato_pedido import ExtracaoPedido, LinhaPedido, QuantidadeTamanho, esquema_pedido, ler_extracao
from .custos import (
    EstadoOrcamento,
    Limites,
    OrcamentoEsgotado,
    PrecoModelo,
    apagar_interpretacoes_antigas,
    custo_por_email,
    estado_orcamento,
)
from .gemini import InterpretadorGemini, PlanoGemini, QuotaGemini, gemini_do_ambiente
from .mensagens import interpretar_ingerida, recalcular
from .pedido import FLAG_AGENTE, Indisponivel, ResultadoExtracao, extrair_pedido, montar_pedido_novo
from .porta import (
    VERSAO_PROMPT,
    ErroDoFornecedor,
    FornecedorIndisponivel,
    InterpretadorFalso,
    InterpretadorMensagens,
    LimitadorConcorrencia,
    PedidoInterpretacao,
    QuotaDiariaEsgotada,
    RespostaFornecedor,
)
from .pseudonimos import Pseudonimizador, pseudonimizar, repor
from .quota import QuotaPartilhada, apagar_quota_antiga
from .revisao import (
    FLAG_ASSISTIDO,
    DecisaoItem,
    Decisoes,
    ResultadoAplicar,
    RevisaoSugestao,
    abrir_sugestao,
    aplicar_sugestao,
    aprovar_sugestao,
    assistido_ligado,
    fechar_sugestao,
    listar_sugestoes,
    marcar_obsoleta,
    pre_visualizar_sugestao,
    proposta_da_sugestao,
    registar_erro_escapado,
    rejeitar_sugestao,
    responder_ao_cliente,
    sugestoes_da_proposta,
    valores_por_confirmar,
)
from .servico import Interpretacao, SugestaoObsoleta, interpretar_mensagem, verificar_base_vigente
from .validacao import Relatorio, ResultadoOperacao, validar
from .veto import recall_aprovacao, texto_proprio, vetos_de_aprovacao, vetos_do_texto

__all__ = [
    "FLAG_AGENTE", "ExtracaoPedido", "Indisponivel", "LinhaPedido", "QuantidadeTamanho", "ResultadoExtracao",
    "esquema_pedido", "extrair_pedido", "ler_extracao", "montar_pedido_novo",
    "InterpretadorGemini", "PlanoGemini", "QuotaDiariaEsgotada", "QuotaGemini", "QuotaPartilhada", "apagar_quota_antiga", "gemini_do_ambiente",
    "VERSAO_PROMPT", "ErroDoFornecedor", "EstadoOrcamento", "FornecedorIndisponivel", "Intent", "Interpretacao",
    "InterpretadorFalso", "InterpretadorMensagens", "LimitadorConcorrencia", "Limites", "OperacaoSugerida",
    "OrcamentoEsgotado", "PedidoInterpretacao", "PersonalizacaoSugerida", "PrecoModelo", "Pseudonimizador",
    "Relatorio", "RespostaFornecedor", "ResultadoOperacao", "Sugestao", "SugestaoObsoleta",
    "apagar_interpretacoes_antigas", "custo_por_email", "esquema", "estado_orcamento", "interpretar_ingerida",
    "interpretar_mensagem", "ler_sugestao", "pseudonimizar", "recalcular", "recall_aprovacao", "repor",
    "FLAG_ASSISTIDO", "DecisaoItem", "Decisoes", "ResultadoAplicar", "RevisaoSugestao", "abrir_sugestao", "aplicar_sugestao",
    "aprovar_sugestao", "assistido_ligado", "fechar_sugestao", "listar_sugestoes", "marcar_obsoleta", "pre_visualizar_sugestao",
    "proposta_da_sugestao", "registar_erro_escapado", "rejeitar_sugestao", "responder_ao_cliente",
    "sugestoes_da_proposta", "valores_por_confirmar",
    "texto_proprio", "validar", "verificar_base_vigente", "vetos_de_aprovacao", "vetos_do_texto",
]
