-- PE-614 (ADR-0007): os preços praticados. Quando um artigo não tem preço na tabela, o comercial escreve-o; esse preço
-- fica aqui, ligado à proposta, para o próximo rascunho do mesmo artigo o sugerir. Só se acrescenta: é o histórico.
-- O artigo é molde + malha + cor (o mesmo para todos os clientes e anos; o SKU muda com o prefixo e o ano).
CREATE TABLE preco_praticado (
    id            bigserial      PRIMARY KEY,
    molde         text           NOT NULL CHECK (molde ~ '^[0-9]{3}$'),
    malha         text           NOT NULL CHECK (malha ~ '^[A-Z0-9]{2}$'),
    cor           text           NOT NULL CHECK (cor ~ '^[A-Z0-9]{4}$'),
    cliente_id    bigint         NOT NULL REFERENCES cliente(id),
    proposta_id   bigint         NOT NULL REFERENCES proposta(id),
    preco         numeric(12, 2) NOT NULL CHECK (preco > 0),
    utilizador_id bigint         NOT NULL REFERENCES utilizador(id),
    criado_em     timestamptz    NOT NULL DEFAULT now()
);
CREATE INDEX preco_praticado_artigo_idx ON preco_praticado (molde, malha, cor, criado_em DESC);
CREATE INDEX preco_praticado_cliente_idx ON preco_praticado (cliente_id);
CREATE INDEX preco_praticado_proposta_idx ON preco_praticado (proposta_id);
CREATE INDEX preco_praticado_utilizador_idx ON preco_praticado (utilizador_id);
GRANT SELECT, INSERT ON preco_praticado TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
