-- PE-110: quem cancelou uma tarefa de Design, quando e porquê. O tempo à espera do Design pára aí.
ALTER TABLE design_tarefa
    ADD COLUMN cancelada_em         timestamptz,
    ADD COLUMN cancelada_por        bigint REFERENCES utilizador(id),
    ADD COLUMN motivo_cancelamento  text;
ALTER TABLE design_tarefa ADD CONSTRAINT design_tarefa_cancelamento_ck CHECK (
    estado <> 'cancelada' OR (cancelada_em IS NOT NULL AND length(btrim(motivo_cancelamento)) > 0));
CREATE INDEX design_tarefa_cancelada_por_idx ON design_tarefa (cancelada_por);
