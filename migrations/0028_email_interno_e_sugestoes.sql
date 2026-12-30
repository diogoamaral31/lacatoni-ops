-- PE-117: avisos internos já enviados por email. O servidor de email não evita repetições: evita-as esta tabela.
CREATE TABLE notificacao_email (
    chave         text   NOT NULL,
    utilizador_id bigint NOT NULL REFERENCES utilizador(id),
    message_id    text   NOT NULL,
    enviada_em    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chave, utilizador_id)
);
CREATE INDEX notificacao_email_utilizador_idx ON notificacao_email (utilizador_id);
GRANT SELECT, INSERT ON notificacao_email TO lacatoni_app;

-- PE-401 a PE-404: o comercial revê a sugestão. Desligado por omissão: no shadow nada disto é visível.
INSERT INTO feature_flag (nome, ativa, atualizado_por) VALUES ('llm.assistido', false, 'migration');

ALTER TABLE interpretacao DROP CONSTRAINT interpretacao_estado_check;
ALTER TABLE interpretacao ADD CONSTRAINT interpretacao_estado_check CHECK
    (estado IN ('pendente', 'sem_sugestao', 'obsoleta', 'aceite', 'rejeitada'));
ALTER TABLE interpretacao ADD COLUMN aberta_em timestamptz;           -- primeira vez que o comercial a abriu

CREATE TABLE sugestao_decisao (
    interpretacao_id bigint PRIMARY KEY REFERENCES interpretacao(id) ON DELETE CASCADE,
    acao             text   NOT NULL CHECK (acao IN ('alteracao', 'aprovacao', 'duvida', 'sem_acao', 'rejeitada')),
    sem_edicao       boolean NOT NULL,                -- KI4: aceite tal como o modelo a escreveu
    diff_humano      jsonb,                           -- dados pessoais: mesma retenção da sugestão (PE-311)
    tipo_erro        text   CHECK (tipo_erro IN ('intencao', 'linhas', 'quantidades', 'proposta_errada', 'outro')),
    motivo           text   NOT NULL DEFAULT '',
    versao_id        bigint REFERENCES proposta_versao(id) ON DELETE SET NULL,   -- a que a decisão criou, alterou ou aprovou
    decidida_por     bigint NOT NULL REFERENCES utilizador(id),
    decidida_em      timestamptz NOT NULL DEFAULT now(),
    CHECK (acao <> 'rejeitada' OR (tipo_erro IS NOT NULL AND NOT sem_edicao))
);
CREATE INDEX sugestao_decisao_por_idx ON sugestao_decisao (decidida_por);
CREATE INDEX sugestao_decisao_versao_idx ON sugestao_decisao (versao_id);
CREATE INDEX sugestao_decisao_em_idx ON sugestao_decisao (decidida_em);

-- KI5: erro descoberto depois de a sugestão ter sido aceite.
CREATE TABLE sugestao_erro (
    id               bigserial PRIMARY KEY,
    interpretacao_id bigint NOT NULL REFERENCES sugestao_decisao(interpretacao_id) ON DELETE CASCADE,
    descricao        text   NOT NULL,
    registado_por    bigint NOT NULL REFERENCES utilizador(id),
    em               timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sugestao_erro_interpretacao_idx ON sugestao_erro (interpretacao_id);
CREATE INDEX sugestao_erro_por_idx ON sugestao_erro (registado_por);

-- PE-403: a resposta ao cliente, sempre enviada por uma pessoa. Uma por sugestão.
CREATE TABLE sugestao_resposta (
    interpretacao_id bigint PRIMARY KEY REFERENCES interpretacao(id) ON DELETE CASCADE,
    para             text   NOT NULL,
    assunto          text   NOT NULL,
    corpo            text   NOT NULL,
    editada          boolean NOT NULL,
    por_confirmar    jsonb  NOT NULL DEFAULT '[]',    -- valores que não estão na proposta e a pessoa confirmou
    estado           text   NOT NULL CHECK (estado IN ('a_enviar', 'enviada', 'falhada')),
    message_id       text,
    erro             text,
    enviada_por      bigint NOT NULL REFERENCES utilizador(id),
    em               timestamptz NOT NULL DEFAULT now(),
    CHECK ((estado = 'enviada') = (message_id IS NOT NULL))
);
CREATE INDEX sugestao_resposta_por_idx ON sugestao_resposta (enviada_por);

GRANT SELECT, INSERT, UPDATE ON sugestao_decisao, sugestao_resposta TO lacatoni_app;
GRANT SELECT, INSERT, UPDATE ON sugestao_erro TO lacatoni_app;    -- UPDATE: a retenção apaga a descrição
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;

-- PE-208/214: repetir um comando falhado limpa o erro da proposta (o facto fica em `evento` e na auditoria).
GRANT DELETE ON proposta_sage_erro TO lacatoni_app;

-- PE-215: o fim do último ciclo do worker. Nasce com a hora da migração: se o worker nunca arrancar, há alerta.
CREATE TABLE worker_batimento (
    unico boolean PRIMARY KEY DEFAULT true CHECK (unico),
    em    timestamptz NOT NULL DEFAULT now()
);
INSERT INTO worker_batimento DEFAULT VALUES;
GRANT SELECT, UPDATE ON worker_batimento TO lacatoni_app;

-- PE-215: o índice que havia só cobre as tarefas vivas; os KPIs leem todas as da proposta.
CREATE INDEX design_tarefa_proposta_idx ON design_tarefa (proposta_id);
