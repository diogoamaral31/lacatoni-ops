-- PE-008 / ADR-0005: login próprio. Palavra-passe para todos; segundo fator (app autenticadora) só para a administração.
-- As colunas e tabelas do login Microsoft (0016) ficam sem uso; retiram-se numa migração de contração.

ALTER TABLE utilizador
    ADD COLUMN senha_hash        text,          -- scrypt com sal; nunca a palavra-passe
    ADD COLUMN senha_definida_em timestamptz,
    ADD COLUMN totp_nonce        text,          -- o segredo da app autenticadora deriva-se deste valor e de uma chave fora da base
    ADD COLUMN totp_ultimo_passo bigint;        -- o mesmo código não serve duas vezes

-- Link de uso único para definir a palavra-passe (conta nova ou acesso perdido). Guarda-se só o hash.
CREATE TABLE convite (
    token_hash    text        PRIMARY KEY,
    utilizador_id bigint      NOT NULL REFERENCES utilizador(id),
    criado_por    bigint      REFERENCES utilizador(id),       -- NULL: linha de comandos
    criado_em     timestamptz NOT NULL DEFAULT now(),
    expira_em     timestamptz NOT NULL,
    usado_em      timestamptz
);
CREATE INDEX convite_utilizador_idx ON convite (utilizador_id) WHERE usado_em IS NULL;
CREATE INDEX convite_criado_por_idx ON convite (criado_por);

-- Entre a palavra-passe certa e o código da app autenticadora: 5 minutos e 5 tentativas.
CREATE TABLE desafio_login (
    token_hash    text        PRIMARY KEY,
    utilizador_id bigint      NOT NULL REFERENCES utilizador(id),
    totp_nonce    text        NOT NULL,
    configurar    boolean     NOT NULL,
    tentativas    int         NOT NULL DEFAULT 0,
    criado_em     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX desafio_login_utilizador_idx ON desafio_login (utilizador_id);

CREATE TABLE codigo_recuperacao (
    utilizador_id bigint      NOT NULL REFERENCES utilizador(id),
    codigo_hash   text        NOT NULL,
    usado_em      timestamptz,
    PRIMARY KEY (utilizador_id, codigo_hash)
);

-- Só as falhas, para o bloqueio temporário; apagam-se ao fim de um dia.
CREATE TABLE tentativa_login (
    id    bigserial   PRIMARY KEY,
    email text        NOT NULL,
    ip    text        NOT NULL,
    em    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tentativa_login_email_idx ON tentativa_login (email, em);
CREATE INDEX tentativa_login_ip_idx ON tentativa_login (ip, em);

GRANT SELECT, INSERT, UPDATE ON convite TO lacatoni_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON desafio_login, codigo_recuperacao TO lacatoni_app;
GRANT SELECT, INSERT, DELETE ON tentativa_login TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
