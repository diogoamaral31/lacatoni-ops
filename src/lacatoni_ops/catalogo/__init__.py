"""Módulo catálogo: segmentos de codificação, artigos do Sage e (PE-114) gerador de SKU."""
from .artigos_sage import (
    ArtigoSage,
    codigo_existe_no_sage,
    importar_artigos,
    skus_da_app_sem_artigo_sage,
)
from .catalogos import (
    CATALOGOS,
    PROCESSOS,
    adicionar_valor,
    carregar_de_analise,
    definir_ativo,
    segmentos_em_falta,
    taxa_decomposicao,
    valores_ativos,
)
from .codigos import Analise, Classificacao, Segmentos, analisar, classificar, decompor, montar
from .gerador import (
    Catalogos,
    EntradaSku,
    ErroGeracao,
    Existente,
    NivelNovo,
    Resultado,
    aa_da_aprovacao,
    gerar,
)
from .manutencao import atualizar_valor, criar_valor, listar_valores, mudar_ativo
from .moldes import (
    codigo_da_variante,
    codigos_dos_skus,
    definir_tamanhos_do_molde,
    tamanhos_do_molde,
    variantes_do_artigo,
)
from .nomes import Nomes, normalizar
from .pesquisa import (
    Candidato,
    MotivoEmFalta,
    PesquisaRegistada,
    criar_pedido_artigo,
    pesquisar_artigos,
    pesquisar_e_registar,
)
from .registo import (
    FLAG_GUARDRAIL,
    KN4,
    AcaoValidacao,
    ConflitoCatalogo,
    CriterioGuardrail,
    DadosPedido,
    carregar_catalogos,
    carregar_existentes,
    codigos_dos_niveis,
    codigos_rejeitados,
    corrigir_pedido_artigo,
    criterio_guardrail,
    dados_pedido,
    desligar_guardrail,
    garantir_molde,
    garantir_sku,
    kn4,
    ligar_guardrail,
    materializar,
    proximo_molde,
    validar_skus,
)

__all__ = [
    "codigos_rejeitados", "corrigir_pedido_artigo",
    "codigo_da_variante", "codigos_dos_skus", "definir_tamanhos_do_molde", "tamanhos_do_molde", "variantes_do_artigo",
    "atualizar_valor", "criar_valor", "listar_valores", "mudar_ativo",
    "FLAG_GUARDRAIL", "KN4", "AcaoValidacao", "Catalogos", "ConflitoCatalogo", "CriterioGuardrail", "DadosPedido", "dados_pedido",
    "EntradaSku", "ErroGeracao", "Existente", "NivelNovo", "Resultado", "aa_da_aprovacao",
    "carregar_catalogos", "carregar_existentes", "codigos_dos_niveis", "criterio_guardrail",
    "desligar_guardrail", "garantir_molde", "garantir_sku", "gerar", "kn4", "ligar_guardrail", "materializar", "proximo_molde",
    "validar_skus",
    "Nomes", "normalizar",
    "Candidato", "MotivoEmFalta", "PesquisaRegistada", "criar_pedido_artigo", "pesquisar_artigos",
    "pesquisar_e_registar",
    "CATALOGOS", "PROCESSOS", "Analise", "ArtigoSage", "Classificacao", "Segmentos",
    "adicionar_valor", "analisar", "carregar_de_analise", "classificar", "codigo_existe_no_sage",
    "decompor", "definir_ativo", "importar_artigos", "montar", "segmentos_em_falta",
    "skus_da_app_sem_artigo_sage", "taxa_decomposicao", "valores_ativos",
]
