-- PE-117: notificações internas em caixa de saída (outbox). A transição de estado só insere
-- uma linha aqui; o envio é assíncrono, por isso uma falha do canal nunca a bloqueia.
CREATE TABLE notificacao (
    id               bigserial PRIMARY KEY,
    chave            text   NOT NULL UNIQUE,         -- idempotência: uma por evento
    tipo             text   NOT NULL CHECK (tipo IN
        ('maquete_pedida', 'maquete_entregue', 'skus_por_validar', 'excecao_sage')),
    proposta_id      bigint REFERENCES proposta(id),
    destinatario_papel text NOT NULL,
    destinatario_id  bigint REFERENCES utilizador(id),
    assunto          text   NOT NULL,
    corpo            text   NOT NULL,
    estado           text   NOT NULL DEFAULT 'pendente' CHECK (estado IN ('pendente', 'enviada', 'falhada')),
    tentativas       int    NOT NULL DEFAULT 0,
    erro             text,
    criada_em        timestamptz NOT NULL DEFAULT now(),
    enviada_em       timestamptz,
    CHECK ((estado = 'enviada') = (enviada_em IS NOT NULL))
);
CREATE INDEX notificacao_proposta_idx ON notificacao (proposta_id);
CREATE INDEX notificacao_destinatario_idx ON notificacao (destinatario_id);
CREATE INDEX notificacao_pendentes_idx ON notificacao (id) WHERE estado <> 'enviada';
GRANT SELECT, INSERT, UPDATE ON notificacao TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
