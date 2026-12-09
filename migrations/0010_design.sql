-- PE-110: tarefas de Design e maquetes (módulo design).
CREATE TABLE design_tarefa (
    id               bigserial PRIMARY KEY,
    proposta_id      bigint NOT NULL REFERENCES proposta(id),
    pedido_artigo_id bigint NOT NULL REFERENCES pedido_artigo(id),
    briefing         text   NOT NULL CHECK (length(btrim(briefing)) > 0),
    prazo            timestamptz,
    responsavel_id   bigint REFERENCES utilizador(id),
    criada_por       bigint NOT NULL REFERENCES utilizador(id),
    criada_em        timestamptz NOT NULL DEFAULT now(),
    estado           text   NOT NULL DEFAULT 'pedida' CHECK (estado IN ('pedida', 'entregue', 'cancelada'))
);
-- uma tarefa viva por artigo novo de cada proposta
CREATE UNIQUE INDEX design_tarefa_viva_uq ON design_tarefa (proposta_id, pedido_artigo_id)
    WHERE estado <> 'cancelada';
CREATE INDEX design_tarefa_pedido_idx ON design_tarefa (pedido_artigo_id);
CREATE INDEX design_tarefa_resp_idx ON design_tarefa (responsavel_id);
CREATE INDEX design_tarefa_criada_idx ON design_tarefa (criada_por);

-- anexos do briefing: só referências a ficheiros já guardados no armazém (PE-111)
CREATE TABLE design_anexo (
    id         bigserial PRIMARY KEY,
    tarefa_id  bigint NOT NULL REFERENCES design_tarefa(id),
    hash       text   NOT NULL CHECK (hash ~ '^[0-9a-f]{64}$'),
    nome       text   NOT NULL,
    UNIQUE (tarefa_id, hash)
);

-- cada entrega é uma maquete nova e imutável (C10)
CREATE TABLE maquete (
    id          bigserial PRIMARY KEY,
    tarefa_id   bigint NOT NULL REFERENCES design_tarefa(id),
    n           int    NOT NULL CHECK (n >= 1),
    hash        text   NOT NULL CHECK (hash ~ '^[0-9a-f]{64}$'),
    nome        text   NOT NULL,
    entregue_por bigint NOT NULL REFERENCES utilizador(id),
    entregue_em timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tarefa_id, n)
);
CREATE INDEX maquete_entregue_por_idx ON maquete (entregue_por);

-- pedidos de alteração à maquete; o tempo em `aguarda_design` conta de cada um até à entrega seguinte
CREATE TABLE maquete_alteracao (
    id         bigserial PRIMARY KEY,
    tarefa_id  bigint NOT NULL REFERENCES design_tarefa(id),
    apos_n     int    NOT NULL,                 -- pede-se alteração à maquete n
    motivo     text   NOT NULL CHECK (length(btrim(motivo)) > 0),
    pedida_por bigint NOT NULL REFERENCES utilizador(id),
    pedida_em  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tarefa_id, apos_n)
);
CREATE INDEX maquete_alteracao_por_idx ON maquete_alteracao (pedida_por);

-- a versão da proposta aponta para uma maquete concreta, fixada no envio e imutável
CREATE TABLE versao_maquete (
    versao_id        bigint NOT NULL REFERENCES proposta_versao(id),
    pedido_artigo_id bigint NOT NULL REFERENCES pedido_artigo(id),
    maquete_id       bigint NOT NULL REFERENCES maquete(id),
    PRIMARY KEY (versao_id, pedido_artigo_id)
);
CREATE INDEX versao_maquete_pedido_idx ON versao_maquete (pedido_artigo_id);
CREATE INDEX versao_maquete_maquete_idx ON versao_maquete (maquete_id);

CREATE TRIGGER maquete_no_update_delete BEFORE UPDATE OR DELETE ON maquete
    FOR EACH ROW EXECUTE FUNCTION tabela_imutavel();
CREATE TRIGGER maquete_alteracao_no_update_delete BEFORE UPDATE OR DELETE ON maquete_alteracao
    FOR EACH ROW EXECUTE FUNCTION tabela_imutavel();
CREATE TRIGGER versao_maquete_no_update_delete BEFORE UPDATE OR DELETE ON versao_maquete
    FOR EACH ROW EXECUTE FUNCTION tabela_imutavel();

GRANT SELECT, INSERT, UPDATE ON design_tarefa TO lacatoni_app;
GRANT SELECT, INSERT ON design_anexo, maquete, maquete_alteracao, versao_maquete TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
