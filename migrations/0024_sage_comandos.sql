-- PE-201/202: fila de comandos para o Sage e API da Bridge. Nasce desligada: só se liga quando
-- houver Bridge, quem assine os comandos e a resposta da PE-004.
INSERT INTO feature_flag (nome, ativa, atualizado_por) VALUES ('sage.escrita', false, 'migration');

-- comercial: a versão aprovada não ficou registada no Sage por um erro definitivo.
CREATE TABLE proposta_sage_erro (
    versao_id   bigint PRIMARY KEY,
    proposta_id bigint NOT NULL REFERENCES proposta(id),
    mensagem    text   NOT NULL,
    criado_em   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (versao_id, proposta_id) REFERENCES proposta_versao (id, proposta_id)
);
CREATE INDEX proposta_sage_erro_proposta_idx ON proposta_sage_erro (proposta_id);

-- A instalação da Bridge autorizada a falar com a app. Só uma de cada vez (D22); do token só há o hash.
CREATE TABLE sage_dispositivo (
    id                  bigserial PRIMARY KEY,
    nome                text NOT NULL CHECK (length(nome) BETWEEN 1 AND 80),
    token_hash          text NOT NULL UNIQUE,
    expira_em           timestamptz NOT NULL,
    anterior_hash       text UNIQUE,             -- vale até o token novo ser usado pela primeira vez
    anterior_expira_em  timestamptz,
    criado_por          bigint NOT NULL REFERENCES utilizador(id),
    criado_em           timestamptz NOT NULL DEFAULT now(),
    revogado_em         timestamptz,
    heartbeat_em        timestamptz
);
CREATE UNIQUE INDEX sage_dispositivo_ativo_uq ON sage_dispositivo ((true)) WHERE revogado_em IS NULL;
CREATE INDEX sage_dispositivo_criado_por_idx ON sage_dispositivo (criado_por);

CREATE TABLE sage_comando (
    id              bigserial PRIMARY KEY,
    seq             bigserial NOT NULL UNIQUE,    -- ordem global
    tipo            text   NOT NULL CHECK (tipo IN ('CRIAR_ARTIGO', 'CRIAR_ENCOMENDA', 'ANULAR_ENCOMENDA')),
    proposta_id     bigint NOT NULL REFERENCES proposta(id),
    versao_id       bigint NOT NULL,
    referencia      text   NOT NULL,              -- por onde se lê no Sage: código do artigo ou proposta/versão
    payload         jsonb  NOT NULL,
    payload_hash    text   NOT NULL,
    nonce           text   NOT NULL UNIQUE,
    assinatura      text   NOT NULL,
    idempotency_key text   NOT NULL UNIQUE,
    estado          text   NOT NULL DEFAULT 'PENDENTE' CHECK (estado IN
        ('PENDENTE', 'LEASED', 'EXECUTANDO', 'INCERTO', 'CONFIRMADO', 'FALHADO', 'CANCELADO')),
    lease_token     bigint NOT NULL DEFAULT 0,
    lease_ate       timestamptz,
    disponivel_em   timestamptz NOT NULL DEFAULT now(),
    tentativas      int    NOT NULL DEFAULT 0,
    ref_sage        text,
    erro            text,
    criado_em       timestamptz NOT NULL DEFAULT now(),
    atualizado_em   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (versao_id, proposta_id) REFERENCES proposta_versao (id, proposta_id),
    CHECK ((estado IN ('LEASED', 'EXECUTANDO')) = (lease_ate IS NOT NULL)),
    CHECK (estado <> 'CONFIRMADO' OR tipo = 'ANULAR_ENCOMENDA' OR ref_sage IS NOT NULL)
);
CREATE INDEX sage_comando_fila_idx ON sage_comando (seq) WHERE estado IN ('PENDENTE', 'LEASED');
CREATE INDEX sage_comando_proposta_idx ON sage_comando (proposta_id);
CREATE INDEX sage_comando_versao_idx ON sage_comando (versao_id, proposta_id);
CREATE UNIQUE INDEX sage_comando_artigo_uq ON sage_comando (referencia)
    WHERE tipo = 'CRIAR_ARTIGO' AND estado <> 'CANCELADO';
-- Um só escritor (D22): nunca há dois comandos entregues ao mesmo tempo.
CREATE UNIQUE INDEX sage_comando_em_voo_uq ON sage_comando ((true)) WHERE estado IN ('LEASED', 'EXECUTANDO');

CREATE TABLE sage_comando_dependencia (
    comando_id bigint NOT NULL REFERENCES sage_comando(id),
    depende_de bigint NOT NULL REFERENCES sage_comando(id),
    PRIMARY KEY (comando_id, depende_de),
    CHECK (comando_id <> depende_de)
);
CREATE INDEX sage_dependencia_inversa_idx ON sage_comando_dependencia (depende_de);

-- O que foi assinado não se altera.
CREATE FUNCTION sage_comando_assinado() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (OLD.seq, OLD.tipo, OLD.proposta_id, OLD.versao_id, OLD.referencia, OLD.payload, OLD.payload_hash, OLD.nonce,
        OLD.assinatura, OLD.idempotency_key) IS DISTINCT FROM
       (NEW.seq, NEW.tipo, NEW.proposta_id, NEW.versao_id, NEW.referencia, NEW.payload, NEW.payload_hash, NEW.nonce,
        NEW.assinatura, NEW.idempotency_key) THEN
        RAISE EXCEPTION 'um comando assinado não se altera';
    END IF;
    IF NEW.lease_token < OLD.lease_token THEN
        RAISE EXCEPTION 'o lease_token nunca desce';
    END IF;
    NEW.atualizado_em := now();
    RETURN NEW;
END $$;
CREATE TRIGGER sage_comando_assinado BEFORE UPDATE ON sage_comando
    FOR EACH ROW EXECUTE FUNCTION sage_comando_assinado();

-- O que a Bridge leu: só contagens. O conteúdo não se guarda.
CREATE TABLE sage_leitura (
    id             bigserial PRIMARY KEY,
    dispositivo_id bigint NOT NULL REFERENCES sage_dispositivo(id),
    tipo           text   NOT NULL CHECK (tipo IN ('encomendas', 'artigos', 'clientes')),
    itens          int    NOT NULL,
    divergencias   int    NOT NULL,
    recebida_em    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sage_leitura_dispositivo_idx ON sage_leitura (dispositivo_id);
CREATE INDEX sage_leitura_tipo_idx ON sage_leitura (tipo, id);

GRANT SELECT, INSERT ON proposta_sage_erro, sage_comando_dependencia, sage_leitura TO lacatoni_app;
GRANT SELECT, INSERT, UPDATE ON sage_dispositivo, sage_comando TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
