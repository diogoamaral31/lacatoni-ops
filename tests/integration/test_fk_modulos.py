"""PE-007/PE-103: uma FK entre módulos só é permitida se a dependência estiver declarada."""
from __future__ import annotations

import psycopg
import pytest

from tests.unit.test_architecture import DEPENDENCIES, SHARED

pytestmark = pytest.mark.db

TABELA_MODULO = {
    "job": "platform", "worker_batimento": "platform", "feature_flag": "platform", "utilizador": "platform",
    "utilizador_papel": "platform", "sessao": "platform", "convite": "platform", "desafio_login": "platform", "codigo_recuperacao": "platform", "tentativa_login": "platform", "login_pendente": "platform", "auditoria": "platform", "schema_migration": "platform",
    "sku": "catalogo", "pedido_artigo": "catalogo",
    "cliente": "comercial", "proposta_sequencia": "comercial", "proposta": "comercial",
    "proposta_versao": "comercial", "proposta_linha": "comercial", "personalizacao": "comercial",
    "linha_sku": "comercial", "proposta_sage_doc": "comercial", "evento": "comercial",
    "contacto_cliente": "comercial", "cliente_dominio": "comercial",
    "molde": "catalogo", "malha": "catalogo", "cor": "catalogo", "tamanho": "catalogo",
    "prefixo": "catalogo", "artigo_sage": "catalogo",
    "sage_sync": "sage", "sage_comando": "sage", "sage_comando_dependencia": "sage", "sage_dispositivo": "sage",
    "sage_leitura": "sage", "proposta_em_curso": "adocao", "uso_semana": "adocao", "proposta_sage_erro": "comercial", "proposta_producao_concluida": "comercial", "ordem_producao": "producao", "ordem_item": "producao", "operacao": "producao", "movimento_producao": "producao", "sage_heartbeat": "sage",
    "tabela_preco": "comercial", "preco": "comercial", "preco_praticado": "comercial", "cliente_prefixo": "comercial",
    "pesquisa_artigo": "catalogo", "artigo_pai": "catalogo", "artigo_malha": "catalogo",
    "artigo_cor": "catalogo", "notificacao": "comunicacao", "envio_versao": "comunicacao", "design_tarefa": "design", "design_anexo": "design",
    "kpi_baseline": "kpi", "kpi_verificacao": "kpi", "mapeamento_csv": "ingestao", "interpretacao": "interpretacao", "caixa_email": "ingestao", "caixa_pasta": "ingestao", "mensagem": "ingestao", "mensagem_caixa": "ingestao", "mensagem_anexo": "ingestao", "associacao_erro": "ingestao", "llm_uso": "interpretacao", "llm_quota": "interpretacao", "pedido_agente": "agente", "pedido_agente_linha": "agente", "molde_tamanho": "catalogo", "notificacao_inapp": "comunicacao", "notificacao_email": "comunicacao", "sugestao_decisao": "interpretacao", "sugestao_erro": "interpretacao", "sugestao_resposta": "interpretacao", "preferencia_canal": "comunicacao", "pipeline_limiar": "pipeline", "maquete": "design", "maquete_alteracao": "design", "versao_maquete": "design",
}


def test_every_table_belongs_to_a_module(conn: psycopg.Connection) -> None:
    tabelas = {r[0] for r in conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
    assert tabelas <= set(TABELA_MODULO), f"tabelas sem módulo: {tabelas - set(TABELA_MODULO)}"


def test_foreign_keys_only_follow_declared_dependencies(conn: psycopg.Connection) -> None:
    fks = conn.execute(
        "SELECT conrelid::regclass::text, confrelid::regclass::text FROM pg_constraint "
        "WHERE contype = 'f'").fetchall()
    assert fks
    violacoes = []
    for origem, destino in fks:
        mo, md = TABELA_MODULO[origem], TABELA_MODULO[destino]
        if mo == md or md in SHARED:
            continue
        if mo in SHARED or md not in DEPENDENCIES[mo]:
            violacoes.append(f"{origem} ({mo}) -> {destino} ({md})")
    assert not violacoes, violacoes


def test_every_foreign_key_column_is_indexed(conn: psycopg.Connection) -> None:
    rows = conn.execute("""
        SELECT c.conrelid::regclass::text, a.attname FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
        WHERE c.contype = 'f' AND NOT EXISTS (
            SELECT 1 FROM pg_index i WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1])
    """).fetchall()
    assert not rows, f"FK sem índice: {rows}"
