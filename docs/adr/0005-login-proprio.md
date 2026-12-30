# ADR-0005 · Login próprio, com 2FA só para a administração (PE-008)

- **Estado:** Aceite e implementado · 2026-12-22 · Decisor: Diogo Amaral · **Substitui o [ADR-0001](0001-login-sso.md)**
- **Contexto:** o ADR-0001 assumia Microsoft 365, mas o email é um servidor IMAP próprio e não há tenant Entra. Sem
  fornecedor de identidade, a app tem de autenticar ela própria. A app passa a ser a de gestão de produção (o
  `gestao-producao-lacatoni` vai ser descontinuado), por isso tem de funcionar sozinha.
- **Decisão:** email e palavra-passe guardados na app. A **administração** tem um segundo fator obrigatório com uma app
  autenticadora (TOTP, RFC 6238); os outros papéis entram só com palavra-passe. Os papéis continuam a ser geridos na app.
- **Alternativas:** contas Entra só para o login (rejeitada: um tenant e licenças só para isto); outro fornecedor OpenID
  Connect com MFA (rejeitada por agora: mais uma conta e mais um ponto de falha para ~10 pessoas); 2FA para todos
  (rejeitada pelo Diogo: só a administração mexe em utilizadores, papéis e flags).

## Como funciona

- **Contas novas:** quem cria a conta (a administração na app, ou o comando `--admin` para a primeira) recebe um **link de
  uso único, válido 72 h**, que entrega à pessoa. É ela que escolhe a palavra-passe. Com o servidor de email ligado e
  `LACATONI_URL_PUBLICA` definida, a administração também o pode enviar por email (2026-12-28). O mesmo link serve para repor uma palavra-passe esquecida.
- **Palavras-passe:** scrypt (N=2^15, r=8, p=1) com sal por conta. 12 a 128 caracteres, sem as mais óbvias nem o próprio
  email. Uma palavra-passe nova termina todas as sessões dessa pessoa.
- **Bloqueio:** 5 falhas por conta ou 30 por IP em 15 minutos recusam novas tentativas (HTTP 429). Uma conta que não
  existe demora o mesmo a recusar.
- **Segundo fator (administração):** no primeiro login a pessoa adiciona a conta na app autenticadora (link `otpauth://`
  ou segredo escrito à mão) e confirma com um código. Recebe **10 códigos de recuperação** de uso único, mostrados uma vez.
  Cada código TOTP só serve uma vez. O desafio expira em 5 minutos e aceita 5 tentativas.
- **Segredo TOTP:** não se guarda. Deriva-se de `LACATONI_2FA_SECRET` com HMAC e de um valor aleatório por conta. Uma
  cópia da base não chega para gerar códigos. **Trocar a chave obriga todos os administradores a configurar de novo**
  (`--repor-2fa`).
- **Promoção a administrador:** termina as sessões da pessoa; no login seguinte é pedida a configuração do 2FA.
- **Repor o 2FA** (telemóvel perdido sem códigos): outro administrador na página Utilizadores, ou o comando `--repor-2fa`.
- **Sessões:** no servidor, 10 h, cookie `HttpOnly`, `SameSite=Strict`, `Secure` em produção ou com `LACATONI_HTTPS=1`.
- **Auditoria:** `convite_criado`, `senha_definida`, `segundo_fator_configurado`, `codigo_recuperacao_usado`,
  `segundo_fator_reposto`, além dos eventos que já existiam.

## Consequências

- A app passa a guardar hashes de palavras-passe: a base e as cópias de segurança são dados sensíveis.
- Não há "esqueci-me da palavra-passe" automático; pede-se um link novo à administração.
- O ecrã mostra um QR code gerado no servidor; o segredo também pode ser escrito à mão.
- As colunas `entra_oid` da migração 0016 ficam sem uso (as migrações não apagam colunas).
- A app tem de estar atrás de um proxy com TLS: a palavra-passe passa no pedido de login.
