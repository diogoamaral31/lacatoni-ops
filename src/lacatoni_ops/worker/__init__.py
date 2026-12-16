"""PE-117: o trabalho periódico fora dos pedidos HTTP. Correr com `python -m lacatoni_ops.worker`."""
from .ciclo import ResultadoCiclo, ciclo

__all__ = ["ResultadoCiclo", "ciclo"]
