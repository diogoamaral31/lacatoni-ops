# Deploy

Passos para quando a app estiver pronta a instalar: o que há a recolher e a pedir antes, e a primeira leitura do Sage.

## Fazer já, sem esperar pelo deploy

### A. Recolher os emails de referência (PE-002a)
Até ao fim do pico (dez–jan). São a base do golden set.

1. Criar uma pasta fora do repositório e sem partilhas. Os emails podem ter nomes de menores.
2. Guardar cerca de 200 emails reais em **`.eml`**, sem mexer nas caixas. O Outlook clássico grava `.msg`, que a app não lê: usar o Outlook novo ou o da web.
3. Misturar corpo, PDF e CSV, português e inglês, e vários clientes. Incluir conversas completas e o máximo de aprovações e de pedidos de alteração.
4. Reservar um segundo lote do pico para testar no fim, sem o usar antes.
5. Não os rotular ainda, e **não os colar em chats nem em nenhum LLM** enquanto o RGPD (Q13) não estiver decidido.

### B. Acesso ao Microsoft 365 (PE-003)
> **Suspenso (2026-12-17):** o email é um servidor IMAP próprio, não Microsoft 365. Não pedir estes passos; pedir os dados de [TODO-BLOQUEADOS](TODO-BLOQUEADOS.md), secção 1.

Depende de terceiros. Desbloqueia o envio e a leitura de email reais e o login, sem o qual a app não pode ficar acessível fora da máquina.

1. Identificar o administrador do M365.
2. Decidir que caixas a app vai ler e de onde vai enviar (quantas, e se são pessoais ou partilhadas).
3. Pedir uma caixa partilhada de teste.
4. Pedir o registo da aplicação `lacatoni-ops`, com certificado e permissões de ler, criar rascunhos e enviar.
5. Pedir que o acesso fique **limitado a essas caixas** com *RBAC for Applications* no Exchange. Não dar `Mail.*` no Entra: isso abre todas as caixas da empresa.
7. Está feito quando a app lê a caixa de teste e é **recusada** noutra.

## Antes de começar
- Um telemóvel com uma app autenticadora (Google Authenticator, Microsoft Authenticator, Aegis…) para cada pessoa da administração.
- Máquina na rede da empresa, com Python 3.11 ou superior e o **ODBC Driver 18 for SQL Server**.
- O código da app numa pasta `lacatoni-ops`. Todos os comandos correm nessa pasta, em PowerShell.

## 1. Primeira leitura do Sage

1. Copiar a linha `SAGE_CONN_STR=` do `.env` do `gestao-producao-lacatoni` para o `.env` desta app. Esse ficheiro fica fora do Git; a cadeia nunca vai para o repositório.
2. Instalar:
   ```powershell
   py -m venv .venv
   .venv\Scripts\python -m pip install -e ".[sage]"
   ```
3. Testar, só a ler:
   ```powershell
   .venv\Scripts\python -m lacatoni_ops.sage --dry-run
   ```

O `--dry-run` só conta artigos e clientes. Durante o pico (dez–jan), correr fora de horas.

### 1.1 Antes de escrever no Sage (ADR-0006)

```powershell
.venv\Scripts\python -m lacatoni_ops.sage --diagnostico > C:\segredos\sage-diagnostico.txt
```

Só lê. Mostra as colunas que um artigo novo tem de preencher, que tipos de documento o Sage assina (esses nunca se escrevem por SQL) e os triggers das tabelas. Guardar o resultado fora do Git e enviá-lo ao programador. As escritas só se ligam numa **cópia** da base, nunca na real primeiro.

## 2. Gravar na app

Sem `--dry-run`, o comando grava os artigos e os clientes na base da app. O endereço da base não se lê do `.env`: define-se antes, na mesma janela.

```powershell
$env:LACATONI_DATABASE_URL = "postgresql://UTILIZADOR:PALAVRA_PASSE@SERVIDOR:5432/BASE"
.venv\Scripts\python -m lacatoni_ops.sage
```

- Entram os **clientes reais**.
- Artigos que o Sage não devolva ficam inativos, e o mesmo para clientes com código Sage (nada é apagado). Numa base com os dados de demonstração, os 4 artigos de exemplo ficam inativos.
- Para correr sozinho, ver a secção seguinte.

## 2.1 Sincronizar de 15 em 15 minutos

Só depois de a primeira leitura (secções 1 e 2) ter corrido bem à mão. A máquina é uma Windows que esteja sempre ligada, com acesso ao servidor do Sage e à base da app, e com o `.env` e o `.venv` das secções acima.

1. Gravar o URL da base num ficheiro fora da pasta do projeto, que só essa conta possa ler. Assim a palavra-passe não aparece na tarefa agendada.
2. Ver o que vai ser feito, sem registar nada:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\scripts\sage\agendar.ps1 -FicheiroBd C:\segredos\lacatoni-bd.txt -WhatIf
   ```
3. Registar (o mesmo sem `-WhatIf`). Para correr mesmo sem ninguém com sessão iniciada, acrescentar `-SemSessao` numa PowerShell de administrador.
4. Confirmar em `var\sage-sync.log` que a primeira execução terminou com `código 0`.

Para parar: `powershell -ExecutionPolicy Bypass -File .\scripts\sage\agendar.ps1 -Remover`.

- Só lê do Sage. Se uma execução ainda estiver a correr, a seguinte não faz nada.
- Se passar mais de 30 minutos sem uma leitura completa, a administração recebe um aviso na app (um por dia), desde que o worker esteja a correr sobre a mesma base. Isso também acontece depois de uma leitura feita à mão que não se chegue a agendar.

## Atenção
A ligação usa a mesma conta dos outros projetos (`sa`), que pode escrever em todo o Sage. O que o impede é o código da app, que só aceita uma instrução `SELECT` de cada vez. Ver a decisão no [runbook do Sage](runbooks/PE-009-PE-010-PE-011-sage.md).

## 3. Login e primeiro administrador
O login é próprio ([ADR-0005](adr/0005-login-proprio.md)): email e palavra-passe, e app autenticadora para a administração.

1. Criar o ficheiro `segundo_fator_key` na pasta de segredos com pelo menos 32 caracteres aleatórios (por exemplo `python -c "import secrets; print(secrets.token_urlsafe(32))"`). Guardar uma cópia no cofre: perdê-la obriga a administração a configurar o 2FA de novo.
2. Pôr a app atrás de um proxy com TLS, que tem de enviar o `X-Forwarded-For`. A app só o aceita da rede do Docker (`172.16.0.0/12`); se o proxy chegar de outro endereço, definir `PROXY_CONFIADO`. Sem isto, o limite de tentativas de login conta a empresa inteira como uma só pessoa. Em produção o cookie de sessão só segue por HTTPS; noutro ambiente com HTTPS, definir `LACATONI_HTTPS=1`.
3. Criar o **primeiro administrador**. O comando mostra um link de uso único, válido 72 h:
   ```bash
   docker compose -f deploy/docker-compose.prod.yml run --rm app python -m lacatoni_ops.platform.utilizadores --admin EMAIL "NOME"
   ```
4. Abrir o link (trocar `<endereço da app>` pelo endereço real), escolher a palavra-passe e entrar. No primeiro login, adicionar a conta na app autenticadora, confirmar com um código e **guardar os 10 códigos de recuperação** fora do telemóvel.
5. Os outros utilizadores criam-se na página Utilizadores: a app mostra o link para entregar a cada pessoa (por mensagem direta, nunca num grupo). Com o correio ligado (secção 4), há também "Enviar por email".
6. Confirmar que um email que não foi criado na app é recusado e que, depois de 5 palavras-passe erradas, a conta fica bloqueada 15 minutos.

Esqueceu-se da palavra-passe: a administração gera um link novo ("Link de acesso"). Perdeu o telemóvel sem códigos de recuperação: outro administrador carrega em "Repor 2FA" ou, se não houver outro, `--repor-2fa EMAIL` no servidor.

## 4. Correio da Lacatoni (IMAP e SMTP)

O email é um servidor próprio. Pedir ao responsável: o servidor e as portas (IMAP 993, SMTP 587 com STARTTLS), a
caixa de onde a app envia e as que lê, e uma senha **só para a app** em cada caixa (se o servidor o permitir).

1. No servidor da app, as variáveis `LACATONI_IMAP_HOST`, `LACATONI_SMTP_HOST`, `LACATONI_EMAIL_REMETENTE` e
   `LACATONI_URL_PUBLICA` (o endereço https da app, para os links nos emails). O compose de produção passa-as à app e
   ao worker. A senha vai no ficheiro `email_senha` da pasta de segredos, que tem de existir mesmo vazio (ou uma por
   caixa: `LACATONI_EMAIL_SENHA_<CAIXA>_FILE`, a acrescentar ao compose).
2. `LACATONI_AUTHSERV_ID`: o nome com que o servidor de correio assina o cabeçalho `Authentication-Results` (o
   primeiro campo, por exemplo `mx.lacatoni.pt`). Sem ele, a app e o worker não arrancam em produção com o IMAP
   ligado: um cabeçalho forjado pelo remetente passaria por bom (PE-602).
3. A leitura é só de leitura (não marca nada como lido) e começa nas caixas registadas na app.
4. Está feito quando um envio de teste chega a uma caixa externa e a resposta aparece na triagem.

Sem `LACATONI_SMTP_HOST`, em produção a app recusa enviar em vez de fingir que enviou.

## 5. Escritor de artigos no Sage (ADR-0006)

Só depois do diagnóstico (1.1), numa **cópia** da base do Sage, e com a flag `sage.escrita` ligada pelo
**superadmin** (`python -m lacatoni_ops.platform.flags --ligar sage.escrita --autor EMAIL`). Esse papel ainda não existe:
até ser criado, o comando recusa toda a gente. O diagnóstico tem de dizer que `ARTIGOS.CODIGO` é único; se não for, não ligar.

1. Na página **Sage** (administração), autorizar um dispositivo "escritor" e guardar o token num ficheiro fora do
   Git (por exemplo `C:\segredos\escritor-token`). O escritor roda-o sozinho de 24 em 24 horas e grava-o ali.
2. Variáveis de ambiente na máquina da Lacatoni: `LACATONI_BRIDGE_URL` (https), `SAGE_ESCRITOR_TOKEN_FILE` e
   `SAGE_ARTIGOS_COLUNAS` (as colunas obrigatórias de `ARTIGOS` que o diagnóstico mostrou, com os valores a usar).
3. Testar um ciclo: `.venv\Scripts\python -m lacatoni_ops.sage --escrever --uma-vez`.
4. Depois, a correr sempre (um ciclo por minuto, que é também o heartbeat do KS5). Agendar só com acordo, fora do
   pico de carga do servidor.

O escritor só cria artigos. As faturas cria-as uma pessoa no Sage e regista-as na proposta (opção A).

## Resto da instalação
- O que fazer quando algo falha: [runbook de incidentes](runbooks/PE-214-incidentes.md).
- Teste de carga, numa base vazia: `scripts/carga.py`.
- Entrega, observabilidade, segredos e worker: [runbook de operação](runbooks/PE-125-126-127-operacao.md).
- Arranque do piloto com os comerciais: [runbook PE-124](runbooks/PE-124-adocao.md).
- Backup e restauro: [runbook PE-212](runbooks/PE-212-backup-restauro.md).
- A app tem de estar atrás de um proxy com TLS (secção 3).
