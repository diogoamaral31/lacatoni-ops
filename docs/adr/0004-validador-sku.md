# ADR-0004 · Quem aprova SKUs: papel `validador_sku` (Q10)

- **Estado:** Aceite · 2026-12-11 · Decisor: Diogo Amaral
- **Contexto:** enquanto a guardrail de aprovação humana (D17, flag `sku.aprovacao_humana`) estiver
  ativa, um SKU gerado só segue para o Sage depois de validado.
- **Decisão:** existe o papel **`validador_sku`**, atribuível na administração. Segregação de
  funções: quem valida não pode ter aprovado a versão; desligar a guardrail exige duas pessoas.
  Validar pode ser aprovar, corrigir (com motivo e tipo de erro, conta para o KN4) ou rejeitar.
- **Alternativas:** limitar à administração (concentra a carga e mistura papéis).
- **Consequências:** a administração tem de atribuir o papel a pelo menos uma pessoa antes de
  haver propostas aprovadas com artigos novos, senão ficam em "Aguarda validação SKU". Já
  implementado no PE-115; o critério para desligar a guardrail continua por confirmar (A10).
