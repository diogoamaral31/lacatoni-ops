# ADR-0001 · Método de login (PE-008)

- **Estado:** **Substituído pelo [ADR-0005](0005-login-proprio.md)** (2026-12-22): login próprio. O código deste ADR foi
  removido. Proposto a 2026-12-09, aceite a 2026-12-16 · Decisor: Diogo Amaral
- **A rever (2026-12-17):** o pressuposto do contexto é falso. O email é um servidor IMAP próprio, não Microsoft 365, por
  isso pode não haver tenant. O código fala OpenID Connect; falta decidir o fornecedor (ver
  [TODO-BLOQUEADOS](../TODO-BLOQUEADOS.md)).
- **Contexto:** a Lacatoni já usa Microsoft 365 (P8). Precisa de MFA e de revogação central.
- **Decisão:** SSO por OpenID Connect com Microsoft Entra ID; MFA imposto por acesso condicional
  no tenant. A app não guarda palavras-passe. Os papéis (`utilizador_papel`) são geridos na app,
  não no Entra, para que a segregação de funções seja auditada na nossa auditoria.
- **Alternativas:** Supabase Auth (acopla ao stack da produção atual, Q12); palavra-passe local
  (rejeitada: sem MFA nem revogação central).
- **Consequências:** depende do consentimento do administrador M365 (o mesmo pedido do PE-003);
  um utilizador desativado no Entra perde o acesso no próximo token; `utilizador.ativo` cobre o
  caso de querermos cortar o acesso só à app.
- **Implementação:** código de autorização com PKCE (`platform/oidc.py`), sessões no servidor (10 h) e ligação da conta pelo
  `oid` no primeiro login (`platform/sessoes.py`). Não há criação automática de utilizadores. Testado só contra um
  fornecedor falso: **falta validar com o tenant real**.
- **Por decidir:** o cliente autentica-se com segredo; passar a certificado exige mudar a troca do código.
