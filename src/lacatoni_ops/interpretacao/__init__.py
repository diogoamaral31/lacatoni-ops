"""Interpretação de mensagens (F3): porta do LLM, contrato de saída, validação determinística, veto e
custos. No shadow nada disto é visível ao comercial: não há rotas nem ecrãs."""
from .contrato import Intent, OperacaoSugerida, PersonalizacaoSugerida, Sugestao, esquema, ler_sugestao
from .custos import (
    EstadoOrcamento,
    Limites,
    OrcamentoEsgotado,
    PrecoModelo,
    apagar_interpretacoes_antigas,
    custo_por_email,
    estado_orcamento,
)
from .mensagens import interpretar_ingerida, recalcular
from .porta import (
    VERSAO_PROMPT,
    ErroDoFornecedor,
    FornecedorIndisponivel,
    InterpretadorFalso,
    InterpretadorMensagens,
    LimitadorConcorrencia,
    PedidoInterpretacao,
    RespostaFornecedor,
)
from .pseudonimos import Pseudonimizador, pseudonimizar, repor
from .servico import Interpretacao, SugestaoObsoleta, interpretar_mensagem, verificar_base_vigente
from .validacao import Relatorio, ResultadoOperacao, validar
from .veto import recall_aprovacao, texto_proprio, vetos_de_aprovacao, vetos_do_texto

__all__ = [
    "VERSAO_PROMPT", "ErroDoFornecedor", "EstadoOrcamento", "FornecedorIndisponivel", "Intent", "Interpretacao",
    "InterpretadorFalso", "InterpretadorMensagens", "LimitadorConcorrencia", "Limites", "OperacaoSugerida",
    "OrcamentoEsgotado", "PedidoInterpretacao", "PersonalizacaoSugerida", "PrecoModelo", "Pseudonimizador",
    "Relatorio", "RespostaFornecedor", "ResultadoOperacao", "Sugestao", "SugestaoObsoleta",
    "apagar_interpretacoes_antigas", "custo_por_email", "esquema", "estado_orcamento", "interpretar_ingerida",
    "interpretar_mensagem", "ler_sugestao", "pseudonimizar", "recalcular", "recall_aprovacao", "repor",
    "texto_proprio", "validar", "verificar_base_vigente", "vetos_de_aprovacao", "vetos_do_texto",
]
