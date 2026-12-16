-- PE-009: prova de aceitação. Correr com a conta lacatoni_ops_ro (EXECUTE AS USER).
-- Esperado: o SELECT funciona e todas as escritas falham com "permission denied".
USE [CLAREZA_1GCO];
EXECUTE AS USER = 'lacatoni_ops_ro';
SELECT TOP 1 * FROM dbo.ARTIGOS;                              -- OK
BEGIN TRY UPDATE TOP (0) dbo.ARTIGOS SET CODIGO = CODIGO WHERE 1=0; PRINT 'FALHA: escrita permitida'; END TRY
BEGIN CATCH PRINT 'OK: escrita recusada em ARTIGOS'; END CATCH;
BEGIN TRY DELETE TOP (0) FROM dbo.DOCGCCAB; PRINT 'FALHA: escrita permitida'; END TRY
BEGIN CATCH PRINT 'OK: escrita recusada em DOCGCCAB'; END CATCH;
BEGIN TRY CREATE TABLE dbo.zz_teste (i int); PRINT 'FALHA: DDL permitido'; END TRY
BEGIN CATCH PRINT 'OK: DDL recusado'; END CATCH;
REVERT;
