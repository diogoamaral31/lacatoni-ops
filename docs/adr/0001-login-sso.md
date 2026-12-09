# ADR-0001 · Método de login (PE-008)

- **Estado:** Proposto · 2026-12-09 · Decisores: Diogo Amaral (a confirmar)
- **Contexto:** a Lacatoni já usa Microsoft 365 (P8). Precisa de MFA e de revogação central.
- **Decisão:** SSO por OpenID Connect com Microsoft Entra ID; MFA imposto por acesso condicional
  no tenant. A app não guarda palavras-passe. Os papéis (`utilizador_papel`) são geridos na app,
  não no Entra, para que a segregação de funções seja auditada na nossa auditoria.
- **Alternativas:** Supabase Auth (acopla ao stack da produção atual, Q12); palavra-passe local
  (rejeitada: sem MFA nem revogação central).
- **Consequências:** depende do consentimento do administrador M365 (o mesmo pedido do PE-003);
  um utilizador desativado no Entra perde o acesso no próximo token; `utilizador.ativo` cobre o
  caso de querermos cortar o acesso só à app.
- **Por fazer:** a integração OIDC propriamente dita entra com o primeiro endpoint web (PE-107).
