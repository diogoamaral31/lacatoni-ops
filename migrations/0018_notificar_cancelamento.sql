-- PE-110: o Design é avisado quando um pedido de maquete é cancelado.
ALTER TABLE notificacao DROP CONSTRAINT notificacao_tipo_check;
ALTER TABLE notificacao ADD CONSTRAINT notificacao_tipo_check CHECK (tipo IN
    ('maquete_pedida', 'maquete_entregue', 'maquete_cancelada', 'skus_por_validar', 'excecao_sage'));
