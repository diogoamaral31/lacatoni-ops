-- PE-008: utilizadores, papéis e auditoria só de acréscimo.
CREATE TABLE utilizador (
    id        bigserial PRIMARY KEY,
    email     text    NOT NULL UNIQUE,
    nome      text    NOT NULL,
    ativo     boolean NOT NULL DEFAULT true,
    criado_em timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE utilizador_papel (
    utilizador_id bigint NOT NULL REFERENCES utilizador(id),
    papel text NOT NULL CHECK (papel IN
        ('comercial', 'design', 'validador_sku', 'planeamento', 'administracao')),
    PRIMARY KEY (utilizador_id, papel)
);

CREATE TABLE auditoria (
    id            bigserial PRIMARY KEY,
    ocorrido_em   timestamptz NOT NULL DEFAULT now(),
    utilizador_id bigint REFERENCES utilizador(id),  -- NULL = evento do sistema
    acao          text  NOT NULL,
    objeto_tipo   text  NOT NULL,
    objeto_id     text  NOT NULL,
    dados         jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX auditoria_objeto_idx ON auditoria (objeto_tipo, objeto_id);

-- Imutável para todos, incluindo o dono da tabela.
CREATE FUNCTION auditoria_imutavel() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'auditoria é só de acréscimo (% recusado)', TG_OP;
END $$;
CREATE TRIGGER auditoria_no_update_delete BEFORE UPDATE OR DELETE ON auditoria
    FOR EACH ROW EXECUTE FUNCTION auditoria_imutavel();
CREATE TRIGGER auditoria_no_truncate BEFORE TRUNCATE ON auditoria
    FOR EACH STATEMENT EXECUTE FUNCTION auditoria_imutavel();

-- Conta da aplicação: não é dona das tabelas e só pode inserir/ler a auditoria.
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'lacatoni_app') THEN
        CREATE ROLE lacatoni_app NOLOGIN;  -- em produção: LOGIN com palavra-passe do cofre
    END IF;
END $$;
GRANT USAGE ON SCHEMA public TO lacatoni_app;
GRANT SELECT, INSERT, UPDATE ON utilizador, utilizador_papel, job, feature_flag TO lacatoni_app;
GRANT DELETE ON utilizador_papel, job TO lacatoni_app;
GRANT SELECT, INSERT ON auditoria TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
