"""Interpretação de mensagens (F3): porta do LLM, contrato de saída e validação determinística.
No shadow nada disto é visível ao comercial: não há rotas nem ecrãs."""
from .contrato import Intent, OperacaoSugerida, PersonalizacaoSugerida, Sugestao, esquema, ler_sugestao
from .porta import (
    VERSAO_PROMPT,
    ErroDoFornecedor,
    FornecedorIndisponivel,
    InterpretadorFalso,
    InterpretadorMensagens,
    LimitadorConcorrencia,
    PedidoInterpretacao,
)
from .pseudonimos import Pseudonimizador, pseudonimizar, repor
from .servico import Interpretacao, SugestaoObsoleta, interpretar_mensagem, verificar_base_vigente
from .validacao import Relatorio, ResultadoOperacao, validar

__all__ = ["VERSAO_PROMPT", "ErroDoFornecedor", "FornecedorIndisponivel", "Intent", "Interpretacao",
           "InterpretadorFalso", "InterpretadorMensagens", "LimitadorConcorrencia", "OperacaoSugerida",
           "PedidoInterpretacao", "PersonalizacaoSugerida", "Pseudonimizador", "Relatorio",
           "ResultadoOperacao", "Sugestao", "SugestaoObsoleta", "esquema", "interpretar_mensagem",
           "ler_sugestao", "pseudonimizar", "repor", "validar", "verificar_base_vigente"]
