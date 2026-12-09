-- PE-114 (registo hierárquico dos artigos e AA na aprovação) e PE-115 (validação de SKUs).

-- ---- catalogo: os 4 níveis (D12). Unicidade garantida pela base de dados.
CREATE TABLE artigo_pai (
    id         bigserial PRIMARY KEY,
    codigo     text   NOT NULL UNIQUE CHECK (length(codigo) = 7),
    aa         char(2) NOT NULL CHECK (aa ~ '^[0-9]{2}$'),
    prefixo_id bigint NOT NULL REFERENCES prefixo(id),
    molde_id   bigint NOT NULL REFERENCES molde(id),
    criado_em  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX artigo_pai_prefixo_idx ON artigo_pai (prefixo_id);
CREATE INDEX artigo_pai_molde_idx ON artigo_pai (molde_id);

CREATE TABLE artigo_malha (
    id           bigserial PRIMARY KEY,
    codigo       text   NOT NULL UNIQUE CHECK (length(codigo) = 9),
    artigo_pai_id bigint NOT NULL REFERENCES artigo_pai(id),
    malha_id     bigint NOT NULL REFERENCES malha(id),
    UNIQUE (artigo_pai_id, malha_id)
);
CREATE INDEX artigo_malha_malha_idx ON artigo_malha (malha_id);

CREATE TABLE artigo_cor (
    id             bigserial PRIMARY KEY,
    codigo         text   NOT NULL UNIQUE CHECK (length(codigo) = 13),
    artigo_malha_id bigint NOT NULL REFERENCES artigo_malha(id),
    cor_a_id       bigint NOT NULL REFERENCES cor(id),
    cor_b_id       bigint NOT NULL REFERENCES cor(id),
    UNIQUE (artigo_malha_id, cor_a_id, cor_b_id)
);
CREATE INDEX artigo_cor_a_idx ON artigo_cor (cor_a_id);
CREATE INDEX artigo_cor_b_idx ON artigo_cor (cor_b_id);

ALTER TABLE sku
    ADD COLUMN artigo_cor_id bigint REFERENCES artigo_cor(id),
    ADD COLUMN tamanho_id    bigint REFERENCES tamanho(id),
    ADD COLUMN gerado_em     timestamptz NOT NULL DEFAULT now(),
    -- PE-115: validação enquanto a guardrail estiver ativa (NULL = SKU histórico, sem validação)
    ADD COLUMN validacao      text CHECK (validacao IN ('pendente', 'aprovado', 'corrigido', 'rejeitado')),
    ADD COLUMN validado_por   bigint REFERENCES utilizador(id),
    ADD COLUMN validado_em    timestamptz,
    ADD COLUMN validacao_automatica boolean NOT NULL DEFAULT false,
    ADD COLUMN motivo_validacao text,
    ADD COLUMN tipo_erro      text,
    ADD CONSTRAINT sku_artigo_cor_tamanho_uq UNIQUE (artigo_cor_id, tamanho_id),
    ADD CONSTRAINT sku_validacao_decidida_ck CHECK (
        (validacao IN ('aprovado', 'corrigido', 'rejeitado')) = (validado_em IS NOT NULL)),
    ADD CONSTRAINT sku_validacao_autor_ck CHECK (
        validacao IS NULL OR validacao = 'pendente' OR validado_por IS NOT NULL OR validacao_automatica),
    ADD CONSTRAINT sku_correcao_motivo_ck CHECK (
        validacao NOT IN ('corrigido', 'rejeitado')
        OR (length(btrim(coalesce(motivo_validacao, ''))) > 0 AND length(btrim(coalesce(tipo_erro, ''))) > 0));
CREATE INDEX sku_tamanho_idx ON sku (tamanho_id);
CREATE INDEX sku_validado_por_idx ON sku (validado_por);

ALTER TABLE pedido_artigo ADD COLUMN prefixo_id bigint REFERENCES prefixo(id);
CREATE INDEX pedido_prefixo_idx ON pedido_artigo (prefixo_id);

-- ---- comercial: o AA grava-se na aprovação e nunca se recalcula (C14, ADR-24)
ALTER TABLE proposta_versao
    ADD COLUMN aa char(2) CHECK (aa ~ '^[0-9]{2}$'),
    ADD CONSTRAINT versao_aa_ck CHECK ((estado IN ('aprovada', 'substituida')) = (aa IS NOT NULL));

CREATE OR REPLACE FUNCTION versao_guarda() RETURNS trigger LANGUAGE plpgsql AS $$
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
       (NEW.decidida_por, NEW.decidida_em, NEW.evidencia, NEW.aa)
       IS DISTINCT FROM (OLD.decidida_por, OLD.decidida_em, OLD.evidencia, OLD.aa) THEN
        RAISE EXCEPTION 'versão % é imutável: a decisão (e o AA) não se alteram', OLD.id;
    END IF;
    IF NEW.estado <> OLD.estado AND (OLD.estado, NEW.estado) NOT IN
       (('rascunho', 'pendente'), ('pendente', 'aprovada'), ('pendente', 'nao_aprovada'),
        ('aprovada', 'substituida')) THEN
        RAISE EXCEPTION 'versão % é imutável: transição % -> % não permitida',
            OLD.id, OLD.estado, NEW.estado;
    END IF;
    RETURN NEW;
END $$;

GRANT SELECT, INSERT, UPDATE ON artigo_pai, artigo_malha, artigo_cor TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
