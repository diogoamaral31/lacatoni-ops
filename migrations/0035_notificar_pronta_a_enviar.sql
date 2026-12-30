-- PE-609: quando chega a última maquete de uma proposta, o comercial recebe "Pronta a enviar" (em vez de mais um
-- "Maquete entregue"). Só se acrescenta um tipo.
ALTER TABLE notificacao DROP CONSTRAINT notificacao_tipo_check;
ALTER TABLE notificacao ADD CONSTRAINT notificacao_tipo_check CHECK (tipo IN
    ('maquete_pedida', 'maquete_entregue', 'maquete_cancelada', 'skus_por_validar', 'skus_rejeitados',
     'excecao_sage', 'alerta', 'pronta_a_enviar'));
