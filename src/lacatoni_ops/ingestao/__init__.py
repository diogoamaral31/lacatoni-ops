"""Ingestão (F3): caixas de correio, correlação, triagem e extração determinística de anexos."""
from .autenticacao import autenticar
from .correlacao import Correlacao, correlacionar
from .csv_extrator import CsvRecusado, extrair_csv, ler_csv
from .fonte import (
    CaixaIndisponivel,
    CursorExpirado,
    FonteCorreio,
    FonteFalsa,
    Lote,
    MensagemBruta,
    email_falso,
)
from .imap import FonteIMAP, fonte_imap_do_ambiente
from .importacao import Grupo, PreVisualizacao, importar_csv, pre_visualizar_csv
from .ingestao import (
    ResultadoIngestao,
    adicionar_caixa,
    erros_de_ingestao,
    ingerir_caixa,
    ingerir_todas,
)
from .mapeamentos import extrair_csv_do_cliente, guardar_mapeamento, mapeamento_de
from .mime import texto_de_html
from .pdf import LimitesPdf, ResultadoPdf, extrair_pdf, linhas_de_tabelas
from .retencao import apagar_mensagens_antigas
from .tabelas import (
    CAMPOS,
    ErroLinha,
    Extracao,
    LinhaExtraida,
    Mapeamento,
    extrair_linhas,
    reconhecer,
)
from .triagem import (
    ItemTriagem,
    MensagemVisivel,
    associar,
    criar_proposta_de_mensagem,
    descartar,
    listar_triagem,
    mensagens_visiveis,
    recuperar,
)

__all__ = [
    "FonteIMAP", "fonte_imap_do_ambiente", "Grupo", "PreVisualizacao", "importar_csv", "pre_visualizar_csv",
    "CAMPOS", "CaixaIndisponivel", "Correlacao", "CsvRecusado", "CursorExpirado", "ErroLinha", "Extracao",
    "FonteCorreio", "FonteFalsa", "ItemTriagem", "LimitesPdf", "LinhaExtraida", "Lote", "Mapeamento",
    "MensagemBruta", "ResultadoIngestao", "ResultadoPdf", "adicionar_caixa", "apagar_mensagens_antigas", "associar", "autenticar",
    "correlacionar", "criar_proposta_de_mensagem", "descartar", "email_falso", "erros_de_ingestao",
    "extrair_csv", "extrair_csv_do_cliente", "extrair_linhas", "extrair_pdf", "guardar_mapeamento", "ler_csv",
    "ingerir_caixa", "ingerir_todas", "linhas_de_tabelas", "listar_triagem", "mapeamento_de", "reconhecer",
    "MensagemVisivel", "mensagens_visiveis", "recuperar", "texto_de_html",
]
