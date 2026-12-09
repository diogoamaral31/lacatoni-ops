-- PE-106 (tabela de preços), PE-109 (pesquisa e pedido de artigo novo). Precisa de btree_gist
-- (vigências sem sobreposição garantidas pela base de dados).
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- ---- comercial: tabela de preços (D14, Q6: mantida na app por importação de ficheiro)
CREATE TABLE tabela_preco (
    id            bigserial PRIMARY KEY,
    nome          text   NOT NULL,
    hash_ficheiro text   NOT NULL,
    importada_por bigint NOT NULL REFERENCES utilizador(id),
    importada_em  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tabela_preco_por_idx ON tabela_preco (importada_por);

CREATE TABLE preco (
    id          bigserial PRIMARY KEY,
    tabela_id   bigint NOT NULL REFERENCES tabela_preco(id),
    artigo_pai  text,                       -- código do pai (AAXX012) ...
    familia     text,                       -- ... ou família (por omissão, o molde)
    chave       text GENERATED ALWAYS AS (
                    CASE WHEN artigo_pai IS NOT NULL THEN 'P:' || artigo_pai ELSE 'F:' || familia END
                ) STORED,
    escalao_qtd int    NOT NULL CHECK (escalao_qtd >= 1),   -- quantidade mínima do escalão
    valor       numeric(12, 4) NOT NULL CHECK (valor >= 0),
    vigencia    daterange NOT NULL CHECK (NOT isempty(vigencia) AND lower(vigencia) IS NOT NULL),
    CHECK ((artigo_pai IS NULL) <> (familia IS NULL)),
    -- sem vigências sobrepostas para a mesma chave e escalão
    EXCLUDE USING gist (chave WITH =, escalao_qtd WITH =, vigencia WITH &&)
);
CREATE INDEX preco_tabela_idx ON preco (tabela_id);

-- A edição manual guarda o autor e o preço de tabela original; acima do teto, quem aprovou.
ALTER TABLE proposta_linha
    ADD COLUMN preco_tabela_valor  numeric(12, 4),
    ADD COLUMN preco_editado_por   bigint REFERENCES utilizador(id),
    ADD COLUMN preco_aprovado_por  bigint REFERENCES utilizador(id),
    ADD CONSTRAINT linha_preco_tabela_fk FOREIGN KEY (preco_tabela_id) REFERENCES preco(id);
CREATE INDEX linha_preco_tabela_idx ON proposta_linha (preco_tabela_id);
CREATE INDEX linha_preco_editado_idx ON proposta_linha (preco_editado_por);
CREATE INDEX linha_preco_aprovado_idx ON proposta_linha (preco_aprovado_por);

-- ---- catalogo: pesquisa registada e pedido de artigo novo (C13)
CREATE TABLE pesquisa_artigo (
    id           bigserial PRIMARY KEY,
    criterios    jsonb  NOT NULL,
    candidatos   int    NOT NULL CHECK (candidatos >= 0),
    executada_por bigint NOT NULL REFERENCES utilizador(id),
    executada_em timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX pesquisa_por_idx ON pesquisa_artigo (executada_por);

ALTER TABLE pedido_artigo
    ADD COLUMN pesquisa_id  bigint NOT NULL REFERENCES pesquisa_artigo(id),
    ADD COLUMN molde_id     bigint REFERENCES molde(id),
    ADD COLUMN malha_id     bigint REFERENCES malha(id),
    ADD COLUMN cores        text[] NOT NULL DEFAULT '{}',
    ADD COLUMN motivo_nao_reutilizar text,
    ADD COLUMN criado_por   bigint NOT NULL REFERENCES utilizador(id),
    ADD COLUMN estado       text NOT NULL DEFAULT 'rascunho' CHECK (estado IN ('rascunho'));
CREATE INDEX pedido_pesquisa_idx ON pedido_artigo (pesquisa_id);
CREATE INDEX pedido_molde_idx ON pedido_artigo (molde_id);
CREATE INDEX pedido_malha_idx ON pedido_artigo (malha_id);
CREATE INDEX pedido_criado_por_idx ON pedido_artigo (criado_por);
CREATE INDEX artigo_sage_codigo_idx ON artigo_sage (codigo text_pattern_ops);

-- ---- comercial: que prefixos XX pertencem a que cliente (para pesquisar por cliente)
CREATE TABLE cliente_prefixo (
    cliente_id bigint NOT NULL REFERENCES cliente(id),
    prefixo_id bigint NOT NULL REFERENCES prefixo(id),
    PRIMARY KEY (cliente_id, prefixo_id)
);
CREATE INDEX cliente_prefixo_prefixo_idx ON cliente_prefixo (prefixo_id);

GRANT SELECT, INSERT, UPDATE ON tabela_preco, preco, pesquisa_artigo, cliente_prefixo TO lacatoni_app;
GRANT DELETE ON cliente_prefixo TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
