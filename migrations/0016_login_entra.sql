-- PE-008 / ADR-0001: login com a conta Microsoft (Entra) e sessões no servidor.

-- o identificador imutável da conta Microsoft; fica preso ao utilizador no primeiro login
ALTER TABLE utilizador ADD COLUMN entra_oid text;
CREATE UNIQUE INDEX utilizador_entra_oid_uq ON utilizador (entra_oid);
CREATE UNIQUE INDEX utilizador_email_lower_uq ON utilizador (lower(email));

-- guarda-se só o hash do testemunho: uma cópia da base não dá sessões
CREATE TABLE sessao (
    token_hash    text PRIMARY KEY,
    utilizador_id bigint NOT NULL REFERENCES utilizador(id),
    criada_em     timestamptz NOT NULL DEFAULT now(),
    expira_em     timestamptz NOT NULL
);
CREATE INDEX sessao_utilizador_idx ON sessao (utilizador_id);

-- entre o redirect para a Microsoft e o regresso; uso único, 10 minutos
CREATE TABLE login_pendente (
    state_hash text PRIMARY KEY,
    nonce      text NOT NULL,
    verifier   text NOT NULL,
    criada_em  timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT, DELETE ON sessao, login_pendente TO lacatoni_app;
