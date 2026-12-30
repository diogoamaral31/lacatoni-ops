# Runbook · Incidentes (PE-214)

Para quem está de plantão. Cada secção diz como se nota o problema, o que fazer e como confirmar que passou.

| Quem | Contacto |
| :--- | :--- |
| Dono da app | *por definir pela Lacatoni* |
| Plantão | *por definir pela Lacatoni* |
| Servidor, rede e email | *por definir pela Lacatoni* |

Os nomes e os contactos não se escrevem aqui, porque o repositório é público. Ficam numa cópia interna.

Os comandos correm no servidor da app, na pasta do projeto, com `IMAGE` e `SECRETS_DIR` definidos como no deploy:

```bash
C="docker compose -f deploy/docker-compose.prod.yml"
```

## Primeiro: ver o que se passa

1. Abrir **Alertas** na app (administração). Se a app não abre, `curl http://127.0.0.1:8000/readyz` no servidor.
2. `$C ps` mostra se a `app` e o `worker` estão a correr. `$C logs --tail 100 worker` mostra os últimos erros.
3. Um erro inesperado mostra "erro interno (pedido …)". Procurar esse código com `$C logs app | grep CÓDIGO`.

| Alerta ou sintoma | Secção |
| :--- | :--- |
| `worker_parado`, avisos por enviar | 1 |
| "comando(s) falhados no Sage", proposta em "Erro Sage" | 2 |
| "a Bridge do Sage não dá sinal", comandos sem resultado conhecido | 3 |
| "a caixa … não foi lida", envio de propostas falhado, credencial a expirar | 4 |
| Sugestões erradas, orçamento do LLM esgotado | 5 |
| Base perdida ou corrompida | [Backup e restauro](PE-212-backup-restauro.md) |
| Deploy que correu mal | 6 |

## 1. Worker parado

O worker lê o correio e entrega os avisos. Parado, não consegue avisar: só se vê na página Alertas e em `/metrics`.

1. `$C ps worker`. Se está a reiniciar sem parar, ver `$C logs --tail 50 worker`: "configuração inválida para produção" diz o que falta.
2. `$C up -d worker`.
3. **Passou quando** o alerta desaparece, depois de um ciclo completo (cerca de um minuto).

Não se perde nada: o correio continua no servidor e os avisos esperam na base.

## 2. Um artigo falhou no Sage

A proposta fica em "Erro Sage" e o comercial é avisado com a causa.

1. Abrir **Sage** no menu (administração). A tabela mostra o artigo, a causa e as propostas paradas.
2. Resolver a causa. As mais prováveis são uma coluna obrigatória em falta em `SAGE_ARTIGOS_COLUNAS`, na máquina do escritor, ou uma regra do próprio Sage.
3. Carregar em **Repetir**. É seguro: o escritor vê primeiro se o artigo já existe. Fica registado quem repetiu.
4. **Passou quando** o artigo sai da lista e a proposta volta a "Pronta a faturar".

Uma **encomenda** falhada não se repete: pode existir no Sage com outro total. Confere-se à mão. Se o artigo volta a falhar com a mesma causa, não insistir: criar o artigo à mão no Sage e repetir, que o escritor encontra-o e confirma-o.

## 3. Escritor do Sage parado ou sem resposta

1. Na máquina do escritor, ver se o programa corre (`python -m lacatoni_ops.sage --escrever`) e se o Sage está acessível.
2. Voltar a arrancá-lo. O que ficou a meio resolve-se sozinho: lê o Sage e só escreve o que falta.
3. Se escreve "heartbeat recusado (401)", o token expirou (dura 72 h; o programa renova-o todos os dias enquanto corre) ou foi revogado. Em **Sage**, carregar em Revogar e depois em Autorizar, guardar o token novo no ficheiro indicado em `SAGE_ESCRITOR_TOKEN_FILE` e reiniciar o programa.
4. **Passou quando** a página Sage mostra um sinal recente.

**Parar tudo o que escreve no Sage** (em caso de dúvida, primeiro isto):

```bash
$C run --rm app python -m lacatoni_ops.platform.flags --desligar sage.escrita --autor EMAIL
```

Um comando já a meio termina; não saem outros. Desligar pode qualquer administrador; voltar a ligar só pode o superadmin (`--ligar sage.escrita --autor EMAIL`), um papel ainda por criar. Até lá, depois de desligada, a escrita não se volta a ligar por este comando. Entretanto os artigos criam-se à mão no Sage e a faturação continua.

## 4. Correio: não lê, não envia ou a senha expirou

1. A mensagem do alerta diz qual é a caixa e o erro.
2. Senha mudada ou expirada: pedir uma nova a quem gere o email, gravá-la no ficheiro `email_senha` da pasta de segredos e correr `$C up -d --force-recreate app worker`. Nunca a enviar por email ou chat.
3. Atualizar a data em `LACATONI_CREDENCIAIS_EXPIRAM` (por exemplo `email=2027-06-30`): a app avisa 30 e 7 dias antes.
4. Servidor em baixo: esperar. A leitura recomeça onde ficou, sem perder nem repetir mensagens.
5. **Passou quando** o alerta desaparece e um envio de teste chega a uma caixa externa.

Se o envio de uma proposta falhou, a versão continua em rascunho: carrega-se outra vez em **Enviar ao cliente**. Se houver dúvida se o email chegou a sair, confirmar primeiro nos registos do servidor de email ou com o cliente, para não o mandar duas vezes.

## 5. LLM em baixo ou a sugerir mal

O LLM só sugere; nada depende dele. Sem ele, as respostas dos clientes registam-se à mão na proposta, como sempre.

1. Desligar as sugestões para todos, sem publicar código:
   ```bash
   $C run --rm app python -m lacatoni_ops.platform.flags --desligar llm.assistido --autor EMAIL
   ```
   Faz efeito logo; quem tem a página aberta deixa de a ver quando a recarregar.
2. Sugestão aplicada com um erro: corrigir a proposta e carregar em "erro detetado depois" na sugestão. Conta para o KI5.
3. Orçamento esgotado: as chamadas param sozinhas até ao dia seguinte. Não é preciso fazer nada.
4. Para voltar a ligar: `--ligar llm.assistido --autor EMAIL`, depois de perceber a causa.

Ainda não há fornecedor escolhido (Q13). Quando houver, acrescentar aqui a página de estado e o contacto dele.

## 6. Deploy que correu mal

O `deploy.sh` volta sozinho à imagem anterior se a nova não ficar saudável em dois minutos. Se o problema só se nota depois, correr o `deploy.sh` com a etiqueta anterior. As migrações só acrescentam, por isso a versão anterior trabalha com a base nova. Nunca desfazer uma migração à mão.

## Depois de cada incidente

Escrever quando começou, quando acabou, o que se viu, a causa e o que muda para não se repetir. Corrigir este runbook se algum passo falhou.

## Ensaios

Cada secção tem de ser executada por alguém que não a escreveu.

| Data | Secção | Quem | Resultado |
| :--- | :--- | :--- | :--- |
| | | | |
