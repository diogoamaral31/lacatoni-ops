-- Fila de jobs (ADR-23): Postgres com SKIP LOCKED.
CREATE TABLE job (
    id            bigserial PRIMARY KEY,
    fila          text        NOT NULL,
    chave         text,                       -- agrupa jobs (ex.: caixa de email)
    payload       jsonb       NOT NULL DEFAULT '{}',
    estado        text        NOT NULL DEFAULT 'pendente'
                  CHECK (estado IN ('pendente', 'a_correr', 'concluido', 'falhado')),
    tentativas    int         NOT NULL DEFAULT 0,
    max_tentativas int        NOT NULL DEFAULT 5,
    disponivel_em timestamptz NOT NULL DEFAULT now(),
    lease_ate     timestamptz,
    erro          text,
    criado_em     timestamptz NOT NULL DEFAULT now(),
    atualizado_em timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX job_elegivel_idx ON job (fila, disponivel_em) WHERE estado = 'pendente';
CREATE INDEX job_lease_idx ON job (lease_ate) WHERE estado = 'a_correr';
-- Um só job ativo por chave de caixa (arquitetura 3.5, caixa_email).
CREATE UNIQUE INDEX job_ativo_por_chave_uq ON job (fila, chave)
    WHERE chave IS NOT NULL AND estado IN ('pendente', 'a_correr');

-- Feature flags (ex.: sku.aprovacao_humana, D17).
CREATE TABLE feature_flag (
    nome          text PRIMARY KEY,
    ativa         boolean     NOT NULL,
    atualizado_em timestamptz NOT NULL DEFAULT now(),
    atualizado_por text       NOT NULL
);
INSERT INTO feature_flag (nome, ativa, atualizado_por)
VALUES ('sku.aprovacao_humana', true, 'sistema');
