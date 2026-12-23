-- ADR-0006 / PE-210 (primeira versão): a produção passa a viver na app e o Sage só recebe na faturação.

-- comercial: a encomenda de produção da versão aprovada terminou (pronta a faturar). Quem o descobre é a
-- produção; quem o guarda, e deriva dele o estado, é o comercial (como o documento e o erro do Sage).
CREATE TABLE proposta_producao_concluida (
    versao_id    bigint PRIMARY KEY,
    proposta_id  bigint NOT NULL REFERENCES proposta(id),
    concluida_em timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (versao_id, proposta_id) REFERENCES proposta_versao (id, proposta_id)
);
CREATE INDEX proposta_producao_concluida_proposta_idx ON proposta_producao_concluida (proposta_id);

-- Papel de quem regista o trabalho nas áreas da produção.
ALTER TABLE utilizador_papel DROP CONSTRAINT utilizador_papel_papel_check;
ALTER TABLE utilizador_papel ADD CONSTRAINT utilizador_papel_papel_check CHECK (papel IN
    ('comercial', 'design', 'validador_sku', 'planeamento', 'administracao', 'producao'));

-- produção: Encomenda -> Item (linha da versão aprovada) -> Operação (área do roteiro) -> Movimentos.
CREATE TABLE ordem_producao (
    id           bigserial PRIMARY KEY,
    proposta_id  bigint NOT NULL REFERENCES proposta(id),
    versao_id    bigint NOT NULL UNIQUE,
    prioridade   int    NOT NULL CHECK (prioridade > 0),     -- fila global; renumerada 1..N ao mexer
    estado       text   NOT NULL DEFAULT 'em_curso' CHECK (estado IN ('em_curso', 'concluida', 'suspensa')),
    motivo       text,
    criada_em    timestamptz NOT NULL DEFAULT now(),
    concluida_em timestamptz,
    FOREIGN KEY (versao_id, proposta_id) REFERENCES proposta_versao (id, proposta_id),
    CHECK ((estado = 'concluida') = (concluida_em IS NOT NULL)),
    CHECK (estado <> 'suspensa' OR length(btrim(coalesce(motivo, ''))) > 0)
);
CREATE INDEX ordem_producao_proposta_idx ON ordem_producao (proposta_id);
CREATE INDEX ordem_producao_fila_idx ON ordem_producao (prioridade) WHERE estado = 'em_curso';

CREATE TABLE ordem_item (
    id            bigserial PRIMARY KEY,
    ordem_id      bigint NOT NULL REFERENCES ordem_producao(id),
    linha_id      bigint NOT NULL REFERENCES proposta_linha(id),
    sku           text   NOT NULL CHECK (length(sku) = 15),
    cor           text   NOT NULL,
    tamanho       text   NOT NULL,
    qtd           int    NOT NULL CHECK (qtd > 0),
    roteiro       text   NOT NULL CHECK (roteiro IN ('sublimado', 'corte', 'mercadoria')),
    personalizado boolean NOT NULL,
    UNIQUE (ordem_id, linha_id)
);
CREATE INDEX ordem_item_linha_idx ON ordem_item (linha_id);

CREATE TABLE operacao (
    id         bigserial PRIMARY KEY,
    ordem_id   bigint NOT NULL REFERENCES ordem_producao(id),
    item_id    bigint REFERENCES ordem_item(id),      -- NULL: os transferes, que são por encomenda
    area       text   NOT NULL CHECK (area IN ('compras', 'armazem', 'design', 'impressao', 'calandra',
        'corte_posicional', 'corte_estendimento', 'transferes', 'envio_confeccao', 'confeccao', 'aplicacoes',
        'embalamento')),
    passo      int    NOT NULL CHECK (passo >= 0),
    necessaria int    NOT NULL CHECK (necessaria > 0),
    concluida  int    NOT NULL DEFAULT 0,             -- soma dos movimentos (cache, na mesma transação)
    CHECK (concluida BETWEEN 0 AND necessaria),
    CHECK ((item_id IS NULL) = (area = 'transferes')),
    UNIQUE (item_id, passo)
);
CREATE UNIQUE INDEX operacao_transferes_uq ON operacao (ordem_id) WHERE item_id IS NULL;
CREATE INDEX operacao_ordem_idx ON operacao (ordem_id);
CREATE INDEX operacao_area_idx ON operacao (area) WHERE concluida < necessaria;

-- Imutável: uma correção é um movimento negativo que aponta para o original, com motivo.
CREATE TABLE movimento_producao (
    id          bigserial PRIMARY KEY,
    operacao_id bigint NOT NULL REFERENCES operacao(id),
    qtd         int    NOT NULL CHECK (qtd <> 0),
    reverte_id  bigint UNIQUE REFERENCES movimento_producao(id),
    motivo      text,
    autor       bigint NOT NULL REFERENCES utilizador(id),
    em          timestamptz NOT NULL DEFAULT now(),
    CHECK ((qtd < 0) = (reverte_id IS NOT NULL)),
    CHECK (reverte_id IS NULL OR length(btrim(coalesce(motivo, ''))) > 0)
);
CREATE INDEX movimento_producao_operacao_idx ON movimento_producao (operacao_id);
CREATE INDEX movimento_producao_autor_idx ON movimento_producao (autor);
CREATE TRIGGER movimento_producao_imutavel BEFORE UPDATE OR DELETE ON movimento_producao
    FOR EACH ROW EXECUTE FUNCTION tabela_imutavel();

-- sage: um heartbeat por minuto do escritor, para a disponibilidade (KS5) e a deteção de falhas (KS6).
CREATE TABLE sage_heartbeat (
    id             bigserial PRIMARY KEY,
    dispositivo_id bigint NOT NULL REFERENCES sage_dispositivo(id),
    em             timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sage_heartbeat_em_idx ON sage_heartbeat (em);
CREATE INDEX sage_heartbeat_dispositivo_idx ON sage_heartbeat (dispositivo_id);

-- Opção B do ADR-0006: o documento de faturação criado pela API do Sage. Desligada: opção A (uma pessoa fatura).
INSERT INTO feature_flag (nome, ativa, atualizado_por) VALUES ('sage.documento_pela_api', false, 'migration');

GRANT SELECT, INSERT ON proposta_producao_concluida, ordem_item, movimento_producao, sage_heartbeat TO lacatoni_app;
GRANT SELECT, INSERT, UPDATE ON ordem_producao, operacao TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
