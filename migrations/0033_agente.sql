-- PE-606 (ADR-0007): o agente de pedidos. Um pedido por email; o agente só escreve aqui, e o que cria propostas,
-- pedidos de artigo e tarefas de Design corre depois, em nome do comercial que confirma (sem ator de sistema).
CREATE TABLE pedido_agente (
    id             bigserial PRIMARY KEY,
    mensagem_id    bigint      NOT NULL UNIQUE REFERENCES mensagem(id),
    comercial_id   bigint      NOT NULL REFERENCES utilizador(id),        -- distribuído (PE-615)
    estado         text        NOT NULL DEFAULT 'por_classificar' CHECK (estado IN
                   ('por_classificar', 'nao_pedido', 'por_resolver', 'rascunho_pronto', 'confirmado', 'descartado', 'falhou')),
    classe         text        CHECK (classe IN ('pedido', 'nao_pedido', 'incerto')),
    confianca      numeric(3, 2) CHECK (confianca BETWEEN 0 AND 1),
    modelo         text,
    versao_prompt  text,
    motivo         text        NOT NULL DEFAULT '',
    prazo_texto    text        NOT NULL DEFAULT '',
    notas_design   text        NOT NULL DEFAULT '',
    descartados    text[]      NOT NULL DEFAULT '{}',                   -- campos que o LLM devolveu e não podia
    cliente_id     bigint      REFERENCES cliente(id),
    cliente_via    text        CHECK (cliente_via IN ('contacto', 'dominio', 'humano')),
    revisao        int         NOT NULL DEFAULT 0,
    proposta_id    bigint      UNIQUE REFERENCES proposta(id),
    confirmado_por bigint      REFERENCES utilizador(id),
    confirmado_em  timestamptz,
    apagado_em     timestamptz,                                         -- a retenção limpou o texto do cliente
    criado_em      timestamptz NOT NULL DEFAULT now(),
    atualizado_em  timestamptz NOT NULL DEFAULT now(),
    CHECK ((estado = 'confirmado') = (proposta_id IS NOT NULL)),
    CHECK ((confirmado_por IS NULL) = (confirmado_em IS NULL))
);
CREATE INDEX pedido_agente_estado_idx ON pedido_agente (estado, id);
CREATE INDEX pedido_agente_comercial_idx ON pedido_agente (comercial_id, estado);
CREATE INDEX pedido_agente_cliente_idx ON pedido_agente (cliente_id);
CREATE INDEX pedido_agente_confirmado_por_idx ON pedido_agente (confirmado_por);

-- As linhas: primeiro como o cliente as escreveu (o LLM), depois resolvidas de forma determinística (PE-607).
CREATE TABLE pedido_agente_linha (
    pedido_id      bigint  NOT NULL REFERENCES pedido_agente(id) ON DELETE CASCADE,
    ordem          int     NOT NULL CHECK (ordem >= 1),
    descricao      text    NOT NULL DEFAULT '',
    molde_texto    text    NOT NULL DEFAULT '',
    malha_texto    text    NOT NULL DEFAULT '',
    cores_texto    text[]  NOT NULL DEFAULT '{}',
    personalizacao text    NOT NULL DEFAULT '',
    quantidades    jsonb   NOT NULL DEFAULT '[]',                         -- [{tamanho, quantidade}], como escritas
    decisao        text    NOT NULL DEFAULT 'por_decidir' CHECK (decisao IN ('existente', 'novo', 'por_decidir')),
    molde          text,                                                  -- códigos do catálogo, resolvidos
    malha          text,
    cor            text,
    sku_codigo     text,
    candidatos     jsonb   NOT NULL DEFAULT '[]',
    briefing       text    NOT NULL DEFAULT '',
    motivo_nao_reutilizar text NOT NULL DEFAULT '',
    preco_unit     numeric(12, 2) CHECK (preco_unit > 0),
    preco_origem   text    CHECK (preco_origem IN ('tabela', 'praticado', 'humano')),
    PRIMARY KEY (pedido_id, ordem)
);
GRANT SELECT, INSERT, UPDATE ON pedido_agente, pedido_agente_linha TO lacatoni_app;
GRANT DELETE ON pedido_agente_linha TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
