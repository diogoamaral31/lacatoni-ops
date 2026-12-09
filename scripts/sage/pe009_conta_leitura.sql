-- PE-009: conta SQL só de leitura para o Sage. ADITIVO: não altera contas nem objetos existentes.
-- NÃO EXECUTADO. O Diogo corre-o com a conta `sa` (SSMS ou sqlcmd), fora de horas, na instância do Sage.
-- Substituir <PALAVRA_PASSE> por uma gerada no cofre; nunca a gravar neste ficheiro.
-- Tabelas usadas pelas queries atuais (sage_con/queries e lacatoni_sage/queries):
--   DOCGCCAB, DOCGCLIN, CLDOCGC, CLIENTES, ARTIGOS.
-- PE-006/PE-122 podem precisar de mais tabelas de artigos: acrescentar aqui, com revisão.

USE [master];
CREATE LOGIN lacatoni_ops_ro WITH PASSWORD = N'<PALAVRA_PASSE>', CHECK_POLICY = ON,
    DEFAULT_DATABASE = [CLAREZA_1GCO];

USE [CLAREZA_1GCO];
CREATE USER lacatoni_ops_ro FOR LOGIN lacatoni_ops_ro;
GRANT SELECT ON dbo.DOCGCCAB TO lacatoni_ops_ro;
GRANT SELECT ON dbo.DOCGCLIN TO lacatoni_ops_ro;
GRANT SELECT ON dbo.CLDOCGC  TO lacatoni_ops_ro;
GRANT SELECT ON dbo.CLIENTES TO lacatoni_ops_ro;
GRANT SELECT ON dbo.ARTIGOS  TO lacatoni_ops_ro;
-- Nenhum outro GRANT, nenhum papel db_datareader/db_owner.
