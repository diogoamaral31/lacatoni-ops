-- PE-305: mapeamento de colunas CSV confirmado por cliente.
CREATE TABLE mapeamento_csv (
    id             bigserial PRIMARY KEY,
    cliente_id     bigint NOT NULL REFERENCES cliente(id),
    assinatura     text   NOT NULL,                 -- hash do cabeçalho normalizado
    colunas        jsonb  NOT NULL,                 -- campo -> posição da coluna
    confirmado_por bigint NOT NULL REFERENCES utilizador(id),
    confirmado_em  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (cliente_id, assinatura)
);
CREATE INDEX mapeamento_csv_por_idx ON mapeamento_csv (confirmado_por);

-- PE-307: sugestão do interpretador sobre uma versão concreta (C16). Invisível ao comercial no shadow.
CREATE TABLE interpretacao (
    id             bigserial PRIMARY KEY,
    proposta_id    bigint NOT NULL REFERENCES proposta(id),
    versao_base_id bigint NOT NULL,
    mensagem_ref   text   NOT NULL,                 -- internetMessageId
    modelo         text   NOT NULL,                 -- snapshot fixo do modelo
    versao_prompt  text   NOT NULL,
    estado         text   NOT NULL CHECK (estado IN ('pendente', 'sem_sugestao', 'obsoleta')),
    motivo         text   NOT NULL DEFAULT '',
    intent         text,
    confianca      numeric(4, 3),
    sugestao       jsonb,                           -- tem dados pessoais: retenção de 90 dias (PE-311)
    relatorio      jsonb,
    criada_em      timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (versao_base_id, proposta_id) REFERENCES proposta_versao (id, proposta_id) ON DELETE CASCADE,
    UNIQUE (mensagem_ref, versao_base_id, modelo, versao_prompt)
);
CREATE INDEX interpretacao_proposta_idx ON interpretacao (proposta_id);
CREATE INDEX interpretacao_versao_idx ON interpretacao (versao_base_id, proposta_id);

GRANT SELECT, INSERT, UPDATE ON mapeamento_csv, interpretacao TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
