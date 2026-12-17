-- PE-118: resultado das verificações diárias de KPI (para já, o KP4). Uma linha por dia; não se edita.
CREATE TABLE kpi_verificacao (
    kpi           text        NOT NULL,
    dia           date        NOT NULL,
    valor         int         NOT NULL CHECK (valor >= 0),
    verificada_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kpi, dia)
);
CREATE TRIGGER kpi_verificacao_no_update_delete BEFORE UPDATE OR DELETE ON kpi_verificacao
    FOR EACH ROW EXECUTE FUNCTION tabela_imutavel();
GRANT SELECT, INSERT ON kpi_verificacao TO lacatoni_app;
