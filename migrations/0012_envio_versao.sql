-- PE-112: envio da versão ao cliente. Pré-visualização e confirmação humana; o PDF guardado é o enviado.
CREATE TABLE envio_versao (
    id            bigserial PRIMARY KEY,
    versao_id     bigint NOT NULL REFERENCES proposta_versao(id),
    para          text   NOT NULL CHECK (para = lower(para) AND para LIKE '%@%'),
    assunto       text   NOT NULL,
    corpo         text   NOT NULL,
    pdf_hash      text   NOT NULL CHECK (pdf_hash ~ '^[0-9a-f]{64}$'),
    conteudo_hash text   NOT NULL,               -- da versão no momento da pré-visualização
    estado        text   NOT NULL DEFAULT 'preparado' CHECK (estado IN
        ('preparado', 'a_enviar', 'enviado_canal', 'enviado', 'falhado', 'substituido')),
    preparado_por bigint NOT NULL REFERENCES utilizador(id),
    preparado_em  timestamptz NOT NULL DEFAULT now(),
    confirmado_por bigint REFERENCES utilizador(id),
    confirmado_em timestamptz,
    message_id    text,                          -- internetMessageId devolvido pelo canal
    tentativas    int    NOT NULL DEFAULT 0,
    erro          text,
    CHECK ((estado IN ('enviado_canal', 'enviado')) = (message_id IS NOT NULL))
);
CREATE INDEX envio_versao_versao_idx ON envio_versao (versao_id);
CREATE INDEX envio_versao_prep_idx ON envio_versao (preparado_por);
CREATE INDEX envio_versao_conf_idx ON envio_versao (confirmado_por);
-- no máximo um envio concluído por versão
CREATE UNIQUE INDEX envio_versao_enviado_uq ON envio_versao (versao_id) WHERE estado = 'enviado';
GRANT SELECT, INSERT, UPDATE ON envio_versao TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
