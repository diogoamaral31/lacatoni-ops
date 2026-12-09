// Dados do painel de acompanhamento. Atualizar à mão no fim de cada lote (ou gerar a partir do CI).
// estado: feito | parcial | pendente | bloqueado
window.ESTADO = {
  atualizado: "2026-12-09",
  testes: 466, cobertura: 93, migracoes: 12,
  tickets: [
    // S1
    ["S1 · Fundações", "PE-001", "Medir baselines dos KPIs no pico", "bloqueado", "Precisa da leitura do Sage e do pico (dez–jan)."],
    ["S1 · Fundações", "PE-002a", "Recolher emails do golden set", "bloqueado", "Depende de ti e dos comerciais."],
    ["S1 · Fundações", "PE-002b", "Rotular o golden set", "bloqueado", "Depois do pico."],
    ["S1 · Fundações", "PE-003", "Spike Microsoft Graph", "bloqueado", "Consentimento do admin M365."],
    ["S1 · Fundações", "PE-004", "Spike API COM do Sage 100c", "bloqueado", "Empresa de testes do Sage."],
    ["S1 · Fundações", "PE-005", "Spike importação Excel (fallback)", "bloqueado", "Empresa de testes do Sage."],
    ["S1 · Fundações", "PE-006", "Engenharia reversa dos SKUs", "parcial", "Decomposição e classificação feitas; falta confirmar o XX com o Sage real."],
    ["S1 · Fundações", "PE-007", "Fundação do repositório", "feito", "Módulos, CI, migrações, fila, flags, testes de arquitetura."],
    ["S1 · Fundações", "PE-008", "Autenticação, papéis e auditoria", "parcial", "Papéis, autorização e auditoria feitos; falta o login SSO."],
    ["S1 · Fundações", "PE-009", "Conta Sage só de leitura", "parcial", "Scripts e runbook prontos; falta executá-los."],
    ["S1 · Fundações", "PE-010", "Ambiente de testes do Sage", "bloqueado", "Precisa da empresa de testes."],
    ["S1 · Fundações", "PE-011", "Inventário e rotação do sa", "bloqueado", "Só depois do pico."],
    ["S1 · Fundações", "PE-012", "Contrato Bridge ↔ app", "parcial", "Rascunho v0 (OpenAPI + JSON Schema)."],
    // F1
    ["F1 · Propostas", "PE-101", "Clientes e contactos", "feito", "Importação, contactos, domínios, 'pode aprovar'."],
    ["F1 · Propostas", "PE-102", "Catálogos de codificação", "feito", "Prefixo, molde, malha, cor, tamanho."],
    ["F1 · Propostas", "PE-103", "Modelo de proposta e versões", "feito", "Versões imutáveis, linhas, personalizações."],
    ["F1 · Propostas", "PE-104", "Máquina de estados", "feito", "Estado da proposta derivado; cobertura 100 %."],
    ["F1 · Propostas", "PE-105", "Diff entre versões", "parcial", "Motor pronto; falta mostrá-lo na interface."],
    ["F1 · Propostas", "PE-106", "Tabela de preços", "feito", "Importação tudo-ou-nada, vigências, teto de edição."],
    ["F1 · Propostas", "PE-107", "Editor de proposta", "parcial", "Primeira versão da app em http://localhost:8000 (editor, resposta do cliente, Design, SKUs, preços, KPIs). Falta grelha cor×tamanho, edição simultânea e SSO."],
    ["F1 · Propostas", "PE-108", "Pipeline comercial", "pendente", "Próximo da lista."],
    ["F1 · Propostas", "PE-109", "Pesquisa e pedido de artigo novo", "feito", "Pesquisa registada, pedido com motivo."],
    ["F1 · Propostas", "PE-110", "Tarefas de Design e maquetes", "feito", "Maquetes imutáveis, C10, tempo em design."],
    ["F1 · Propostas", "PE-111", "Object storage", "feito", "Hash, tipo, limites, URLs temporários."],
    ["F1 · Propostas", "PE-112", "PDF da versão e envio", "parcial", "PDF, pré-visualização, envio idempotente; falta o adaptador Graph."],
    ["F1 · Propostas", "PE-113", "Registo da resposta do cliente", "feito", "C01, C02, C03; nunca aprovação parcial."],
    ["F1 · Propostas", "PE-114", "Gerador de SKU", "feito", "10 000 casos de propriedades; reutiliza vs colide."],
    ["F1 · Propostas", "PE-115", "Guardrail de aprovação de SKUs", "feito", "Segregação, KN4, duas pessoas para desligar."],
    ["F1 · Propostas", "PE-116", "Validação de personalizações", "feito", "NOME/NUMC contra quantidades."],
    ["F1 · Propostas", "PE-117", "Canais e notificações", "parcial", "Portas, falso e outbox; falta o adaptador Graph."],
    ["F1 · Propostas", "PE-118", "Instrumentação e painel de KPIs", "parcial", "KN2, KN4, KN7, KN8, KN9, KP4; faltam os do Sage e LLM."],
    ["F1 · Propostas", "PE-119", "Calendário útil", "feito", "Feriados, fim de semana, hora de Lisboa."],
    ["F1 · Propostas", "PE-120", "Exportação Excel para o Sage", "bloqueado", "Depende do PE-005."],
    ["F1 · Propostas", "PE-121", "Piloto F1", "pendente", "Depois da interface."],
    ["F1 · Propostas", "PE-122", "Sincronização de artigos e clientes", "feito", "Leitura read-only; atraso ≤ 15 min."],
    ["F1 · Propostas", "PE-123", "Manutenção de catálogos", "pendente", ""],
    ["F1 · Propostas", "PE-124", "Adoção e formação", "pendente", "Depende da interface."],
    ["F1 · Propostas", "PE-125", "Ambientes e entrega contínua", "pendente", "Operação."],
    ["F1 · Propostas", "PE-126", "Observabilidade e alertas", "pendente", "Operação."],
    ["F1 · Propostas", "PE-127", "Segredos e cofre", "pendente", "Operação."],
    // F2..F5 agrupados
    ["F2 · Sage 100c", "PE-201…216", "Outbox, Bridge, handlers, confirmação, backup, cutover", "bloqueado", "Toda a fase depende da empresa de testes do Sage."],
    ["F3 · LLM em shadow", "PE-301…315", "Ingestão, triagem, extratores, avaliação, segurança", "bloqueado", "Depende do Graph, do golden set e do RGPD (D16)."],
    ["F4 · LLM assistido", "PE-401…405", "Revisão e aplicação de sugestões", "bloqueado", "Depende da F3."],
    ["F5 · Autonomia", "PE-501…503", "Canal in-app, desligar guardrail, webhooks", "bloqueado", "Depende das fases anteriores."]
  ],
  // Estados da proposta: [id, rótulo, descrição, ticket, x, y, tipo]
  estados: [
    ["em_preparacao", "Em preparação", "O comercial monta a versão: linhas, preços, personalizações.", "PE-103/104", 0, 0],
    ["aguarda_design", "Aguarda Design", "Há artigos novos sem maquete entregue.", "PE-110", 1, 0],
    ["aguarda_cliente", "Aguarda cliente", "Versão enviada (pendente). Só o cliente pode decidir.", "PE-112/113", 2, 0],
    ["a_codificar", "A codificar", "Aprovada com artigos novos: gerar os SKUs.", "PE-114", 3, 0],
    ["aguarda_validacao_sku", "Aguarda validação de SKU", "Guardrail: uma pessoa valida os SKUs gerados.", "PE-115", 4, 0],
    ["a_registar_sage", "A registar no Sage", "Pronta para criar a encomenda no Sage.", "PE-201", 5, 0],
    ["erro_sage", "Erro Sage", "O registo falhou; reprocessar.", "PE-208", 5, 1],
    ["registada", "Registada", "Encomenda confirmada no Sage.", "PE-207", 6, 0],
    ["em_producao", "Em produção", "A produção pegou na encomenda.", "PE-210", 7, 0],
    ["cancelada", "Cancelada", "Motivo obrigatório; possível até entrar em produção.", "PE-104", 3, 1]
  ],
  modulos: [
    ["catalogo", "Catálogo", "SKUs, hierarquia, validação, guardrail, pesquisa"],
    ["comercial", "Comercial", "Propostas, versões, preços, respostas do cliente"],
    ["design", "Design", "Tarefas e maquetes"],
    ["comunicacao", "Comunicação", "Canais e notificações"],
    ["sage", "Sage", "Leitura e sincronização (read-only)"],
    ["kpi", "KPI", "Queries e painel"]
  ],
  arestas: [["comercial","catalogo"],["sage","comercial"],["design","comercial"],["design","catalogo"],["comunicacao","comercial"],["kpi","comercial"],["kpi","design"],["kpi","catalogo"]],
  tuas: [
    ["Empresa de testes do Sage 100c", "Desbloqueia PE-004/005/010 e toda a F2"],
    ["Consentimento M365 e caixa de teste", "Desbloqueia Graph (PE-003/117/112)"],
    ["Executar os scripts da conta só de leitura (PE-009)", "Já estão em scripts/sage e no runbook"],
    ["Responder Q4, Q6, Q10", "Estão a correr com valores por omissão"],
    ["Confirmar ADR-0001 (login SSO)", "Antes do primeiro endpoint web"]
  ]
};
