-- PE-118: baselines e metas dos KPIs, versionadas (uma linha nova por alteração; nunca se edita).
CREATE TABLE kpi_baseline (
    id          bigserial PRIMARY KEY,
    kpi         text   NOT NULL,
    valor       double precision,           -- NULL = baseline não mensurável (meta passa a absoluta)
    nota        text   NOT NULL,
    definida_por bigint NOT NULL REFERENCES utilizador(id),
    definida_em timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX kpi_baseline_kpi_idx ON kpi_baseline (kpi, id);
CREATE INDEX kpi_baseline_por_idx ON kpi_baseline (definida_por);
CREATE TRIGGER kpi_baseline_no_update_delete BEFORE UPDATE OR DELETE ON kpi_baseline
    FOR EACH ROW EXECUTE FUNCTION tabela_imutavel();
GRANT SELECT, INSERT ON kpi_baseline TO lacatoni_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO lacatoni_app;
