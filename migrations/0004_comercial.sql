-- PE-103: modelo de propostas, versões imutáveis, linhas, personalizações e eventos.
-- O estado da PROPOSTA não tem coluna: deriva-se num só sítio (ADR-25). O `tipo` da versão
-- também é derivado (A8): n = 1 é orçamento, aprovada é definitiva.

CREATE FUNCTION tabela_imutavel() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% é só de acréscimo (% recusado)', TG_TABLE_NAME, TG_OP;
END $$;

CREATE TABLE cliente (
    id          bigserial PRIMARY KEY,
    nome        text    NOT NULL,
    codigo_sage text    UNIQUE,         -- NULL: cliente ainda sem código no Sage (A7)
    ativo       boolean NOT NULL DEFAULT true,
    criado_em   timestamptz NOT NULL DEFAULT now()
);

-- Numeração LAC-P-AAAA-NNNN: o UPSERT serializa pedidos concorrentes pelo lock da linha.
CREATE TABLE proposta_sequencia (
    ano    int PRIMARY KEY,
    ultimo int NOT NULL CHECK (ultimo BETWEEN 1 AND 9999)
);
CREATE FUNCTION proximo_numero_proposta(p_ano int) RETURNS text LANGUAGE sql AS $$
    INSERT INTO proposta_sequencia (ano, ultimo) VALUES (p_ano, 1)
    ON CONFLICT (ano) DO UPDATE SET ultimo = proposta_sequencia.ultimo + 1
    RETURNING format('LAC-P-%s-%s', p_ano, lpad(ultimo::text, 4, '0'));
$$;

CREATE TABLE proposta (
    id                  bigserial PRIMARY KEY,
    numero              text   NOT NULL UNIQUE CHECK (numero ~ '^LAC-P-[0-9]{4}-[0-9]{4}$'),
    cliente_id          bigint NOT NULL REFERENCES cliente(id),
    comercial_id        bigint NOT NULL REFERENCES utilizador(id),
    versao_vigente_id   bigint,
    versao_aprovada_id  bigint,
    cancelada_em        timestamptz,
    motivo_cancelamento text,
    criada_em           timestamptz NOT NULL DEFAULT now(),
    CHECK ((cancelada_em IS NULL) = (motivo_cancelamento IS NULL)),
    CHECK (motivo_cancelamento IS NULL OR length(btrim(motivo_cancelamento)) > 0)
);
CREATE INDEX proposta_cliente_idx ON proposta (cliente_id);
CREATE INDEX proposta_comercial_idx ON proposta (comercial_id);

CREATE TABLE proposta_versao (
    id               bigserial PRIMARY KEY,
    proposta_id      bigint NOT NULL REFERENCES proposta(id),
    n                int    NOT NULL CHECK (n >= 1),
    estado           text   NOT NULL DEFAULT 'rascunho' CHECK (estado IN
                     ('rascunho', 'pendente', 'aprovada', 'nao_aprovada', 'substituida')),
    origem           text   NOT NULL DEFAULT 'MANUAL' CHECK (origem IN ('MANUAL', 'LLM')),
    interpretacao_id bigint,                  -- FK quando existir `interpretacao` (F3)
    email_envio_id   text,                    -- internetMessageId do email que a enviou (C01)
    enviada_por      bigint REFERENCES utilizador(id),
    enviada_em       timestamptz,
    decidida_por     bigint REFERENCES utilizador(id),
    decidida_em      timestamptz,
    evidencia        text,
    criada_em        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (proposta_id, n),
    UNIQUE (id, proposta_id),
    -- KP4: toda a decisão tem autor, data e evidência; nenhum outro estado as tem.
    CHECK ((estado IN ('aprovada', 'nao_aprovada', 'substituida')) = (decidida_por IS NOT NULL)),
    CHECK ((estado IN ('aprovada', 'nao_aprovada', 'substituida')) = (decidida_em IS NOT NULL)),
    CHECK (estado NOT IN ('aprovada', 'nao_aprovada', 'substituida')
           OR length(btrim(coalesce(evidencia, ''))) > 0),
    CHECK (estado = 'rascunho' OR (enviada_por IS NOT NULL AND enviada_em IS NOT NULL))
);
CREATE UNIQUE INDEX versao_uma_pendente_uq ON proposta_versao (proposta_id) WHERE estado = 'pendente';
CREATE UNIQUE INDEX versao_uma_aprovada_uq ON proposta_versao (proposta_id) WHERE estado = 'aprovada';
CREATE INDEX versao_enviada_por_idx ON proposta_versao (enviada_por);
CREATE INDEX versao_decidida_por_idx ON proposta_versao (decidida_por);

-- Apontadores circulares: DEFERRABLE e compostos (a versão tem de ser da mesma proposta).
ALTER TABLE proposta
    ADD CONSTRAINT proposta_versao_vigente_fk FOREIGN KEY (versao_vigente_id, id)
        REFERENCES proposta_versao (id, proposta_id) DEFERRABLE INITIALLY DEFERRED,
    ADD CONSTRAINT proposta_versao_aprovada_fk FOREIGN KEY (versao_aprovada_id, id)
        REFERENCES proposta_versao (id, proposta_id) DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX proposta_vigente_idx ON proposta (versao_vigente_id, id);
CREATE INDEX proposta_aprovada_idx ON proposta (versao_aprovada_id, id);

CREATE TABLE proposta_linha (
    id               bigserial PRIMARY KEY,
    versao_id        bigint NOT NULL REFERENCES proposta_versao(id) ON DELETE CASCADE,
    linha_key        text   NOT NULL,          -- estável entre versões; base do diff
    ordem            int    NOT NULL,
    sku_id           bigint REFERENCES sku(id),
    pedido_artigo_id bigint REFERENCES pedido_artigo(id),
    cor              text   NOT NULL,
    tamanho          text   NOT NULL,
    qtd              int    NOT NULL CHECK (qtd > 0),
    preco_unit       numeric(12, 4) NOT NULL CHECK (preco_unit >= 0),
    preco_tabela_id  bigint,                   -- FK quando existir `preco` (PE-106)
    UNIQUE (versao_id, linha_key),
    CHECK ((sku_id IS NULL) <> (pedido_artigo_id IS NULL))   -- SKU existente OU artigo novo
);
CREATE INDEX linha_sku_ref_idx ON proposta_linha (sku_id);
CREATE INDEX linha_pedido_ref_idx ON proposta_linha (pedido_artigo_id);

CREATE TABLE personalizacao (
    id       bigserial PRIMARY KEY,
    linha_id bigint NOT NULL REFERENCES proposta_linha(id) ON DELETE CASCADE,
    ordem    int    NOT NULL,         -- a Bridge escreve-as por esta ordem, a seguir à peça
    codigo   text   NOT NULL,         -- NOME, NUMC, PUBC…
    valor    text   NOT NULL,
    UNIQUE (linha_id, ordem)
);

-- Liga a linha ao SKU gerado na aprovação, sem tocar na versão imutável (escrita única).
CREATE TABLE linha_sku (
    linha_id  bigint PRIMARY KEY REFERENCES proposta_linha(id),
    sku_id    bigint NOT NULL REFERENCES sku(id),
    criada_em timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX linha_sku_sku_idx ON linha_sku (sku_id);

-- Histórico de todos os documentos no Sage (ADR-21).
CREATE TABLE proposta_sage_doc (
    id          bigserial PRIMARY KEY,
    proposta_id bigint NOT NULL REFERENCES proposta(id),
    versao_id   bigint NOT NULL,
    ref_externa text   NOT NULL,                -- proposta + versão (D19)
    ref_sage    text,
    estado      text   NOT NULL CHECK (estado IN ('ATIVO', 'ANULADO')),
    motivo      text,
    criado_em   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (versao_id, proposta_id) REFERENCES proposta_versao (id, proposta_id)
);
CREATE UNIQUE INDEX sage_doc_ref_ativa_uq ON proposta_sage_doc (ref_externa) WHERE estado = 'ATIVO';
CREATE INDEX sage_doc_proposta_idx ON proposta_sage_doc (proposta_id);
CREATE INDEX sage_doc_versao_idx ON proposta_sage_doc (versao_id, proposta_id);

-- Única fonte dos KPIs. Gravado na mesma transação do facto; imutável.
CREATE TABLE evento (
    id          bigserial PRIMARY KEY,
    tipo        text NOT NULL,
    chave       text NOT NULL,                  -- idempotência
    proposta_id bigint REFERENCES proposta(id),
    versao_id   bigint REFERENCES proposta_versao(id),
    comando_id  bigint,                         -- FK quando existir `sage_comando` (PE-201)
    de          text,
    para        text,
    autor       bigint REFERENCES utilizador(id),   -- NULL = sistema
    ocorrido_em timestamptz NOT NULL,
    registado_em timestamptz NOT NULL DEFAULT now(),
    dados       jsonb NOT NULL DEFAULT '{}',
    UNIQUE (tipo, chave)
);
CREATE INDEX evento_proposta_idx ON evento (proposta_id);
CREATE INDEX evento_versao_idx ON evento (versao_id);
CREATE INDEX evento_autor_idx ON evento (autor);

-- Tabelas só de acréscimo.
CREATE TRIGGER evento_no_update_delete BEFORE UPDATE OR DELETE ON evento
    FOR EACH ROW EXECUTE FUNCTION tabela_imutavel();
CREATE TRIGGER evento_no_truncate BEFORE TRUNCATE ON evento
    FOR EACH STATEMENT EXECUTE FUNCTION tabela_imutavel();
CREATE TRIGGER linha_sku_no_update_delete BEFORE UPDATE OR DELETE ON linha_sku
    FOR EACH ROW EXECUTE FUNCTION tabela_imutavel();
CREATE TRIGGER linha_sku_no_truncate BEFORE TRUNCATE ON linha_sku
    FOR EACH STATEMENT EXECUTE FUNCTION tabela_imutavel();

-- Imutabilidade da versão: a partir de `pendente` só mudam os campos de estado/decisão, e só
-- por transições legais (a tabela espelha comercial/estados.py; há um teste de equivalência).
CREATE FUNCTION versao_guarda() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.estado <> 'rascunho' THEN
            RAISE EXCEPTION 'versão % é imutável: não se apaga (estado %)', OLD.id, OLD.estado;
        END IF;
        RETURN OLD;
    END IF;
    IF NEW.proposta_id <> OLD.proposta_id OR NEW.n <> OLD.n THEN
        RAISE EXCEPTION 'versão % é imutável: proposta e n não mudam', OLD.id;
    END IF;
    IF OLD.estado <> 'rascunho' AND
       (NEW.origem, NEW.interpretacao_id, NEW.email_envio_id, NEW.enviada_por, NEW.enviada_em,
        NEW.criada_em)
       IS DISTINCT FROM
       (OLD.origem, OLD.interpretacao_id, OLD.email_envio_id, OLD.enviada_por, OLD.enviada_em,
        OLD.criada_em) THEN
        RAISE EXCEPTION 'versão % é imutável depois de enviada', OLD.id;
    END IF;
    IF OLD.estado IN ('aprovada', 'nao_aprovada', 'substituida') AND
       (NEW.decidida_por, NEW.decidida_em, NEW.evidencia)
       IS DISTINCT FROM (OLD.decidida_por, OLD.decidida_em, OLD.evidencia) THEN
        RAISE EXCEPTION 'versão % é imutável: a decisão não se altera', OLD.id;
    END IF;
    IF NEW.estado <> OLD.estado AND (OLD.estado, NEW.estado) NOT IN
       (('rascunho', 'pendente'), ('pendente', 'aprovada'), ('pendente', 'nao_aprovada'),
        ('aprovada', 'substituida')) THEN
        RAISE EXCEPTION 'versão % é imutável: transição % -> % não permitida',
            OLD.id, OLD.estado, NEW.estado;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER versao_guarda_trg BEFORE UPDATE OR DELETE ON proposta_versao
    FOR EACH ROW EXECUTE FUNCTION versao_guarda();
CREATE TRIGGER versao_no_truncate BEFORE TRUNCATE ON proposta_versao
    FOR EACH STATEMENT EXECUTE FUNCTION tabela_imutavel();

-- Linhas e personalizações só mudam enquanto a versão é rascunho (cobre INSERT/UPDATE/DELETE).
CREATE FUNCTION linha_guarda() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_estado text;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT estado INTO v_estado FROM proposta_versao WHERE id = OLD.versao_id;
        -- DELETE sem versão visível: a versão (rascunho) está a ser apagada em cascata.
        IF v_estado IS DISTINCT FROM 'rascunho' AND NOT (TG_OP = 'DELETE' AND v_estado IS NULL) THEN
            RAISE EXCEPTION 'linhas de uma versão % são imutáveis', coalesce(v_estado, '?');
        END IF;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        SELECT estado INTO v_estado FROM proposta_versao WHERE id = NEW.versao_id;
        IF v_estado IS DISTINCT FROM 'rascunho' THEN
            RAISE EXCEPTION 'linhas de uma versão % são imutáveis', coalesce(v_estado, '?');
        END IF;
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$;
CREATE TRIGGER linha_guarda_trg BEFORE INSERT OR UPDATE OR DELETE ON proposta_linha
    FOR EACH ROW EXECUTE FUNCTION linha_guarda();
CREATE TRIGGER linha_no_truncate BEFORE TRUNCATE ON proposta_linha
    FOR EACH STATEMENT EXECUTE FUNCTION tabela_imutavel();

CREATE FUNCTION personalizacao_guarda() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_estado text;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT v.estado INTO v_estado FROM proposta_linha l
            JOIN proposta_versao v ON v.id = l.versao_id WHERE l.id = OLD.linha_id;
        IF v_estado IS DISTINCT FROM 'rascunho' AND NOT (TG_OP = 'DELETE' AND v_estado IS NULL) THEN
            RAISE EXCEPTION 'personalizações de uma versão % são imutáveis', coalesce(v_estado, '?');
        END IF;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        SELECT v.estado INTO v_estado FROM proposta_linha l
            JOIN proposta_versao v ON v.id = l.versao_id WHERE l.id = NEW.linha_id;
        IF v_estado IS DISTINCT FROM 'rascunho' THEN
            RAISE EXCEPTION 'personalizações de uma versão % são imutáveis', coalesce(v_estado, '?');
        END IF;
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$;
CREATE TRIGGER personalizacao_guarda_trg BEFORE INSERT OR UPDATE OR DELETE ON personalizacao
    FOR EACH ROW EXECUTE FUNCTION personalizacao_guarda();
CREATE TRIGGER personalizacao_no_truncate BEFORE TRUNCATE ON personalizacao
    FOR EACH STATEMENT EXECUTE FUNCTION tabela_imutavel();

-- A conta da aplicação não é dona das tabelas; não pode apagar eventos nem a sequência.
GRANT SELECT, INSERT, UPDATE ON cliente, proposta, proposta_sequencia, proposta_versao,
    proposta_linha, personalizacao, proposta_sage_doc TO lacatoni_app;
GRANT DELETE ON proposta_linha, personalizacao, proposta_versao TO lacatoni_app;
GRANT SELECT, INSERT ON linha_sku, evento TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
