-- PE-124: arranque do piloto (propostas que já estavam em curso) e uso da app por semana.

-- Cada proposta em curso fica tratada uma vez: ou foi importada, ou ficou de fora com motivo.
CREATE TABLE proposta_em_curso (
    referencia  text        PRIMARY KEY CHECK (length(btrim(referencia)) > 0),
    cliente     text        NOT NULL,      -- como veio na lista
    proposta_id bigint      UNIQUE REFERENCES proposta(id),
    motivo      text        CHECK (length(btrim(motivo)) > 0),
    por         bigint      NOT NULL REFERENCES utilizador(id),
    em          timestamptz NOT NULL DEFAULT now(),
    CHECK ((proposta_id IS NULL) <> (motivo IS NULL))
);
CREATE INDEX proposta_em_curso_por_idx ON proposta_em_curso (por);

-- Pedidos de clientes recebidos em cada semana (segunda-feira), contados à mão enquanto o correio não estiver ligado.
CREATE TABLE uso_semana (
    semana  date        PRIMARY KEY CHECK (extract(isodow FROM semana) = 1),
    pedidos int         NOT NULL CHECK (pedidos >= 0),
    por     bigint      NOT NULL REFERENCES utilizador(id),
    em      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX uso_semana_por_idx ON uso_semana (por);

GRANT SELECT, INSERT, UPDATE ON proposta_em_curso, uso_semana TO lacatoni_app;
