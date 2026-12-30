-- PE-603: a quota do fornecedor de LLM, contada aqui e não por processo. Uma linha por modelo e por janela (o minuto, ou o
-- dia da quota, que começa à meia-noite do Pacífico). `esgotada`: a Google disse que o dia acabou.
CREATE TABLE llm_quota (
    modelo   text        NOT NULL,
    janela   text        NOT NULL CHECK (janela IN ('minuto', 'dia')),
    inicio   timestamptz NOT NULL,
    pedidos  int         NOT NULL DEFAULT 0 CHECK (pedidos >= 0),
    tokens   bigint      NOT NULL DEFAULT 0 CHECK (tokens >= 0),
    esgotada boolean     NOT NULL DEFAULT false,
    PRIMARY KEY (modelo, janela, inicio)
);
GRANT SELECT, INSERT, UPDATE, DELETE ON llm_quota TO lacatoni_app;
