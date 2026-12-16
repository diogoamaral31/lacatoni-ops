-- PE-104 / C04: o cliente abandona uma alteração e a proposta volta à última versão aprovada.
-- As versões dessa alteração ficam marcadas (`desistida_em`); as que ainda estavam abertas passam a
-- `desistida`. Uma recusada continua `nao_aprovada`: a decisão do cliente não se reescreve.
ALTER TABLE proposta_versao
    ADD COLUMN desistida_em        timestamptz,
    ADD COLUMN desistida_por       bigint REFERENCES utilizador(id),
    ADD COLUMN motivo_desistencia  text;
CREATE INDEX versao_desistida_por_idx ON proposta_versao (desistida_por);

ALTER TABLE proposta_versao DROP CONSTRAINT proposta_versao_estado_check;
ALTER TABLE proposta_versao ADD CONSTRAINT proposta_versao_estado_check CHECK (estado IN
    ('rascunho', 'pendente', 'aprovada', 'nao_aprovada', 'substituida', 'desistida'));
-- um rascunho abandonado nunca chegou a ser enviado
ALTER TABLE proposta_versao DROP CONSTRAINT proposta_versao_check3;
ALTER TABLE proposta_versao ADD CONSTRAINT versao_enviada_ck CHECK (
    estado IN ('rascunho', 'desistida') OR (enviada_por IS NOT NULL AND enviada_em IS NOT NULL));
ALTER TABLE proposta_versao ADD CONSTRAINT versao_desistida_ck CHECK (
    (estado <> 'desistida' OR desistida_em IS NOT NULL)
    AND (desistida_em IS NULL OR estado IN ('desistida', 'nao_aprovada')));

CREATE OR REPLACE FUNCTION versao_guarda() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.estado <> 'rascunho' THEN
            RAISE EXCEPTION 'versão % é imutável: não se apaga (estado %)', OLD.id, OLD.estado;
        END IF;
        RETURN OLD;
    END IF;
    IF NEW.proposta_id <> OLD.proposta_id OR NEW.n <> OLD.n THEN
        RAISE EXCEPTION 'versão % é imutável: proposta e n não mudam', OLD.id;
    END IF;
    IF OLD.estado <> 'rascunho' AND
       (NEW.origem, NEW.interpretacao_id, NEW.email_envio_id, NEW.enviada_por, NEW.enviada_em,
        NEW.criada_em)
       IS DISTINCT FROM
       (OLD.origem, OLD.interpretacao_id, OLD.email_envio_id, OLD.enviada_por, OLD.enviada_em,
        OLD.criada_em) THEN
        RAISE EXCEPTION 'versão % é imutável depois de enviada', OLD.id;
    END IF;
    IF OLD.estado IN ('aprovada', 'nao_aprovada', 'substituida') AND
       (NEW.decidida_por, NEW.decidida_em, NEW.evidencia, NEW.aa)
       IS DISTINCT FROM (OLD.decidida_por, OLD.decidida_em, OLD.evidencia, OLD.aa) THEN
        RAISE EXCEPTION 'versão % é imutável: a decisão (e o AA) não se alteram', OLD.id;
    END IF;
    IF OLD.desistida_em IS NOT NULL AND
       (NEW.estado, NEW.desistida_em, NEW.desistida_por, NEW.motivo_desistencia)
       IS DISTINCT FROM (OLD.estado, OLD.desistida_em, OLD.desistida_por, OLD.motivo_desistencia) THEN
        RAISE EXCEPTION 'versão % é imutável: foi abandonada', OLD.id;
    END IF;
    IF NEW.estado <> OLD.estado AND (OLD.estado, NEW.estado) NOT IN
       (('rascunho', 'pendente'), ('pendente', 'aprovada'), ('pendente', 'nao_aprovada'),
        ('aprovada', 'substituida'), ('rascunho', 'desistida'), ('pendente', 'desistida')) THEN
        RAISE EXCEPTION 'versão % é imutável: transição % -> % não permitida',
            OLD.id, OLD.estado, NEW.estado;
    END IF;
    RETURN NEW;
END $$;
