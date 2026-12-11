"""Módulo pipeline (PE-108): vista operacional das propostas ativas."""
from .painel import (
    ATIVOS,
    ESPERA_DE,
    Limiar,
    LinhaPipeline,
    Nivel,
    Pagina,
    definir_limiar,
    limiares,
    nivel_de,
    pipeline,
)

__all__ = ["ATIVOS", "ESPERA_DE", "Limiar", "LinhaPipeline", "Nivel", "Pagina", "definir_limiar",
           "limiares", "nivel_de", "pipeline"]
