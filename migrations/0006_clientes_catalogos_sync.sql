-- PE-101 (contactos), PE-102 (catálogos de codificação), PE-122 (artigos do Sage e estado do sync).

-- ---- comercial: contactos e domínios (C05, C18)
CREATE TABLE contacto_cliente (
    id           bigserial PRIMARY KEY,
    cliente_id   bigint  NOT NULL REFERENCES cliente(id),
    nome         text    NOT NULL,
    email        text    NOT NULL CHECK (email = lower(email) AND email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'),
    papel        text    NOT NULL DEFAULT 'outro'
                 CHECK (papel IN ('comprador', 'aprovador', 'financeiro', 'design', 'outro')),
    pode_aprovar boolean NOT NULL DEFAULT false,
    ativo        boolean NOT NULL DEFAULT true,
    UNIQUE (cliente_id, email)
);
CREATE INDEX contacto_email_idx ON contacto_cliente (email);

CREATE TABLE cliente_dominio (
    id         bigserial PRIMARY KEY,
    cliente_id bigint NOT NULL REFERENCES cliente(id),
    dominio    text   NOT NULL CHECK (dominio = lower(dominio) AND dominio !~ '[@[:space:]]'),
    UNIQUE (cliente_id, dominio)
);
CREATE INDEX cliente_dominio_dom_idx ON cliente_dominio (dominio);

-- ---- catalogo: valores dos segmentos do SKU (arquitetura 3.3). Nunca se apagam: desativam-se.
CREATE FUNCTION catalogo_sem_apagar() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% não se apaga: desative (ativo = false)', TG_TABLE_NAME;
END $$;

CREATE TABLE molde (
    id     bigserial PRIMARY KEY,
    codigo text NOT NULL UNIQUE CHECK (codigo ~ '^[0-9]{3}$'),
    nome   text NOT NULL,
    ativo  boolean NOT NULL DEFAULT true
);
CREATE TABLE malha (
    id     bigserial PRIMARY KEY,
    codigo text NOT NULL UNIQUE CHECK (codigo ~ '^[A-Z0-9]{2}$'),
    nome   text NOT NULL,
    -- substitui a regra antiga "CO = corte" (produção): o roteiro vem do catálogo
    processo_padrao text NOT NULL DEFAULT 'outro'
        CHECK (processo_padrao IN ('corte', 'sublimado', 'merchandise', 'emblema', 'transfer', 'outro')),
    ativo  boolean NOT NULL DEFAULT true
);
CREATE TABLE cor (
    id     bigserial PRIMARY KEY,
    codigo text NOT NULL UNIQUE CHECK (codigo ~ '^[A-Z0-9]{2}$'),
    nome   text NOT NULL,
    ativo  boolean NOT NULL DEFAULT true
);
CREATE TABLE tamanho (
    id     bigserial PRIMARY KEY,
    codigo text NOT NULL UNIQUE CHECK (codigo ~ '^[A-Z0-9]{2}$'),
    nome   text NOT NULL,
    ordem  int  NOT NULL UNIQUE,
    ativo  boolean NOT NULL DEFAULT true
);
-- XX é um catálogo próprio (prefixo de cliente ou de catálogo): não é cliente.codigo (A3).
CREATE TABLE prefixo (
    id        bigserial PRIMARY KEY,
    codigo    text NOT NULL UNIQUE CHECK (codigo ~ '^[A-Z0-9]{2}$'),
    descricao text NOT NULL,
    ativo     boolean NOT NULL DEFAULT true
);
CREATE TRIGGER molde_no_delete BEFORE DELETE ON molde FOR EACH ROW EXECUTE FUNCTION catalogo_sem_apagar();
CREATE TRIGGER malha_no_delete BEFORE DELETE ON malha FOR EACH ROW EXECUTE FUNCTION catalogo_sem_apagar();
CREATE TRIGGER cor_no_delete BEFORE DELETE ON cor FOR EACH ROW EXECUTE FUNCTION catalogo_sem_apagar();
CREATE TRIGGER tamanho_no_delete BEFORE DELETE ON tamanho FOR EACH ROW EXECUTE FUNCTION catalogo_sem_apagar();
CREATE TRIGGER prefixo_no_delete BEFORE DELETE ON prefixo FOR EACH ROW EXECUTE FUNCTION catalogo_sem_apagar();

-- ---- catalogo: espelho dos artigos que já existem no Sage (para distinguir reutilização de colisão)
CREATE TABLE artigo_sage (
    codigo    text PRIMARY KEY,
    categoria text NOT NULL,
    ativo     boolean NOT NULL DEFAULT true,
    visto_em  timestamptz NOT NULL DEFAULT now()
);

-- ---- sage: estado das sincronizações (atraso <= 15 min)
CREATE TABLE sage_sync (
    id           bigserial PRIMARY KEY,
    tipo         text NOT NULL CHECK (tipo IN ('artigos', 'clientes')),
    iniciada_em  timestamptz NOT NULL,
    concluida_em timestamptz,
    lidos        int,
    criados      int,
    desativados  int,
    erro         text
);
CREATE INDEX sage_sync_tipo_idx ON sage_sync (tipo, concluida_em);

GRANT SELECT, INSERT, UPDATE ON contacto_cliente, cliente_dominio, molde, malha, cor, tamanho,
    prefixo, artigo_sage, sage_sync TO lacatoni_app;
GRANT DELETE ON contacto_cliente, cliente_dominio TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
