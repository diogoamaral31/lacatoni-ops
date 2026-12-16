-- PE-301 a PE-303: caixas, mensagens ingeridas e triagem. Só acrescenta (expand).
CREATE TABLE caixa_email (
    id        bigserial PRIMARY KEY,
    endereco  text    NOT NULL UNIQUE CHECK (endereco = lower(endereco) AND endereco LIKE '%@%'),
    tipo      text    NOT NULL CHECK (tipo IN ('PARTILHADA', 'PESSOAL')),
    dono_id   bigint  REFERENCES utilizador(id),
    ativa     boolean NOT NULL DEFAULT true,
    CHECK ((tipo = 'PESSOAL') = (dono_id IS NOT NULL))
);
CREATE INDEX caixa_email_dono_idx ON caixa_email (dono_id);

CREATE TABLE caixa_pasta (
    id             bigserial PRIMARY KEY,
    caixa_id       bigint NOT NULL REFERENCES caixa_email(id),
    pasta          text   NOT NULL,
    delta_cursor   text,                         -- opaco, do adaptador; só avança com o commit das mensagens
    lida_em        timestamptz,
    erro           text,
    UNIQUE (caixa_id, pasta)
);

CREATE TABLE mensagem (
    id                   bigserial PRIMARY KEY,
    internet_message_id  text    NOT NULL UNIQUE,      -- entre caixas (C15)
    in_reply_to          text,
    referencias          text[]  NOT NULL DEFAULT '{}',
    thread_ref           text,
    direcao              text    NOT NULL CHECK (direcao IN ('ENTRADA', 'SAIDA')),
    remetente            text    NOT NULL,
    assunto              text    NOT NULL,
    corpo                text    NOT NULL,
    raw_sha              text    CHECK (raw_sha ~ '^[0-9a-f]{64}$'),   -- MIME original no armazém
    recebida_em          timestamptz NOT NULL DEFAULT now(),
    autenticada          boolean NOT NULL,
    estado               text    NOT NULL CHECK (estado IN
        ('por_triar', 'associada', 'filtrada', 'descartada', 'enviada')),
    filtro               text,
    aviso                text    NOT NULL DEFAULT '',
    motivo_descarte      text,
    proposta_id          bigint  REFERENCES proposta(id),
    proposta_sugerida_id bigint  REFERENCES proposta(id),
    versao_alvo_id       bigint  REFERENCES proposta_versao(id),
    associacao_origem    text    CHECK (associacao_origem IN ('AUTO', 'HUMANA')),
    correlacao_via       text,
    apagada_em           timestamptz,
    CHECK ((proposta_id IS NULL) = (associacao_origem IS NULL))
);
CREATE INDEX mensagem_proposta_idx ON mensagem (proposta_id);
CREATE INDEX mensagem_sugerida_idx ON mensagem (proposta_sugerida_id);
CREATE INDEX mensagem_versao_idx ON mensagem (versao_alvo_id);
CREATE INDEX mensagem_thread_idx ON mensagem (thread_ref) WHERE thread_ref IS NOT NULL;
CREATE INDEX mensagem_triagem_idx ON mensagem (estado, id);

CREATE TABLE mensagem_caixa (
    mensagem_id bigint NOT NULL REFERENCES mensagem(id),
    pasta_id    bigint NOT NULL REFERENCES caixa_pasta(id),
    PRIMARY KEY (mensagem_id, pasta_id)
);
CREATE INDEX mensagem_caixa_pasta_idx ON mensagem_caixa (pasta_id);

CREATE TABLE mensagem_anexo (
    id          bigserial PRIMARY KEY,
    mensagem_id bigint NOT NULL REFERENCES mensagem(id),
    nome        text   NOT NULL,
    tipo        text   NOT NULL,
    sha256      text   CHECK (sha256 ~ '^[0-9a-f]{64}$'),   -- NULL: não guardado (ver aviso) ou apagado
    tamanho     int    NOT NULL,
    aviso       text   NOT NULL DEFAULT ''
);
CREATE INDEX mensagem_anexo_mensagem_idx ON mensagem_anexo (mensagem_id);

-- Correções de associação (KI7).
CREATE TABLE associacao_erro (
    id                   bigserial PRIMARY KEY,
    mensagem_id          bigint NOT NULL REFERENCES mensagem(id),
    proposta_anterior_id bigint NOT NULL REFERENCES proposta(id),
    proposta_nova_id     bigint NOT NULL REFERENCES proposta(id),
    origem_anterior      text   NOT NULL,
    corrigido_por        bigint NOT NULL REFERENCES utilizador(id),
    em                   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX associacao_erro_mensagem_idx ON associacao_erro (mensagem_id);
CREATE INDEX associacao_erro_anterior_idx ON associacao_erro (proposta_anterior_id);
CREATE INDEX associacao_erro_nova_idx ON associacao_erro (proposta_nova_id);
CREATE INDEX associacao_erro_por_idx ON associacao_erro (corrigido_por);

-- PE-311: custo por chamada ao LLM e retenção.
CREATE TABLE llm_uso (
    id             bigserial PRIMARY KEY,
    finalidade     text   NOT NULL CHECK (finalidade IN ('producao', 'avaliacao')),
    caixa_id       bigint REFERENCES caixa_email(id),
    mensagem_ref   text   NOT NULL,
    modelo         text   NOT NULL,
    tokens_entrada int    NOT NULL CHECK (tokens_entrada >= 0),
    tokens_saida   int    NOT NULL CHECK (tokens_saida >= 0),
    custo_eur      numeric(12, 6) NOT NULL CHECK (custo_eur >= 0),
    em             timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX llm_uso_caixa_idx ON llm_uso (caixa_id);
CREATE INDEX llm_uso_dia_idx ON llm_uso (finalidade, em);
CREATE INDEX llm_uso_mensagem_idx ON llm_uso (mensagem_ref);

ALTER TABLE interpretacao ADD COLUMN golden boolean NOT NULL DEFAULT false;
ALTER TABLE interpretacao ADD COLUMN intent_modelo text;              -- antes do veto (PE-314)
ALTER TABLE interpretacao ADD COLUMN vetos jsonb NOT NULL DEFAULT '[]';
ALTER TABLE interpretacao ADD COLUMN apagada_em timestamptz;

-- PE-308: tamanhos que existem em cada molde. Um molde sem linhas não restringe.
CREATE TABLE molde_tamanho (
    molde_id   bigint NOT NULL REFERENCES molde(id),
    tamanho_id bigint NOT NULL REFERENCES tamanho(id),
    PRIMARY KEY (molde_id, tamanho_id)
);
CREATE INDEX molde_tamanho_tamanho_idx ON molde_tamanho (tamanho_id);

-- PE-117: envio periódico com espera crescente entre tentativas.
ALTER TABLE notificacao ADD COLUMN proxima_tentativa_em timestamptz NOT NULL DEFAULT now();

-- PE-501: canal dentro da app e preferência de cada pessoa.
CREATE TABLE notificacao_inapp (
    id            bigserial PRIMARY KEY,
    chave         text   NOT NULL UNIQUE,
    utilizador_id bigint NOT NULL REFERENCES utilizador(id),
    assunto       text   NOT NULL,
    corpo         text   NOT NULL,
    criada_em     timestamptz NOT NULL DEFAULT now(),
    lida_em       timestamptz
);
CREATE INDEX notificacao_inapp_utilizador_idx ON notificacao_inapp (utilizador_id, id);

CREATE TABLE preferencia_canal (
    utilizador_id bigint PRIMARY KEY REFERENCES utilizador(id),
    canal         text   NOT NULL CHECK (canal IN ('app', 'email'))
);

GRANT SELECT, INSERT, UPDATE ON caixa_email, caixa_pasta, mensagem, mensagem_caixa, mensagem_anexo,
    associacao_erro, llm_uso, notificacao_inapp, preferencia_canal TO lacatoni_app;
GRANT SELECT, INSERT, DELETE ON molde_tamanho TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
