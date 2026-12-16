-- PE-126: os alertas de operação chegam à administração como avisos na app.
ALTER TABLE notificacao DROP CONSTRAINT notificacao_tipo_check;
ALTER TABLE notificacao ADD CONSTRAINT notificacao_tipo_check CHECK (tipo IN
    ('maquete_pedida', 'maquete_entregue', 'maquete_cancelada', 'skus_por_validar', 'excecao_sage', 'alerta'));
