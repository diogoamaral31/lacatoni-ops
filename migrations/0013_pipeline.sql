-- PE-108: limiares de espera por estado (horas úteis) para o realce do pipeline.
CREATE TABLE pipeline_limiar (
    estado         text PRIMARY KEY CHECK (estado IN ('em_preparacao', 'aguarda_design', 'aguarda_cliente',
                                       'a_codificar', 'aguarda_validacao_sku', 'a_registar_sage', 'erro_sage')),
    atencao_h      numeric(8, 1) NOT NULL CHECK (atencao_h > 0),
    critico_h      numeric(8, 1) NOT NULL,
    atualizado_por bigint REFERENCES utilizador(id),
    atualizado_em  timestamptz NOT NULL DEFAULT now(),
    CHECK (critico_h > atencao_h)
);
CREATE INDEX pipeline_limiar_por_idx ON pipeline_limiar (atualizado_por);
INSERT INTO pipeline_limiar (estado, atencao_h, critico_h) VALUES
    ('em_preparacao', 24, 72), ('aguarda_design', 16, 40), ('aguarda_cliente', 48, 120),
    ('a_codificar', 8, 24), ('aguarda_validacao_sku', 8, 24), ('a_registar_sage', 4, 16),
    ('erro_sage', 2, 8);
GRANT SELECT, INSERT, UPDATE ON pipeline_limiar TO lacatoni_app;
-- suporta "último evento da proposta" no pipeline. Sem CONCURRENTLY porque a migração corre numa só
-- transação; a tabela `evento` ainda é pequena (ver docs/TODO-BLOQUEADOS.md §3.0000000).
CREATE INDEX IF NOT EXISTS evento_proposta_quando_idx ON evento (proposta_id, ocorrido_em DESC);
