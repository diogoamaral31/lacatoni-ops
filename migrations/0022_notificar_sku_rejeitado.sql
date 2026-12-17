-- PE-115: o comercial é avisado quando a guardrail rejeita SKUs da sua proposta.
ALTER TABLE notificacao DROP CONSTRAINT notificacao_tipo_check;
ALTER TABLE notificacao ADD CONSTRAINT notificacao_tipo_check CHECK (tipo IN
    ('maquete_pedida', 'maquete_entregue', 'maquete_cancelada', 'skus_por_validar', 'skus_rejeitados',
     'excecao_sage', 'alerta'));
