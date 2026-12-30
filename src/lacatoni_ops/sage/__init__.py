"""Módulo sage: leitura do Sage 100c (sync) e a fila de escrita que a Bridge executa (PE-201/202)."""
from .bridge import (
    CONTRATO,
    LEASE,
    MAX_TENTATIVAS,
    ItemLido,
    LeaseRecusado,
    alertas_da_bridge,
    confirmar_comando,
    expirar_leases,
    falhar_comando,
    heartbeat,
    marcar_executando,
    obter_comando,
    registar_leitura,
    renovar_lease,
)
from .comandos import (
    FLAG_ESCRITA,
    Sincronizacao,
    bloqueio_do_registo,
    sincronizar_comandos,
    sincronizar_pendentes,
)
from .dispositivos import (
    Dispositivo,
    autenticar_dispositivo,
    criar_dispositivo,
    listar_dispositivos,
    registar_heartbeat,
    revogar_dispositivo,
    rodar_token,
)
from .falhados import ComandoFalhado, comandos_falhados, repetir_comando
from .indicadores import divergencias_das_encomendas, resultado_dos_comandos
from .leitura import ARTIGOS_SQL, CLIENTES_SQL, LeitorSage, LeitorSQL, SageError, assert_read_only
from .ligacao import cadeia_de_ligacao, leitor_do_ambiente
from .sync import (
    alertas_do_sage,
    atraso_minutos,
    desatualizado,
    sincronizar_artigos,
    sincronizar_clientes,
)

__all__ = ["CONTRATO", "ComandoFalhado", "comandos_falhados", "repetir_comando", "FLAG_ESCRITA", "divergencias_das_encomendas", "resultado_dos_comandos", "LEASE", "MAX_TENTATIVAS", "Dispositivo", "ItemLido", "LeaseRecusado",
           "Sincronizacao", "alertas_da_bridge", "autenticar_dispositivo", "bloqueio_do_registo", "confirmar_comando",
           "criar_dispositivo", "expirar_leases", "falhar_comando", "heartbeat", "listar_dispositivos",
           "marcar_executando", "obter_comando", "registar_heartbeat", "registar_leitura", "renovar_lease", "revogar_dispositivo",
           "rodar_token", "sincronizar_comandos", "sincronizar_pendentes",
           "ARTIGOS_SQL", "CLIENTES_SQL", "LeitorSQL", "LeitorSage", "SageError", "alertas_do_sage", "assert_read_only",
           "atraso_minutos", "cadeia_de_ligacao",
           "desatualizado", "leitor_do_ambiente", "sincronizar_artigos", "sincronizar_clientes"]
