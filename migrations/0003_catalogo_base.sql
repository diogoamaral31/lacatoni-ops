-- Base mínima do catálogo, só o que o módulo comercial referencia por FK (dependência declarada
-- comercial -> catalogo). PE-102 / PE-109 / PE-114 estendem estas tabelas (expand/contract).
CREATE TABLE sku (
    id        bigserial PRIMARY KEY,
    codigo    text NOT NULL UNIQUE CHECK (length(codigo) = 15),
    criado_em timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE pedido_artigo (
    id        bigserial PRIMARY KEY,
    descricao text NOT NULL,
    criado_em timestamptz NOT NULL DEFAULT now()
);

GRANT SELECT, INSERT, UPDATE ON sku, pedido_artigo TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
