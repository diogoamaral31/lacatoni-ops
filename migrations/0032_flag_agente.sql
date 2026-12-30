-- PE-605 (ADR-0007): o agente de pedidos. Desligado por omissão; com ele desligado, nenhum email novo chega ao LLM e
-- os jobs que já estavam na fila ficam à espera.
INSERT INTO feature_flag (nome, ativa, atualizado_por) VALUES ('agente.pedidos', false, 'migration');
