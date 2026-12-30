"""Módulo comercial: propostas, versões imutáveis, diff e máquina de estados.
Ver docs/ARQUITETURA-PRE-ENCOMENDA.md, secções 3 e 4. API pública: só o que se exporta aqui."""
from .clientes import (
    ClienteSage,
    PrefixosCliente,
    ResultadoImportacao,
    adicionar_contacto,
    adicionar_dominio,
    cliente_sem_codigo_sage,
    clientes_sem_codigo_sage,
    contacto_pode_aprovar,
    contactos_do_cliente,
    definir_prefixos_do_cliente,
    importar_clientes,
    prefixos_do_cliente,
    prefixos_dos_clientes,
    sugerir_clientes_por_email,
    sugerir_clientes_por_emails,
)
from .diff import (
    Diff,
    LinhaAlterada,
    LinhaSnapshot,
    Personalizacao,
    aplicar,
    diff,
    renderizar_texto,
)
from .edicao import (
    AlteracaoLinha,
    ConflitoEdicao,
    abrir_edicao,
    adicionar_grelha,
    aplicar_alteracoes,
    editar_linha,
    remover_linha,
    revisao_da_versao,
    skus_das_variantes,
    trocar_pedido_artigo,
)
from .estados import (
    ESTADOS_DECIDIDOS,
    TRANSICOES_PROPOSTA,
    TRANSICOES_VERSAO,
    EstadoProposta,
    EstadoVersao,
    FactosExternos,
    FactosProposta,
    PoliticaComando,
    TipoVersao,
    TransicaoInvalida,
    estado_proposta,
    politica_comando_em_voo,
    tipo_versao,
    validar_regresso,
    validar_transicao_proposta,
    validar_transicao_versao,
)
from .eventos import emitir_evento
from .geracao import (
    ErrosGeracao,
    VerificacaoPendente,
    corrigir_artigo,
    gerar_skus_da_versao,
    validar_skus_das_versoes,
)
from .personalizacoes import (
    Aviso,
    Divergencia,
    RelatorioPersonalizacoes,
    validar_personalizacoes,
)
from .praticados import preco_praticado, registar_preco_praticado
from .precos import (
    ImportacaoInvalida,
    PrecoRequerAprovacao,
    PrecoSugerido,
    PreVisualizacao,
    aplicar_preco_de_tabela,
    definir_preco_linha,
    importar_precos,
    pre_visualizar,
    preco_para,
)
from .repo import adicionar_linha, carregar_factos, carregar_factos_em_lote, carregar_snapshot, diff_versoes
from .resposta import (
    RespostaCliente,
    ResultadoResposta,
    TipoResposta,
    VersaoNaoResolvida,
    diff_para_decisao,
    registar_resposta,
    resolver_versao,
    versao_anterior,
)
from .sage_doc import (
    limpar_erro_sage,
    marcar_erro_sage,
    marcar_producao_concluida,
    registar_documento_sage,
    registar_fatura,
)
from .servico import (
    Conflito,
    Decisao,
    ErroComercial,
    ExcecaoAprovacao,
    PropostaRef,
    alteracao_em_curso,
    cancelar_proposta,
    criar_proposta,
    criar_versao,
    decidir_versao,
    desistir_alteracao,
    enviar_versao,
    estado_proposta_db,
    pedir_alteracao,
)

__all__ = [
    "limpar_erro_sage", "marcar_erro_sage", "marcar_producao_concluida", "registar_documento_sage", "registar_fatura",
    "PrefixosCliente", "definir_prefixos_do_cliente", "prefixos_do_cliente", "prefixos_dos_clientes",
    "RespostaCliente", "ResultadoResposta", "TipoResposta", "VersaoNaoResolvida", "diff_para_decisao",
    "registar_resposta", "resolver_versao", "versao_anterior", "trocar_pedido_artigo",
    "ErrosGeracao", "VerificacaoPendente", "corrigir_artigo", "validar_skus_das_versoes", "gerar_skus_da_versao",
    "carregar_factos_em_lote", "ConflitoEdicao", "abrir_edicao", "adicionar_grelha", "editar_linha", "skus_das_variantes", "AlteracaoLinha", "aplicar_alteracoes", "remover_linha", "revisao_da_versao",
    "Aviso", "Divergencia", "ImportacaoInvalida", "PreVisualizacao", "PrecoRequerAprovacao",
    "PrecoSugerido", "RelatorioPersonalizacoes", "aplicar_preco_de_tabela", "definir_preco_linha",
    "importar_precos", "pre_visualizar", "preco_para", "validar_personalizacoes",
    "preco_praticado", "registar_preco_praticado",
    "ClienteSage", "ResultadoImportacao", "adicionar_contacto", "adicionar_dominio",
    "cliente_sem_codigo_sage", "contactos_do_cliente", "clientes_sem_codigo_sage", "contacto_pode_aprovar",
    "importar_clientes", "sugerir_clientes_por_email", "sugerir_clientes_por_emails",
    "ESTADOS_DECIDIDOS", "TRANSICOES_PROPOSTA", "TRANSICOES_VERSAO", "Conflito", "Decisao",
    "Diff", "ErroComercial", "EstadoProposta", "EstadoVersao", "ExcecaoAprovacao",
    "FactosExternos", "FactosProposta", "LinhaAlterada", "LinhaSnapshot", "Personalizacao",
    "PoliticaComando", "PropostaRef", "TipoVersao", "TransicaoInvalida", "adicionar_linha",
    "aplicar", "cancelar_proposta", "carregar_factos", "carregar_snapshot", "criar_proposta",
    "criar_versao", "decidir_versao", "diff", "diff_versoes", "emitir_evento", "enviar_versao",
    "estado_proposta", "estado_proposta_db", "pedir_alteracao", "politica_comando_em_voo",
    "alteracao_em_curso", "desistir_alteracao", "validar_regresso",
    "renderizar_texto", "tipo_versao", "validar_transicao_proposta", "validar_transicao_versao",
]
