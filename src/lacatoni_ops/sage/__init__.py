"""Módulo sage: leitura do Sage 100c (sync) e, na F2, a outbox de escrita via Bridge."""
from .leitura import ARTIGOS_SQL, CLIENTES_SQL, LeitorSage, LeitorSQL, SageError, assert_read_only
from .ligacao import cadeia_de_ligacao, leitor_do_ambiente
from .sync import (
    alertas_do_sage,
    atraso_minutos,
    desatualizado,
    sincronizar_artigos,
    sincronizar_clientes,
)

__all__ = ["ARTIGOS_SQL", "CLIENTES_SQL", "LeitorSQL", "LeitorSage", "SageError", "alertas_do_sage", "assert_read_only",
           "atraso_minutos", "cadeia_de_ligacao",
           "desatualizado", "leitor_do_ambiente", "sincronizar_artigos", "sincronizar_clientes"]
