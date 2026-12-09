-- Índice em falta na FK de 0002 (encontrado pelo teste de FKs sem índice).
CREATE INDEX auditoria_utilizador_idx ON auditoria (utilizador_id);
