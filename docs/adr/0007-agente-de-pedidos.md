# ADR-0007 · Agente de pedidos por email: o agente prepara, o comercial confirma

- **Estado:** Proposta · 2026-12-30 · Decisor: Diogo Amaral (por confirmar)
- **Relaciona-se com:** D21, ADR-0002 (SKU reutilizado), PE-301 a PE-315, PE-401 a PE-405.
- **Tickets:** PE-601 a PE-615 ([TICKETS.md](../TICKETS.md), secção 10).

## Contexto

O fluxo pedido pelo negócio:

1. Chega um email. O agente percebe se é um pedido de encomenda.
2. Se for, procura cada artigo no catálogo pelo SKU e decide se é novo.
3. Para cada artigo novo, pede a maquete à Design, com um briefing, e espera.
4. A Design carrega a maquete na app.
5. Com tudo pronto, a proposta comercial segue para o cliente.

O que já existe:
- ingestão IMAP, triagem, correlação com a proposta e autenticação do remetente (PE-301 a PE-315);
- interpretação pelo LLM, mas só de mensagens já ligadas a uma proposta;
- sugestões com revisão humana (PE-401 a PE-404);
- tarefas de Design e maquetes;
- o envio com pré-visualização e confirmação por uma pessoa.

O que falta:
- classificar as mensagens que não estão ligadas a nenhuma proposta;
- extrair um pedido novo (o contrato atual não tem molde, malha nem artigo);
- passar o texto do cliente para artigos e códigos;
- encontrar o cliente;
- um processo que faça os passos fora do pedido HTTP;
- o briefing para a Design (hoje a notificação diz só "Maquete pedida na proposta N.");
- o aviso "pronta a enviar" quando chega a última maquete.

Também há várias limitações:
- **D21:** o LLM nunca decide nem dispara nada.
- **O envio:** a resposta ao cliente é sempre enviada por uma pessoa.
- **O fornecedor:** o fornecedor atual é o Gemini no plano gratuito, e só pode receber emails inventados (Q13).
- **A fila (`job`):** não tem consumidor; `complete` e `fail` não verificam quem tem o job; um 429 gasta uma tentativa.
- **A quota do Gemini:** é contada por processo, num ficheiro.

## Decisão

1. **Módulo novo `agente`**, com o seu próprio processo (`python -m lacatoni_ops.agente`). Corre sobre a fila `job` (`FOR UPDATE SKIP LOCKED`) e sobre um consumidor genérico em `platform/consumidor.py`. O módulo não depende de `comunicacao`; o teste de arquitetura impede-o de enviar o que quer que seja.
2. **O LLM faz uma coisa só:** classificar e extrair, numa única chamada por email.
   - O contrato é fechado: não tem cliente, IDs, SKU, preço, estado, envio nem aprovação.
   - Os campos a mais são descartados e registados.
   - O texto é pseudonimizado antes de ser enviado.
3. **Tudo o resto é determinístico:**
   - o cliente, pelo contacto autenticado;
   - os nomes de molde, malha, cor e tamanho, só por igualdade exata depois de normalizados;
   - o SKU, por regex e validação de `catalogo/codigos.py`;
   - se o artigo é existente, novo ou por decidir, por `pesquisar_artigos`;
   - o preço, pela tabela;
   - o prazo, por um parser de datas.
   - Quando há ambiguidade, a linha fica `por_decidir`. O agente nunca adivinha.
4. **O agente prepara um rascunho e o comercial confirma.** A confirmação corre numa só transação e fica em nome do comercial. Cria:
   - a proposta e as linhas;
   - os pedidos de artigo;
   - as tarefas de Design, com briefing e prazo.
5. **Esperar pela maquete é um estado na base,** não um job a correr. A fase (`aguarda_maquete` → `pronta_a_enviar` → `enviada`) calcula-se a partir do que está na base. Quando chega a última maquete, o comercial recebe um aviso. O envio continua a ser pré-visualizar e confirmar, por uma pessoa.
6. **Não há ator de sistema.** O processo do agente só escreve nas suas tabelas e só lê o catálogo.
7. **Interruptores:**
   - tudo fica atrás da flag `agente.pedidos`, desligada;
   - com o plano gratuito, só entram caixas marcadas `sintetica`.
8. **A fila ganha dono e quota partilhada:**
   - `claim` devolve um `dono`; `complete`, `fail`, `renovar` e `adiar` exigem-no;
   - `adiar` não gasta tentativa;
   - o lease escolhe-se por fila;
   - a quota do LLM passa para o Postgres (`llm_quota`), com uma reserva atómica.
9. **Não há servidor MCP por agora.** As "ferramentas" do agente são funções internas e testadas. Só faz sentido um servidor MCP se houver um cliente que o use (ver as perguntas).

## Alternativas consideradas

- **Agente autónomo com tool-calling** (o LLM escolhe se pesquisa, cria ou envia): recusado. Viola a D21. A avaliação também não o sustenta: o modelo acertou a intenção em 19 de 24 emails inventados.
- **Criar as tarefas de Design sem o comercial confirmar:** adiado. Precisaria de um ator de sistema e poria o LLM a disparar trabalho. Volta a ser avaliado com dados de KI4 (PE-405).
- **Chamar o LLM dentro do pedido HTTP** (como em `web/experiencia.py`): recusado para produção. Prende um worker e não lida com 429. Fica só para desenvolvimento.
- **Duas chamadas (classificar e depois extrair):** recusado. Gastaria o dobro da quota diária de 500 pedidos.

## Consequências

**Positivas**
- O comercial recebe o pedido já desdobrado em linhas, com os artigos novos assinalados e o briefing escrito.
- A Design recebe o pedido com o artigo, o briefing e o prazo.
- A espera pela maquete e o "pronta a enviar" ficam visíveis na proposta.
- A fila e a quota ficam seguras com vários processos.

**Negativas**
- Há mais um processo em produção.
- Os rascunhos guardam texto do cliente. Têm de ser apagados com a retenção da mensagem.
- No plano gratuito, o limite é de 500 emails por dia. Quando acaba, os pedidos ficam `por_classificar` até ao dia seguinte.

## Respostas do dono (2026-12-30)

1. **Tarefas de Design:** para já, só depois de o comercial validar o rascunho. A criação automática volta a ser avaliada mais tarde.
2. **Distribuição:** um pedido que chega a uma caixa partilhada vai para o comercial com **menos trabalho pendente**. Um pedido que chega a uma caixa pessoal fica com o dono da caixa.
   - Como se conta o trabalho pendente (definição técnica, por confirmar): os pedidos do agente ainda por confirmar mais as propostas do comercial que ainda não foram enviadas ao cliente. Só contam os utilizadores ativos com o papel `comercial`. Em caso de empate, ganha quem recebeu um pedido há mais tempo.
   - A atribuição grava-se na tabela do próprio agente, `pedido_agente.comercial_id`. Não é preciso ator de sistema.
3. **Linha sem preço na tabela:** o comercial escreve o preço na confirmação.
   - Esse preço fica guardado numa base de **preços praticados**, com o artigo, o cliente, o preço, a pessoa e a data.
   - Da próxima vez que o mesmo artigo surgir sem preço na tabela, o rascunho sugere o último preço praticado: primeiro o desse cliente; se não houver, o mais recente de qualquer cliente. A sugestão aparece marcada como tal, e o comercial confirma-a ou muda-a.
   - A sugestão vem sempre da base de dados, nunca do LLM.
4. **Artigo existente:** quando o código bate certo, a linha vem marcada como "existente", e o comercial pode mudar.
5. **Identidade visual:** para a prova de conceito, usa-se o que está no site da marca (PE-613):
   - o logótipo (wordmark);
   - a tinta `#1f1d1e`, o fundo `#f5f4f0` (revisto em 2026-12-30: sempre tema claro, menu lateral escuro) e o verde-menta `#64deab`;
   - os tipos de letra Bebas Neue, Inter e DM Mono, servidos pela própria app.
   - Mais tarde, a Lacatoni troca-os pelos ficheiros oficiais.
6. **MCP:** não, por agora.
7. **`authserv_id`:** fica para a próxima semana. Até lá, o fluxo testa-se com **emails simulados**, numa caixa marcada `sintetica` (PE-615).

## Perguntas em aberto

1. Um email classificado como `incerto` é tratado como rascunho, com um aviso? Proposta: sim.
2. Fornecedor pago (Q13): até haver um, o agente só trata caixas sintéticas.
3. Confirmar a definição de "trabalho pendente" da resposta 2.
