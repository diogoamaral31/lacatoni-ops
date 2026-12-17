# Lacatoni — Pré-encomenda: digitalização do fluxo comercial → planeamento

> Versão 0.4 · 2026-12-09 · Owner: Diogo Amaral · Estado: **Proposta**
> Complementa `arquitetura-producao-lacatoni.md` (**não está neste repositório: ver Q12**): mesma app e mesma base de dados, com módulos novos.
> Fontes: esquema "Fluxo PRE-ENCOMENDA (p/ encomenda)" (25/11), BPMN `Lacatoni.svg` e respostas às questões abertas (25/11).
> Deriva de uma revisão de arquitetura, dados, segurança, LLM e planeamento (09/12). Os tickets estão em [TICKETS.md](TICKETS.md).

**Alterações da v0.3 para a v0.4**
- **Saga do Sage (4.3, C04, C12):** fencing token, estado `INCERTO`, escritor único e ordem "criar a nova, depois anular a antiga". A referência externa passa a ser proposta + versão (D19). Corrige as falhas de idempotência da v0.3.
- **Contrato e segurança da Bridge (4.4, 5.E):** contrato versionado fechado no fim da S1; comandos assinados, com allowlist e tetos na Bridge (D20).
- **Estados e dados (3.2 a 3.5):** `cancelada`, versão `substituída`, `tipo` derivado, tabelas `proposta_sage_doc`, `linha_sku`, `personalizacao`, `evento`, e constraints de unicidade. C01/C02 passam a ser implementáveis.
- **LLM (4.2, 5.F, C17, C18, D21):** lista fechada do que o LLM nunca faz; aprovação exige remetente autenticado; o gate de avaliação usa o limite inferior do intervalo de confiança.
- **Módulos e portas (4):** dependências acíclicas, eventos de domínio, duas portas de canal e semântica própria do `SageGateway`.
- **ADRs (7):** com estado; 8 ADRs novos. **Roadmap (8.2):** produção, operação e gates revistos. **Questões (9):** Q4 passa a bloqueante; Q12 a Q15 novas.

## Decisões

| # | Decisão |
| :--- | :--- |
| D6 | A encomenda provisória vive **na app, com versões**. Só a definitiva passa para o SAGE. |
| D7 | **A app escreve no SAGE** os artigos (SKU) novos e a encomenda definitiva. Substitui a D1 do documento de produção. |
| D8 | O email continua a ser o canal com o cliente. Um **LLM** interpreta as mensagens e propõe ações e respostas. |
| D9 | Entre equipas, o canal é **trocável**: hoje email, amanhã outro. |
| D10 | O SAGE é o **Sage 100c**. |
| D11 | `AA` = **ano civil da encomenda**, atribuído quando um SKU é **criado**. Um artigo repetido **reutiliza o SKU existente** e mantém o `AA` original (ADR-0002, Q4). |
| D12 | A hierarquia de códigos repete-se em cada segmento: pai → malha → cor → tamanho. |
| D13 | **Não há aprovação parcial.** Cada versão enviada fica `pendente`, `aprovada` ou `não aprovada` (quando o cliente pede alterações). |
| D14 | Existe uma **tabela de preços**, a carregar na app. |
| D15 | Os pedidos chegam em **PDF, CSV ou no corpo do email**. |
| D16 | O RGPD não condiciona a escolha do LLM **nesta fase**. Risco aceite **pelo responsável pelo tratamento da Lacatoni** (Q13), com condições mínimas em 5.D, e a rever **antes do shadow** (F3). |
| D17 | O gerador de SKU é suficiente. Na fase inicial, os SKUs novos passam por uma **guardrail de aprovação humana**. |
| D18 | O Sage 100c **não deixa alterar uma encomenda**. A app guarda e gera todas as versões enviadas ao cliente para aprovação; **só a versão aprovada (final) é escrita no Sage**. O orçamento e as versões intermédias nunca chegam ao Sage. |
| D19 | A **referência externa** de cada documento no Sage é `proposta + versão` (`LAC-P-2026-0123/4`). No C04 **cria-se primeiro o documento novo e só depois se anula o antigo**; a anulação é idempotente e aponta para um `ref_sage` explícito. |
| D20 | **A Bridge não confia cegamente na app.** Só executa comandos assinados com uma chave que a app não guarda, que passem a allowlist e o schema, e dentro de tetos por hora. |
| D21 | **O LLM nunca decide nem dispara nada.** Há uma lista fechada do que ele pode devolver (5.F). Uma sugestão de aprovação exige remetente autenticado (SPF/DKIM/DMARC) e contacto com "pode aprovar". |
| D22 | **Um só escritor para o Sage** (uma Bridge ativa, comandos por ordem global de dependências). O débito do Sage é o limite, por isso paralelismo não ganha nada. |

**Assunção (sem resposta):** o orçamento é a **versão 1** da proposta, com preços da tabela (D14).

---

## 1. Contexto, premissas e visão geral

### 1.1 Fluxo atual e pain points
O Cliente e o Comercial falam por email. Se o artigo é novo, o Comercial pede ao Design uma maquete; o Design trabalha com o número da encomenda e não fala com o cliente. Com a aprovação do cliente, cria-se o código dos artigos novos, gera-se a encomenda definitiva e esta segue para o Planeamento.

| # | Pain point | Causa |
| :--- | :--- | :--- |
| PP1 | Cada ajuste do cliente obriga a anular a encomenda provisória no SAGE e criar outra | O SAGE não edita nem versiona documentos neste estado |
| PP2 | **A criação de códigos é o maior pain point** | É manual, o formato é rígido e há risco de erro e de colisões |
| PP3 | Ao converter orçamento em encomenda ficam artigos pendentes | A conversão no SAGE não reconcilia alterações de tamanhos |
| PP4 | O estado da pré-encomenda está espalhado por emails | Não há visão do pipeline nem de quem está à espera de quê |

### 1.2 Objetivo
1. Cada pré-encomenda tem um registo único, com versões imutáveis e diff entre elas.
2. Os SKUs são gerados por regra e validados.
3. Um LLM lê as mensagens dos clientes e propõe alterações; um humano confirma.
4. A encomenda definitiva chega ao SAGE automaticamente e de forma idempotente, e daí ao Planeamento.

### 1.3 Premissas

| # | Premissa | Impacto se falhar |
| :--- | :--- | :--- |
| P8 | Email em Microsoft 365 (**falso**, confirmado a 2026-12-17: é um servidor IMAP próprio; onde se lê Graph, o adaptador passa a IMAP e SMTP). **O número e o tipo de caixas é desconhecido**, por isso a arquitetura suporta N caixas (partilhada e/ou por comercial) | Gmail ou IMAP: muda só o adaptador |
| P9 | Até 200 emails comerciais por dia em pico (dez–jan), com a arquitetura preparada para 10× | Mesmo a 10× o custo do LLM e a carga continuam residuais |
| P10 | O Sage 100c corre on-prem, em Windows/SQL Server, e a **API é local** (componentes COM/.NET, documentação na pasta `ApiGestao` da instalação). Não há Web API oficial | Obriga a ter um agente on-prem (secção 4.4) |
| P11 | O Sage 100c importa documentos a partir de Excel | É o fallback se a API não servir |
| P12 | O Sage 100c tem **um campo pesquisável** onde guardar a referência externa (D19) e a API deixa **anular** uma encomenda. **Por confirmar na PE-004** | Sem isto a idempotência não se garante: no-go da escrita por API e fallback Excel (F2') |
| P13 | Há uma **empresa de testes** do Sage 100c, em máquina separada da de produção (Q1) | Sem ela, nada de escrita COM; a S1 fica limitada a leitura e Graph |

Fontes sobre o Sage 100c: [Community Hub — "api 100c"](https://communityhub.sage.com/pt/sage-100cloud-portugal/f/forum-geral/235648/api-100c), com os exemplos e o manual da API na pasta `ApiGestao` da instalação e relatos de erros de registo COM; e a [página do Sage 100](https://www.sage.com/pt-pt/produtos/sage-100cloud/), que lista a importação de documentos a partir de Excel.

---

## 2. Fluxo to-be

### 2.1 Processo

```mermaid
flowchart TD
  CL["Cliente (email: corpo, PDF ou CSV)"] --> IN["Ingestão (N caixas M365)"]
  IN --> EXT["Extração: CSV determinístico · PDF/corpo via LLM"]
  EXT --> TRI{"Associado a uma proposta?"}
  TRI -- não --> NOVA["Triagem: criar proposta ou associar"]
  TRI -- sim --> REV["Comercial revê a sugestão"]
  NOVA --> V1["Versão 1 (orçamento, preços da tabela)"]
  REV -- "pedido de alteração" --> NAP["Versão N → não aprovada"]
  NAP --> VN["Versão N+1 (diff vs. N)"]
  REV -- "aprovação da versão N" --> APR["Versão N → aprovada"]
  REV -- "dúvida / outro" --> RESP["Resposta sugerida → comercial envia"]
  V1 --> NOVO{"Linha com artigo novo?"}
  VN --> NOVO
  NOVO -- sim --> DT["Tarefa Design: maquete"]
  DT --> ENV["Enviar versão ao cliente → pendente"]
  NOVO -- não --> ENV
  ENV --> CL
  APR --> COD{"Há artigos novos?"}
  COD -- sim --> SKU["Gerar SKUs por regra"]
  SKU --> GR{"Guardrail ativa?"}
  GR -- sim --> HUM["Aprovação humana dos SKUs"] --> SG
  GR -- não --> SG
  COD -- não --> SG["Escrever no Sage 100c via Sage Bridge"]
  SG --> CF["Sync confirma (leitura)"]
  CF --> PLAN["Planeamento: encomenda importada"]
```

### 2.2 Quem faz o quê

| Passo | Hoje | Na app |
| :--- | :--- | :--- |
| Receber o pedido | Email | Ingestão automática; extração de linhas do corpo, PDF ou CSV |
| Ajuste do cliente | Anular e refazer no SAGE | Versão N passa a `não aprovada`; o LLM propõe a N+1 com diff; o comercial confirma |
| Pedir e entregar a maquete | Email entre Comercial e Design | Tarefa na app com briefing, anexos e prazo; notificação pelo canal configurado |
| Enviar a proposta | Email manual | Email gerado (PDF da versão + maquetes) com o token no assunto; a versão fica `pendente` |
| Criar o código | Pedido à Carina | Gerador; aprovação humana enquanto a guardrail estiver ativa |
| Encomenda definitiva | Converter orçamento no SAGE | Gerada a partir da versão aprovada e escrita no Sage 100c pela app |
| Passar ao Planeamento | Nota em papel | Entra na app de produção como `importada` |

### 2.3 Edge cases

| ID | Caso | Comportamento |
| :--- | :--- | :--- |
| C01 | O cliente aprova uma versão já substituída (responde a um email antigo) | A aprovação liga-se sempre a uma versão. A **versão-alvo** resolve-se por `In-Reply-To`/`References` contra o email que enviou cada versão (guardado em `proposta_versao.email_envio_id`); o token no assunto só identifica a proposta. Se não for a última `pendente`, ou se a versão-alvo não se resolver, abre-se uma exceção para o comercial decidir |
| C02 | "Ok, avancem, mas mudem o 10 para 12" | É um **pedido de alteração**: N fica `não aprovada` e cria-se N+1, que precisa de aprovação explícita |
| C03 | "Avancem só com as camisolas" | Não há aprovação parcial (D13): é uma alteração (N+1 só com as camisolas, ou outra proposta para o resto, à escolha do comercial) |
| C04 | Alteração depois de a definitiva estar no SAGE ou em produção (exceção, não o caminho normal) | Nova versão sobre a aprovada; **a versão aprovada só é substituída quando a N+1 for aprovada** (o cliente pode desistir da alteração). Como o Sage 100c não edita encomendas (D18), a Bridge **cria a encomenda da nova versão final e só depois anula a antiga** (`CRIAR_ENCOMENDA` e depois `ANULAR_ENCOMENDA`, com dependência explícita e `ref_sage` do alvo no payload, D19). Se o `CRIAR` falhar de forma definitiva, a antiga **não é anulada** e abre-se uma exceção. Se a encomenda já estiver parcialmente expedida ou faturada, não se anula: exceção manual. Comandos ainda por executar para a versão anterior são cancelados; os que estão em voo esperam pelo resultado (ver 3.2). **A identidade da encomenda na produção é a proposta, não o número SAGE**: a recriação não gera uma encomenda nova na produção, gera um delta (E14: OP complementar ou cancelamento) |
| C05 | Email sem proposta associada ou de remetente desconhecido | Triagem; o LLM sugere o cliente pelo domínio e pelo histórico **desse cliente** (nunca de outros). O remetente só **sugere**, nunca associa sozinho |
| C06 | Pedido em CSV | Parse determinístico com mapeamento de colunas; o LLM só entra se o cabeçalho não for reconhecido |
| C07 | Pedido em PDF | Extração de texto (pdfplumber) → LLM estrutura as linhas; PDFs digitalizados vão para revisão manual |
| C08 | Pedido solto no corpo ("15 camisolas M, 10 L, nomes em baixo") | O LLM extrai linhas e personalizações, que são validadas contra os catálogos e as quantidades por tamanho |
| C09 | Lista de nomes e números incoerente com as quantidades | Divergência mostrada linha a linha; não bloqueia a versão, mas bloqueia o envio ao cliente |
| C10 | Pedido de alteração à maquete | Nova versão da tarefa de Design; a versão da proposta aponta para uma **maquete concreta** (versão fixa), que não muda depois do envio |
| C11 | Colisão de SKU: o código já existe no SAGE **com atributos diferentes** | Unicidade na app e verificação prévia via Bridge; colisão → exceção, nunca sobrescrever. **Mesmos componentes = reutilização**, não colisão (C13) |
| C12 | O SAGE falha a meio (artigos criados, encomenda não; ou resultado desconhecido) | Saga com fencing e estado `INCERTO` (4.3): nunca se repete uma escrita sem antes ler pela referência |
| C13 | Artigo repetido de uma época anterior | Pesquisa obrigatória no catálogo antes de pedir maquete. **Reutiliza-se o SKU existente** (decidido, Q4/ADR-0002); o `AA` do SKU reutilizado é o do ano em que foi criado |
| C14 | Proposta iniciada em dezembro, aprovada em janeiro | O `AA` é o ano civil da **encomenda definitiva** (data de aprovação), por isso os SKUs só são gerados na aprovação |
| C15 | O mesmo email chega a várias caixas (CC a dois comerciais) | Deduplicação pelo `internetMessageId`: uma única mensagem, ligada às caixas onde apareceu |
| C16 | Mensagens do cliente fora de ordem | A interpretação guarda a `versao_base_id` em que foi feita; **à aceitação** verifica-se se ainda é a vigente (senão fica obsoleta e é recalculada). A decisão corre com lock por proposta |
| C17 | Email com instruções maliciosas | O LLM não tem ferramentas nem autoridade; só devolve os campos da lista fechada de 5.F, em JSON validado, e um humano confirma. Preços vêm sempre da tabela |
| C18 | Cliente com vários contactos | `contacto_cliente` com papel; só os marcados com "pode aprovar" **e com remetente autenticado** geram sugestões de aprovação (C20) |
| C19 | Pagamento antes da produção | Depois do registo no SAGE, a encomenda entra no Planeamento como `em_espera` (E17) |
| C20 | Aprovação por email de remetente falsificado ou não autenticado (SPF/DKIM/DMARC não alinhados) | Não gera sugestão de aprovação; vai para triagem com o aviso. Para anular uma encomenda já no Sage (C04), a decisão exige **dupla confirmação** de duas pessoas |
| C21 | Anexo malicioso ou desproporcionado (vírus, zip bomb, PDF corrompido, CSV com fórmulas) | Análise antes de abrir, parsing num processo isolado e sem credenciais, limites de tamanho, páginas e tempo; descarregar sempre como `attachment`; células que começam por `=`, `+`, `-` ou `@` neutralizadas nos ficheiros gerados |
| C22 | Cliente sem código no Sage | A proposta existe, mas não avança para `a_registar_sage` até haver código Sage do cliente (criação manual no Sage) |
| C23 | Proposta perdida ou desistida | Estado `cancelada`, com motivo obrigatório; comandos por executar são cancelados |

---

## 3. Modelo de domínio e de dados

### 3.1 Conceitos
- **Proposta:** a pré-encomenda (`LAC-P-2026-0123`). É a **identidade estável** da encomenda até ao fim da produção (C04).
- **Versão:** imutável a partir do envio. Estados: `rascunho` (só interno) → `pendente` → `aprovada` | `nao_aprovada`; uma `aprovada` passa a `substituida` quando a N+1 (C04) for aprovada. O `tipo` (orçamento, provisória, definitiva) **é derivado**: `n = 1` é orçamento e `aprovada` é definitiva. Cada decisão guarda quem decidiu e a evidência (email ou nota).
- **Maquete:** versionada; a versão da proposta aponta para uma versão concreta (C10).
- **Linha da proposta:** um SKU existente **ou** um pedido de artigo novo, com cor, tamanho, quantidade, preço (da tabela, editável) e personalizações. A `linha_key` é estável entre versões e permite o diff.
- **Pedido de artigo novo:** rascunho com molde, malha, cores e maquete; ganha SKU na aprovação.
- **Mensagem / Interpretação:** o que chegou, o que o LLM propôs e o que o humano fez com isso. As decisões humanas servem de dataset de avaliação contínuo.
- **Comando SAGE:** um pedido de escrita no Sage 100c (outbox), executado pela Bridge.
- **Evento:** facto imutável (quem, quando, o quê, proposta, versão, comando). É a única fonte dos KPIs.

### 3.2 Estados

**Versão** (D13):

```mermaid
stateDiagram-v2
  [*] --> rascunho
  rascunho --> pendente: enviada ao cliente
  pendente --> aprovada: aprovação confirmada
  pendente --> nao_aprovada: cliente pede alterações (cria N+1)
  aprovada --> substituida: N+1 aprovada (C04)
```

**Proposta** (derivada das versões e da integração; calculada **num só sítio**, sem coluna própria de estado, ou com uma coluna só de cache reconstruível):

```mermaid
stateDiagram-v2
  [*] --> em_preparacao
  em_preparacao --> cancelada: desistência (motivo)
  em_preparacao --> aguarda_design: artigos novos sem maquete
  aguarda_design --> em_preparacao: maquete entregue
  em_preparacao --> aguarda_cliente: versão pendente
  aguarda_cliente --> em_preparacao: versão não aprovada
  aguarda_cliente --> a_codificar: versão aprovada com artigos novos
  aguarda_cliente --> a_registar_sage: versão aprovada sem artigos novos
  a_codificar --> aguarda_validacao_sku: guardrail ativa
  aguarda_validacao_sku --> a_codificar: SKUs corrigidos ou rejeitados
  aguarda_validacao_sku --> a_registar_sage: SKUs aprovados
  a_codificar --> a_registar_sage: guardrail inativa
  a_registar_sage --> registada: sync confirma
  a_registar_sage --> erro_sage: falha após retries
  erro_sage --> a_registar_sage: reprocessar
  registada --> em_producao: entra no Planeamento
  registada --> em_preparacao: alteração pós-aprovação (C04)
  em_producao --> em_preparacao: alteração pós-aprovação (C04)
  a_registar_sage --> em_preparacao: alteração pós-aprovação (C04)
  erro_sage --> em_preparacao: alteração pós-aprovação (C04)
  a_codificar --> em_preparacao: alteração pós-aprovação (C04)
  aguarda_validacao_sku --> em_preparacao: alteração pós-aprovação (C04)
```

**Regras:**
- Há **uma única tabela de transições**, testada de forma exaustiva: qualquer combinação não prevista é recusada. A `cancelada` pode vir de qualquer estado anterior a `em_producao`; depois, é uma decisão da produção.
- Numa alteração pós-aprovação (C04), a versão aprovada continua a ser a vigente no Sage **até a N+1 ser aprovada**. Os comandos da versão anterior ainda `PENDENTE` são cancelados; os `EXECUTANDO` ou `INCERTO` esperam pelo resultado antes de qualquer novo comando.
- Se o cliente **abandona** uma alteração pós-aprovação, as versões dela ficam `desistida` (as recusadas só marcadas) e a proposta volta ao estado da versão aprovada. É a única operação que sai de uma versão em preparação para esse estado.
- Um SKU **rejeitado** fica anulado: o registo mantém-se e o código não volta a ser usado. O comercial corrige o pedido de artigo (prefixo, molde ou malha), os SKUs desse artigo saem das linhas da versão e geram-se outros. Se o erro é na cor ou no tamanho, faz-se uma nova versão.
- Só as transições de decisão (aprovar, rejeitar, cancelar, validar SKU) exigem um humano. `registada`, `erro_sage` e `em_producao` resultam de eventos do sistema; cada uma deixa um evento, sem autor humano.

### 3.3 Regra de codificação (SKU)

`AA XX 012 MM CCCC TT`, com 15 caracteres:

| Segmento | Pos. | Significado | Fonte |
| :--- | :--- | :--- | :--- |
| AA | 1–2 | **Ano civil da encomenda** (D11) | Data de aprovação da versão, **gravada na aprovação** e nunca recalculada |
| XX | 3–4 | Cliente (ex.: LC) **ou prefixo de catálogo** | Catálogo próprio de prefixos. A regra "XX = cliente" **não bate** com os dados reais (uma encomenda de um só clube tem SKUs `MT` e `LC`): fica por confirmar na PE-006 |
| 012 | 5–7 | Molde (design) | Catálogo `molde`; o número atribui-se de forma única (sequência no catálogo) |
| MM | 8–9 | Tipo de malha (nem sempre: `EO` num emblema) | Catálogo `malha` |
| CCCC | 10–13 | Cor CC + cor CC | Catálogo `cor` |
| TT | 14–15 | Tamanho (`04` … `XL`; existem também `MM`, `LL`, `2X`, `00`) | Catálogo `tamanho` (com a ordem) |

Os catálogos carregam-se **a partir dos artigos existentes no Sage** (PE-006), não desta tabela.

**Hierarquia (D12):**

| Nível | Código | Exemplo |
| :--- | :--- | :--- |
| Pai (modelo) | `AAXX012` | `26LC012` |
| Filho (malha) | `AAXX012MM` | `26LC012CO` |
| Cor | `AAXX012MMCCCC` | `26LC012COAZBR` |
| SKU (tamanho) | `AAXX012MMCCCCTT` | `26LC012COAZBRXL` |

- O gerador é uma **função pura e testada**. Valida o comprimento e os segmentos nos catálogos, verifica a unicidade (na app e no SAGE) e cria cada nível em falta, de cima para baixo, gerando **apenas** as combinações cor × tamanho da versão aprovada.
- **Unicidade garantida na base de dados:** `UNIQUE(codigo)` em cada nível, `UNIQUE(artigo_pai_id, malha_id)`, `UNIQUE(artigo_cor_id, tamanho_id)` e `CHECK(length(codigo) = 15)` no SKU. Os níveis em falta criam-se com `INSERT … ON CONFLICT (codigo) DO NOTHING`, para que duas propostas que partilhem o pai ou a malha não colidam entre si.
- **Reutilização não é colisão:** se o código já existe **com os mesmos componentes**, reutiliza-se o SKU. Só é exceção se o código existe com atributos diferentes (C11).
- A verificação prévia no Sage é assíncrona (via Bridge). Com a Bridge offline, a proposta fica em `a_codificar` com o aviso "verificação pendente"; nada se envia ao Sage sem ela.
- **Guardrail (D17):** a feature flag `sku.aprovacao_humana` está ativa no arranque. Proposta de critério para a desligar: 4 semanas **e** 200 SKUs sem nenhuma correção humana (contados por proposta ou nó de catálogo, porque os SKUs de uma proposta partilham pai, malha e cor). Desligar exige duas pessoas (5.E).
- **Consequência para a produção:** as posições 8–9 são a malha. A regra antiga "`CO` = corte" passa a ser `malha.processo_padrao` no catálogo.

### 3.4 Diagrama entidade-relação

```mermaid
erDiagram
  CLIENTE ||--o{ CONTACTO_CLIENTE : tem
  CLIENTE ||--o{ PROPOSTA : pede
  PROPOSTA ||--o{ PROPOSTA_VERSAO : versiona
  PROPOSTA_VERSAO ||--o{ PROPOSTA_LINHA : contem
  PROPOSTA_LINHA ||--o{ PERSONALIZACAO : leva
  PROPOSTA_LINHA }o--o| SKU : referencia
  PROPOSTA_LINHA }o--o| PEDIDO_ARTIGO : propoe
  PROPOSTA_LINHA ||--o| LINHA_SKU : "ganha na aprovação"
  LINHA_SKU }o--|| SKU : liga
  PEDIDO_ARTIGO }o--o{ SKU : origina
  PROPOSTA ||--o{ PROPOSTA_SAGE_DOC : "documentos no Sage"
  PROPOSTA ||--o{ EVENTO : regista_se
  CLIENTE ||--o{ ARTIGO_PAI : "prefixo XX (a confirmar)"
  TABELA_PRECO ||--o{ PRECO : lista
  PRECO }o--o| PROPOSTA_LINHA : sugere
  PEDIDO_ARTIGO ||--o{ TAREFA_DESIGN : requer
  TAREFA_DESIGN ||--o{ MAQUETE : produz
  MOLDE ||--o{ ARTIGO_PAI : define
  ARTIGO_PAI ||--o{ ARTIGO_MALHA : varia
  MALHA ||--o{ ARTIGO_MALHA : usa
  ARTIGO_MALHA ||--o{ ARTIGO_COR : colore
  ARTIGO_COR ||--o{ SKU : dimensiona
  CAIXA_EMAIL ||--o{ MENSAGEM_CAIXA : recebe
  MENSAGEM ||--o{ MENSAGEM_CAIXA : aparece
  PROPOSTA ||--o{ MENSAGEM : conversa
  MENSAGEM ||--o{ ANEXO : traz
  MENSAGEM ||--o{ INTERPRETACAO : "interpreta (por modelo e prompt)"
  INTERPRETACAO |o--o| PROPOSTA_VERSAO : origina
  PROPOSTA ||--o{ SAGE_COMANDO : regista
  PROPOSTA ||--o| ENCOMENDA : torna_se
```

`ENCOMENDA` é a tabela do módulo de produção; a ligação é `proposta → encomenda` (C04).

### 3.5 Tabelas-chave

| Tabela | Colunas-chave | Notas |
| :--- | :--- | :--- |
| `proposta` | `numero`, `cliente_id`, `comercial_id`, `versao_vigente_id`, `versao_aprovada_id`, `cancelada_em`, `motivo_cancelamento` | Estado derivado (3.2). `versao_*_id` com FK `DEFERRABLE INITIALLY DEFERRED` (apontadores circulares) |
| `proposta_versao` | `proposta_id`, `n`, `estado` (enum), `origem` (MANUAL, LLM), `interpretacao_id`, `email_envio_id`, `enviada_por`, `enviada_em`, `decidida_por`, `decidida_em`, `evidencia` | `UNIQUE(proposta_id, n)`; no máximo uma `pendente` e uma `aprovada` por proposta (índices parciais); `CHECK ((estado IN ('aprovada','nao_aprovada','substituida')) = (decidida_por IS NOT NULL))`. Imutável depois de `pendente` (trigger que cobre também as linhas filhas, `INSERT`/`DELETE` e `TRUNCATE`). `tipo` é derivado (A8) |
| `proposta_linha` | `linha_key`, `sku_id` ou `pedido_artigo_id`, `cor`, `tamanho`, `qtd`, `preco_unit` (`numeric`), `preco_tabela_id` | Diff por `linha_key`. O SKU de um pedido novo liga-se por `linha_sku` (escrita única, fora do trigger) |
| `linha_sku` | `linha_id` (PK), `sku_id`, `criada_em` | Liga a linha ao SKU gerado na aprovação, sem tocar na versão imutável |
| `personalizacao` | `linha_id`, `ordem`, `codigo` (`NOME`, `NUMC`, `PUBC`…), `valor` | A Bridge preserva a ordem e escreve-as a seguir às peças a que se aplicam |
| `proposta_sage_doc` | `proposta_id`, `versao_id`, `ref_externa`, `ref_sage`, `estado` (ATIVO, ANULADO), `motivo` | Histórico de todos os documentos no Sage (ADR-21); substitui o `sage_doc_atual` |
| `tabela_preco`, `preco` | `vigencia`, `artigo_pai` ou `familia`, `escalao_qtd`, `valor` | Carga inicial da tabela existente (D14) |
| `artigo_pai`, `artigo_malha`, `artigo_cor`, `sku` | `codigo` único por nível, `estado_sync` | `sku.validado_por` enquanto a guardrail estiver ativa. Constraints em 3.3. O `estado` Sage vive só em `sage_comando` |
| `caixa_email`, `caixa_pasta` | `endereco`, `tipo` (PARTILHADA, PESSOAL), `ativa`; por pasta: `delta_cursor` | A delta query é **por pasta** (P8). Um só job ativo por caixa (`UNIQUE(caixa_id) WHERE estado IN ('pendente','a_correr')`); o cursor só avança depois do commit |
| `mensagem` | `internet_message_id` único (normalizado), `in_reply_to`, `references`, `thread_ref`, `direcao` (ENTRADA, SAÍDA), `versao_alvo_id`, `proposta_id`, `associacao_origem` (AUTO, HUMANA), `contacto_id`, `raw_uri` | Deduplicação entre caixas (C15). A associação automática só escreve se `proposta_id IS NULL`. O `conversationId` pode diferir entre caixas: usar `References` |
| `mensagem_caixa` | `mensagem_id`, `caixa_id`, `pasta_id` | Liga a mensagem às caixas onde apareceu (C15) |
| `interpretacao` | `mensagem_id`, `modelo`, `prompt_versao`, `versao_base_id`, `intent`, `confianca`, `extracao_json`, `estado`, `diff_humano` | `UNIQUE(mensagem_id, modelo, prompt_versao)`: permite o shadow por versão. Dataset de avaliação. Decisão sobre uma versão que já não é a vigente é recusada |
| `sage_comando` | `tipo` (CRIAR_ARTIGO, CRIAR_ENCOMENDA, ANULAR_ENCOMENDA), `proposta_id`, `versao_id`, `seq`, `depende_de`, `payload`, `payload_hash`, `assinatura`, `idempotency_key`, `estado` (PENDENTE, LEASED, EXECUTANDO, INCERTO, CONFIRMADO, FALHADO, CANCELADO), `lease_token`, `lease_ate`, `tentativas`, `ref_externa`, `ref_sage`, `erro` | Outbox consumido pela Bridge (4.3). `lease_token` cresce a cada lease. Índice parcial `(seq) WHERE estado IN ('PENDENTE','LEASED')`. Para `CRIAR_ARTIGO`, `UNIQUE(codigo)` parcial |
| `evento` | `tipo`, `chave` (idempotência), `proposta_id`, `versao_id`, `comando_id`, `de`, `para`, `autor`, `ocorrido_em`, `registado_em`, `dados` | Imutável: `REVOKE UPDATE, DELETE`, e a app não é dona da tabela. Gravado na mesma transação do facto. `UNIQUE(tipo, chave)`. Alimenta todos os KPIs |

Tipos: valores monetários em `numeric`, instantes em `timestamptz`; estados em enum ou com `CHECK` (grafia única: `nao_aprovada`). Há índices em todas as FK. A fila de jobs (ingestão, LLM) vive em tabela própria; as transações são curtas e nunca ficam abertas durante chamadas ao Graph ou ao LLM.

---

## 4. Estilo arquitetural e topologia

Módulos novos no monólito modular: `comercial`, `catalogo`, `design`, `comunicacao` e `sage`. Há **quatro portas**, cada uma com adaptadores trocáveis:
- `CanalCliente`: ingestão e envio de email ao cliente (Graph hoje, D8). Os detalhes do Graph (`delta_cursor`, `internetMessageId`, tokens) ficam **só no adaptador**. O worker de ingestão fala com a porta e nunca diretamente com o Graph.
- `CanalInterno`: notificações entre equipas, trocável (D9): email hoje, canal in-app amanhã.
- `InterpretadorMensagens`: LLM por API ou local (D8).
- `SageGateway`: operações `verificar`, `criar_artigo`, `criar_encomenda`, `anular_encomenda` e `ler`, **todas assíncronas** (o resultado chega por `sage_comando`). Só o adaptador **Bridge** implementa a porta completa. A importação Excel (P11) é um **caminho manual fora da porta**: não confirma, não anula e não é idempotente.

**Regras de dependência:** o grafo entre módulos é declarado e **acíclico** (`catalogo` ← `comercial` ← `sage`; `design` e `comunicacao` dependem de `comercial`, nunca ao contrário). Um módulo não escreve em tabelas de outro. A comunicação faz-se por **eventos de domínio** (`VersaoAprovada`, `AlteracaoPosAprovacao`, `SkusValidados`, `EncomendaRegistada`), consumidos por `sage` e `catalogo`. O `em_producao` é projetado pelo módulo de produção. Um teste de arquitetura falha com ciclos e com FK entre módulos que não esteja declarada (PE-007).

**Porque um agente on-prem (Sage Bridge):** a API do Sage 100c é local (COM/.NET), por isso não é possível chamá-la a partir da cloud. A alternativa seria abrir uma porta da rede da Lacatoni para a internet. A Bridge é um serviço Windows pequeno, no servidor do Sage, que **só faz ligações de saída**: vai buscar os comandos à app, executa-os e devolve o resultado. Não exige VPN nem portas abertas, e passa também a fazer a **leitura** (encomendas novas e faturadas), o que substitui o export Excel/SharePoint.

### 4.1 Componentes

```mermaid
graph TD
  subgraph OnPrem["Lacatoni (on-prem)"]
    SAGE[("Sage 100c (SQL Server)")]
    BR["Sage Bridge (.NET, serviço Windows)"]
    BR -->|API COM| SAGE
    BR -->|leitura SQL só de leitura| SAGE
  end
  subgraph Cloud["Cloud (UE)"]
    subgraph App["Monólito modular"]
      UI["Web: pipeline comercial, revisão, Design, validação de SKU"]
      API["API (inclui endpoint da Bridge)"]
      COM["comercial"]
      CAT["catalogo + gerador SKU"]
      DES["design"]
      CMN["comunicacao"]
      SGA["sage (outbox + sync)"]
      PRD["produção"]
      WRK["Workers: ingestão por caixa, LLM, notificações"]
    end
    PG[("Postgres")]
    OBJ[("Object storage")]
  end
  MBX["M365: N caixas"]
  LLMP["LLM (API)"]

  UI --> API
  API --> COM & CAT & DES & CMN & SGA
  BR -->|HTTPS de saída: buscar comandos / enviar resultados e leituras| API
  WRK -->|"CanalCliente (Graph delta por pasta)"| MBX
  WRK -->|"JSON schema, dados minimizados"| LLMP
  COM & CAT & DES & CMN & SGA & PRD --> PG
  CMN & DES --> OBJ
```

### 4.2 Mensagem do cliente → versão nova

```mermaid
sequenceDiagram
  autonumber
  participant MB as Caixa M365
  participant W as Worker (por caixa)
  participant X as Extratores
  participant L as LLM
  participant DB as Postgres
  actor C as Comercial

  W->>MB: delta query (cursor da caixa)
  MB-->>W: email novo + anexos
  W->>DB: upsert mensagem por internetMessageId (dedupe C15)
  W->>DB: correlacionar: In-Reply-To/References → token → thread; remetente só sugere
  W->>W: verificar SPF/DKIM/DMARC (Authentication-Results) e anexos (antivírus, limites)
  alt anexo CSV
    W->>X: parse determinístico (processo isolado)
  else anexo PDF
    W->>X: texto e tabelas (pdfplumber, processo isolado, só texto visível)
    X->>L: mapear colunas / estruturar (os números vêm do extrator)
  end
  W->>L: corpo (instrução separada dos dados) + linhas extraídas + versão vigente (linha_key) + JSON schema; dados pessoais pseudonimizados
  L-->>W: campos da lista fechada (5.F): {intent, confiança, operações[], personalizações[], rascunho_resposta}
  W->>W: validação determinística (catálogos, qtd, tamanhos, linha_key, soma vs total, números ancorados no texto)
  W->>DB: interpretação PENDENTE (versao_base_id)
  C->>DB: aceita / edita / rejeita o diff (com lock por proposta; recusa se a versão-base já não é a vigente)
  alt pedido de alteração
    DB->>DB: versão N → não aprovada; cria N+1 (origem LLM)
  else aprovação (ação própria do comercial, com o excerto que a justifica)
    DB->>DB: versão N → aprovada
  end
  C->>MB: envia a resposta (rascunho editável)
```

### 4.3 Escrita no Sage 100c (saga idempotente via Bridge)

```mermaid
sequenceDiagram
  autonumber
  participant APP as comercial
  participant OUT as sage_comando (outbox)
  participant BR as Sage Bridge (on-prem)
  participant S as Sage 100c

  APP->>OUT: na transição para a_registar_sage (A1): CRIAR_ARTIGO (pai→malha→cor→SKU), CRIAR_ENCOMENDA, com seq, depende_de e assinatura
  loop polling a cada 15–30 s (HTTPS de saída)
    BR->>OUT: lease do próximo comando elegível: devolve lease_token (cresce a cada lease)
    BR->>BR: validar assinatura, allowlist, schema e tetos (D20)
    BR->>OUT: EXECUTANDO (lease_token) antes de qualquer chamada COM
    BR->>S: existe? (código / referência externa = proposta + versão)
    alt já existe e igual
      BR->>OUT: CONFIRMADO (lease_token)
    else já existe e diferente
      BR->>OUT: FALHADO → exceção, sem escrever
    else não existe
      BR->>S: criar via API COM (timeout menor que o TTL do lease; o lease renova-se durante a chamada)
      S-->>BR: ref_sage
      BR->>OUT: CONFIRMADO + ref_sage (lease_token)
    else erro definitivo / colisão
      BR->>OUT: FALHADO → dead-letter → exceção
    end
  end
  BR->>APP: leitura periódica: encomenda visível → proposta registada
```

**Garantias** (a v0.3 assumia que "verificar e criar" era atómico, o que o Sage não garante):
- **Fencing:** todos os resultados são `UPDATE … WHERE id = $1 AND lease_token = $2`. Um `CONFIRMADO` tardio com a referência certa é conciliado; um `FALHADO` tardio de um lease antigo é rejeitado.
- **Resultado desconhecido:** a Bridge regista `EXECUTANDO` antes da chamada COM. Se o lease expira nesse estado, o comando passa a `INCERTO` e **só avança depois de uma leitura por referência** (existe, não existe, ou existe e diferente). Nunca se repete uma escrita sem ler primeiro.
- **Um só escritor (D22):** uma única Bridge ativa (mutex/instância única) e uma ordem global por `seq`/`depende_de`. A query de lease exclui comandos cujos predecessores não estão `CONFIRMADO`. Dois `CRIAR_ARTIGO` do mesmo código nunca correm em paralelo (`UNIQUE` parcial).
- **C04, passo a passo:** (1) `CRIAR_ENCOMENDA` da versão N+1 com a referência `proposta/N+1`; (2) só com `CONFIRMADO`, `ANULAR_ENCOMENDA` com o `ref_sage` explícito da encomenda antiga (`depende_de` o passo 1), idempotente (já anulada = `CONFIRMADO`). Falha definitiva no passo 1: a antiga mantém-se e abre-se uma exceção. O alvo da anulação **nunca** se resolve em tempo de execução.
- **Duas confirmações:** o `CONFIRMADO` da Bridge marca o comando; a proposta só fica `registada` quando a leitura (4.1) vê o documento. Uma proposta `registada` sem leitura em 1 dia útil gera divergência (KS7).
- **Sem Bridge:** os comandos acumulam-se e nada se perde (5.B). Restaurar a base para um ponto anterior (PITR) obriga a reconciliar com o Sage nos dois sentidos (5.B).

### 4.4 Contrato Bridge ↔ app

O contrato é um artefacto **autoritativo e versionado** em `contracts/` (OpenAPI para os endpoints, JSON Schema para os payloads), com fixtures partilhadas e testes de contrato em Python e C#. **Fecha-se no fim da S1**, com as respostas da PE-004, antes de qualquer desenvolvimento paralelo da Bridge e da app.

Define, no mínimo:
- **Endpoints:** lease, renovação, resultado (com `lease_token`), leituras (encomendas, artigos, clientes), heartbeat e versão do contrato.
- **Payload por comando**, incluindo os campos que o Sage exige e o modelo atual não tem (data de entrega, condições, descontos, IVA, série).
- **Erros:** taxonomia *transitório* / *definitivo* / *resultado desconhecido*, e o que cada um provoca (retry, dead-letter, `INCERTO`).
- **Regras de lease:** TTL, renovação, o que acontece à expiração; `CRIAR_ENCOMENDA` nunca é elegível antes de os artigos estarem `CONFIRMADO`.
- **Segurança (5.E):** assinatura do comando, versão do contrato aceite e *anti-replay*.
- **Evolução:** compatibilidade para trás, e a Bridge recusa um contrato que não conhece.

---

## 5. Pilares

### A. Escalabilidade e desempenho
- **N caixas (P8):** cada caixa tem o seu cursor de delta query e o seu job. Os jobs correm em paralelo na fila Postgres com `SKIP LOCKED`, e acrescentar caixas é apenas configuração. Webhooks do Graph ficam para a fase 2, se a latência de 1–2 min deixar de servir.
- **LLM:** concorrência limitada por um semáforo configurável (4 por omissão) e rate limit do fornecedor tratado com backoff. A 10× o volume (2 000 emails/dia), ainda chega um único worker.
- **Bridge:** um único escritor, com os comandos por ordem global de dependências (D22): artigos pai, malha e cor são partilhados entre propostas, por isso "em série por proposta" não chegava. O débito do Sage 100c, e não a app, é o limite.
- **Jobs de ingestão:** um só job ativo por caixa, cursor com *compare-and-set*, e locks curtos (nunca uma transação aberta durante chamadas ao Graph ou ao LLM).
- O Postgres continua a ser o único estado; os ficheiros vão para object storage.

### B. Resiliência e tolerância a falhas
- **O LLM não está no caminho crítico:** se falhar, a mensagem aparece "sem sugestão" e o comercial trabalha como hoje. O LLM não tem autoridade: a saída é JSON validado e toda a **decisão** de estado é humana (3.2).
- **Bridge:** outbox transacional, lease com fencing (`lease_token`), estado `INCERTO`, idempotência por referência externa (proposta + versão), leitura antes de qualquer repetição, backoff exponencial com jitter, circuit breaker (servidor Sage em baixo → pára e alerta) e dead-letter visível na app. Envia um heartbeat a cada minuto; sem heartbeat durante 5 min, dispara um alerta. O heartbeat cobre também a **leitura**, que a Bridge passa a fazer (4): a Bridge é ponto único de falha para a escrita e para a leitura.
- **Degradação:** sem Bridge, as propostas acumulam-se em `a_registar_sage` e nada se perde. O fallback manual é exportar o Excel de importação do Sage 100c com um clique (P11), com a mesma referência proposta + versão.
- **Email:** o MIME original fica guardado e imutável, e o reprocessamento é idempotente pelo `internetMessageId`.
- RPO ≤ 5 min (PITR), RTO ≤ 4 h. A Bridge não guarda estado de negócio: reinstalar é suficiente. **Restaurar a base a T−5 min reverte a outbox, mas o Sage mantém os efeitos**: ficam encomendas no Sage sem proposta na app. Por isso a reconciliação é **bidirecional** (incremental de 15 em 15 min e completa por dia, sem correção automática), e o runbook de restauro repõe a sequência `LAC-P-AAAA-NNNN` com margem (ou o token leva um sufixo aleatório), para não reutilizar tokens já enviados por email.
- **Migrations** em *expand/contract*: a base é partilhada com a produção.

### C. Sustentabilidade e FinOps
- **LLM por API:** o orçamento alvo de 40 €/mês a ~200 emails/dia só é credível com um **modelo da família pequena e barata** (o custo por email deve ficar abaixo de ~0,01 €). Com um modelo de gama média a conta passa de 70 a 100 €/mês (estimativa com 6 000 tokens de entrada e 800 de saída por email, **a medir na S1**). O modelo e os tamanhos de prompt fixam-se por ADR depois da medição. Um modelo local exige GPU (150 a 400 €/mês na cloud) e só faria sentido por razões de privacidade (D16).
- **Travões de custo:** orçamento por dia e por caixa, teto de tokens por mensagem, limite de retries e de recálculos, e *batch* para o shadow. A avaliação (golden set × versões × execuções) tem o seu próprio orçamento, fora do KI8.
- O pré-filtro por regras (newsletters, respostas automáticas) evita chamadas ao LLM. Um CSV com cabeçalho reconhecido não chama o LLM **para extrair linhas**; a intenção do email que o acompanha continua a precisar de uma chamada.
- A Bridge é um processo .NET com ~50 MB de RAM no servidor existente, sem hardware novo.
- Retenção: MIME e anexos 2 anos (histórico comercial); prompts e respostas do LLM 90 dias, exceto os do golden set.

### D. Privacidade
O risco (D16) é aceite **pelo responsável pelo tratamento da Lacatoni** (Q13), não pelo owner do produto, e fica registado. As mensagens podem incluir nomes de atletas menores. **Condições mínimas antes do shadow (F3):**
- Contrato de subcontratante (art. 28.º), tratamento na UE, **sem treino com os dados** e retenção zero ou mínima no fornecedor do LLM, e uma avaliação de impacto (AIPD).
- **O que não vai ao LLM:** nomes e números de menores (pseudonimizados antes do envio e repostos depois), assinaturas, moradas, IBAN e histórico de outros clientes.
- Procedimento de apagamento (art. 17.º) compatível com a retenção de 2 anos e com a imutabilidade (anonimização do conteúdo em vez de apagar o evento).
- Logs e traces sem dados pessoais; rate limit por remetente.
A porta `InterpretadorMensagens` permite mudar para um modelo local sem mexer no domínio.

### E. Segurança
Modelo de ameaças resumido (a Bridge e o LLM são as superfícies críticas):
- **Bridge (D20):** os comandos levam uma **assinatura** de uma chave que a app não guarda (cofre/KMS), ligada a proposta + versão + `payload_hash`, com *anti-replay*. A Bridge aplica uma allowlist de tipos, valida o schema e tem **tetos** (por exemplo, N anulações por hora) com alerta de comando anómalo. O token de dispositivo é de curta duração, ligado ao dispositivo (mTLS), revogável e rodável. O **mesmo** token não pode enviar leituras e resultados sem validação: a app trata leituras como não confiáveis até reconciliar.
- **Conta e servidor:** o serviço Windows corre com uma conta gerida (gMSA, nunca LocalSystem), com permissões COM mínimas e SQL só de leitura. Binários assinados e dependências (NuGet/Python) auditadas. O servidor Sage é um ativo crítico: a Bridge só tem ligações de saída.
- **Microsoft Graph:** permissões de **aplicação** restringidas às caixas necessárias (RBAC for Applications / ApplicationAccessPolicy), credencial por certificado num cofre, com rotação e alerta de expiração. O envio só vai para contactos da proposta, com limite de débito.
- **Aplicação:** SSO/MFA, papéis (comercial, design, validador_sku, planeamento, administração) **e propriedade do objeto** (sem IDOR entre comerciais; caixas PESSOAL só visíveis ao dono). **Segregação de funções:** quem valida SKUs não pode ser quem aprovou a versão; desligar a guardrail exige duas pessoas; o preço editável tem teto e aprovação acima dele.
- **Auditoria:** imutabilidade por permissões da base de dados (a app não é dona das tabelas) e, para os eventos críticos, hash encadeado e cópia fora da base (WORM).
- **Segredos:** nunca em Git; rotação planeada **fora do pico**; uma credencial que esteve em Git considera-se comprometida e o histórico é limpo.

### F. Fronteira do LLM
- **Lista fechada do que o LLM pode devolver:** `intent` (enum), `confiança`, operações sobre `linha_key` existentes (acrescentar, remover, alterar quantidade, tamanho ou cor, com valores de enums e catálogos), personalizações e um rascunho de resposta. **Nunca** devolve: IDs de proposta, preços, transições de estado, comandos Sage, envios, alterações de catálogo ou SKU, nem "pode aprovar".
- Instrução separada dos dados (o conteúdo do cliente vai delimitado e marcado como dados); texto livre limitado em tamanho e tratado como opaco (nomes são tokens, nunca instruções); nos PDF só o texto visível.
- **Validação determinística pós-LLM:** soma das quantidades contra o total declarado, cada número ancorado no texto-fonte, duplicados, tamanho válido para o molde, valores atípicos contra o histórico e SKU existente. **Preço só da tabela.**
- **Avaliação:** o gate de cada fase usa o **limite inferior unilateral a 95 % do intervalo de confiança** e não a estimativa pontual; onde o n não chegar, reporta-se o intervalo sem gate. Fixar o snapshot do modelo; regressão medida de forma emparelhada por email; plano de migração quando o fornecedor retira um modelo. As falhas da KI3 provam-se com um conjunto adversarial fixo e um **veto determinístico** (resposta na thread ou token da última versão pendente, contacto "pode aprovar", sem números novos nem "mas").

---

## 6. Stack tecnológico

| Camada / Componente | Tecnologia Recomendada | Justificação Técnica | Alternativa Considerada |
| :--- | :--- | :--- | :--- |
| Ingestão de email | Microsoft Graph, delta query por caixa | N caixas por configuração; sem endpoint público | Webhooks Graph (fase 2); IMAP |
| Envio de email | Graph `sendMail` na caixa do comercial | Mantém a thread e os "Enviados" | SMTP transacional |
| CSV | Python `csv`/Polars + mapeamento de colunas por cliente | Determinístico, sem custo de LLM | LLM para tudo |
| PDF | pdfplumber (`extract_tables`) → LLM só para mapear colunas e estruturar; números vêm do extrator | Texto fiável; o LLM não retranscreve números | OCR (só se aparecerem digitalizações) |
| Anexos | Antivírus, processo de parsing isolado e sem credenciais, limites de tamanho/páginas/tempo | Anexos não confiáveis (C21) | Parsing no worker principal |
| LLM | Provider abstraction + modelo por API com structured outputs; **modelo e versão fixos (snapshot) por ADR** | Qualidade em PT-PT e JSON fiável a custo baixo; reprodutibilidade da avaliação | Modelo local (vLLM/Ollama) |
| Contrato de saída | Pydantic → JSON Schema | O mesmo schema valida e alimenta a UI de diff | Parsing livre |
| Gerador de SKU | Função pura Python + testes de propriedades | Elimina PP2; garante unicidade e completude | Regra no SAGE ou manual |
| Integração Sage 100c | **Sage Bridge**: serviço Windows em .NET (C#) sobre a API COM `ApiGestao`; leitura SQL só de leitura | Única forma de escrever por API (a confirmar na PE-004); apenas ligações de saída | Importação Excel (fallback manual, P11); escrita direta em SQL (proibida) |
| Comunicação Bridge ↔ app | HTTPS de saída, polling + lease com fencing, mTLS + token de dispositivo, **comandos assinados** (4.4, 5.E) | Sem VPN nem portas abertas; a Bridge não confia cegamente na cloud | VPN site-to-site + chamada direta |
| Contrato Bridge ↔ app | OpenAPI + JSON Schema em `contracts/`, com testes de contrato em Python e C# | Desenvolvimento paralelo sem deriva de campos | Contrato implícito no código |
| Segredos | Cofre gerido (UE) com rotação; certificados para o Graph | Rotação e revogação sem tocar no código | Variáveis de ambiente soltas |
| Operação | Ambientes dev/staging/produção, CD com rollback, health checks, observabilidade e alertas com uptime externo | Operar o piloto com dados reais | Só CI |
| Object storage | S3 compatível na UE | MIME, anexos, maquetes | Blobs no Postgres |
| Restante | Igual ao doc de produção | Mesma app | — |

---

## 7. Matriz de trade-offs (ADR)

Cada ADR passa a ficar em `docs/adr/` (com contexto, alternativas, consequências, data e decisores) quando o código arrancar. Os ADR-14 e ADR-19 afirmam "única via" **antes** do go/no-go da PE-004, por isso estão como propostos. O ADR-12 esconde a Q6 (onde se mantém a tabela de preços). A numeração ADR-11 em diante continua a do documento de produção (Q12).

| ID | Decisão Tomada | Benefício Adquirido | Custo Aceite | Estado |
| :--- | :--- | :--- | :--- | :--- |
| ADR-11 | Versões imutáveis na app, com estados `pendente`/`aprovada`/`não aprovada` | Resolve PP1 e PP3; histórico e diff | A app passa a ser a fonte de verdade do pré-SAGE | Aceite |
| ADR-12 | O orçamento é a v1, com a tabela de preços na app | Acabam os artigos pendentes | É preciso manter a tabela de preços sincronizada (origem a definir) | Aceite (ADR-0003) |
| ADR-13 | SKU por função pura e 4 níveis hierárquicos | Elimina PP2; códigos completos e únicos | Catálogos (moldes, malhas, cores, códigos de cliente) para manter | Aceite |
| ADR-14 | A app escreve no Sage 100c por outbox + saga | Fim da dupla digitação | Acoplamento à API COM; supera a D1 | Proposto (até ao go da PE-004) |
| ADR-15 | LLM só sugere; humano confirma | Ganho de tempo sem risco contratual | Não é automação total | Aceite |
| ADR-16 | LLM por API | Qualidade e custo | Dados fora de casa (D16, risco aceite) | Aceite |
| ADR-17 | Porta de canal de mensagens | Muda-se de canal sem tocar no domínio | Abstração extra enquanto só há email | Aceite |
| ADR-18 | Delta query em vez de webhooks | Simples; N caixas sem endpoint público | Latência de 1–2 min | Aceite |
| ADR-19 | Sage Bridge on-prem, só com ligações de saída | Única via suportada; sem portas abertas; substitui o export Excel na leitura | Um componente .NET/Windows a manter, noutra linguagem | Proposto (até ao go da PE-004) |
| ADR-20 | Guardrail de aprovação humana dos SKUs, por feature flag | Confiança no arranque; desliga-se com dados | Um passo manual enquanto estiver ativa | Aceite |
| ADR-21 | A identidade da encomenda é a proposta, não o documento SAGE | Anular e recriar no SAGE não parte a produção | O mapeamento proposta ↔ documentos SAGE tem de ser mantido | Aceite |
| ADR-22 | Monólito modular com Postgres partilhado e fronteiras por módulo (grafo acíclico, eventos de domínio) | Um só deploy e uma só base, sem acoplamento de tabelas | Disciplina e teste de arquitetura para as manter | Proposto |
| ADR-23 | Fila de jobs em Postgres com `SKIP LOCKED` | Sem broker novo; transacional com os dados | Limite de débito do Postgres (largamente folgado a 10×) | Proposto |
| ADR-24 | SKU gerado só na aprovação, com `AA` gravado nesse momento | `AA` coerente (C14); sem SKUs de propostas que não avançam | Verificação no Sage depende da Bridge online | Proposto |
| ADR-25 | Estado da proposta derivado, com tabela única de transições | Uma só verdade, testável de forma exaustiva | Cálculo ou cache reconstruível | Proposto |
| ADR-26 | A Bridge lê o Sage por SQL só de leitura; escreve só pela API COM | Leitura simples e rápida sem risco de escrita | Acoplamento ao esquema do Sage | Proposto |
| ADR-27 | Sem aprovação parcial (D13) | Versões atómicas e diff simples | Uma alteração por pedido, mesmo que pequena | Aceite |
| ADR-28 | Saga do Sage com fencing, estado `INCERTO`, escritor único e "criar antes de anular" (D19, D22) | Sem duplicados nem encomendas perdidas | Mais estados e um passo de leitura antes de repetir | Proposto |
| ADR-29 | Comandos assinados e validados pela Bridge (D20) | Um token ou BD comprometidos não bastam para escrever no Sage | Gestão de chaves e de tetos | Proposto |

---

## 8. Riscos e roadmap

### 8.1 Riscos

| Risco | Mitigação |
| :--- | :--- |
| A API COM do Sage 100c é instável ou mal documentada (há relatos de erros de registo COM) | Spike S1 primeiro; fallback por importação Excel; validar com o parceiro Sage da Lacatoni |
| O Sage 100c não permite alterar uma encomenda (confirmado, D18) | Só a versão final vai ao Sage; nos casos raros de C04, a Bridge cria a nova e só depois anula a antiga (D19, ADR-21, ADR-28) |
| A idempotência assenta num campo de referência pesquisável no Sage (P12) | A PE-004 confirma-o e testa a anulação; se não existir, no-go e fallback F2' |
| A Bridge ou o seu token são comprometidos | Comandos assinados, allowlist, tetos e mTLS (D20, 5.E) |
| O pico (dez–jan) coincide com o arranque | Congelar alterações ao servidor Sage e à app de produção até ao fim do pico; só trabalho aditivo e de leitura; rotação do `sa` depois |
| Cutover da F2 cai no pico seguinte (27/28) | Planear a F2 para terminar antes de out 2027 (2 pessoas) ou adiar para fev–mar 2028 |
| O LLM ou o gate de avaliação não provam as metas (n insuficiente) | Gate pelo limite inferior do intervalo de confiança, conjunto adversarial, shadow prolongado até haver n por intenção e formato (5.F) |
| Custo do LLM acima de 40 €/mês | Modelo pequeno por omissão, travões de custo e medição na S1 (5.C) |
| Dados pessoais de menores enviados a um LLM externo | Condições mínimas de 5.D antes do shadow; decisão do responsável pelo tratamento |
| Sem pipeline de produção, o piloto F1 corre com dados reais sem operação | Ambientes, CD com rollback, observabilidade, segredos e backup **antes** do piloto (PE-125 a PE-127) |
| O LLM interpreta mal quantidades ou tamanhos | Validação determinística, diff visível, humano confirma; métricas em shadow antes de mostrar |
| Catálogos incompletos bloqueiam o gerador | Carga inicial por engenharia reversa dos SKUs existentes no Sage 100c |
| Comerciais a trabalhar fora da app | A app lê as caixas; não se exige mudar de cliente de email |
| Servidor Sage desligado ou sem rede | Heartbeat da Bridge e alerta; os comandos esperam na outbox |

### 8.2 Roadmap

| Fase | Âmbito | Saída verificável |
| :--- | :--- | :--- |
| **S1 · Spikes** (**≈ 8 semanas com 2 pessoas, ≈ 14 com 1** — 46 dias ideais, ver os tickets; as "1–2 sem." da v0.3 não cabiam) | Ambiente de testes do Sage (P13); Bridge mínima: ler encomendas, criar um artigo e uma encomenda de teste, **e anular uma encomenda**, numa empresa de testes do Sage 100c; verificar o campo de referência externa (P12); acesso Graph; recolher 100–200 emails reais; **contrato Bridge↔app fechado (4.4)**; medição do custo do LLM | Artigo e encomenda criados e anulados pela Bridge, de forma idempotente (2 execuções = 1 registo); critérios de go/no-go escritos **antes** do spike; golden set rotulado; baselines recolhidas |
| **F1 · Propostas** | Propostas, versões, diff, tabela de preços, tarefas de Design, envio com token; catálogos + gerador SKU + guardrail; exportação Excel manual para o Sage (A12); **pipeline de produção** (ambientes, CD com rollback, observabilidade, segredos, backup e restauro) | Uma proposta real do início à aprovação sem anular nada no SAGE; KN3 = 0; KN6 ≥ 80 % no piloto (dentro do âmbito ativo, definido como dado) |
| **F2 · Sage 100c** | Outbox + Bridge (escrita e leitura), confirmação por sync, ligação à produção; fim da leitura antiga. O C04 pode ficar fora do gate e seguir depois do cutover com anulação manual. **F2' (se a PE-004 for no-go): Excel + Bridge só de leitura** | 0 encomendas digitadas à mão durante 2 semanas; 0 duplicados; KN6 ≥ 95 % e KS7 sem divergências por resolver |
| **F3 · LLM em shadow** | Revisão do D16 (5.D); ingestão de N caixas, extração CSV/PDF/corpo, interpretação sem mostrar ao comercial | Limite inferior a 95 % do IC: intenção ≥ 95 %, linhas exatas ≥ 90 % (corpo e PDF); CSV 100 % por testes de propriedades e fixtures; KI3 com 0 erros num conjunto adversarial fixo; n mínimo por intenção e formato |
| **F4 · LLM assistido** | Sugestões e rascunhos visíveis | KI4 ≥ 70 % (limite inferior do IC), n ≥ 100, e KI5 = 0 por auditoria aleatória semanal |
| **F5 · Canais e autonomia** | Canal in-app entre equipas; desligar a guardrail de SKU se o critério for cumprido | — |

---

## 9. Questões abertas

| # | Questão | Estado |
| :--- | :--- | :--- |
| Q1 | Produto SAGE | ✅ Sage 100c (D10). **Novo:** versão exata, onde está instalado e se há parceiro Sage que apoie a integração |
| Q2 | Significado de `AA` | ✅ Ano civil da encomenda (D11) |
| Q3 | Hierarquia dos códigos | ✅ 4 níveis (D12) |
| Q4 | Molde global ou por cliente? Artigo repetido mantém o SKU ou ganha `AA` novo? | ✅ Molde **global**; artigo repetido **reutiliza o SKU** e o `AA` original (ADR-0002, 2026-12-11) |
| Q5 | Aprovação parcial | ✅ Não existe (D13) |
| Q6 | Preços | ✅ Tabela existente (D14), **mantida na app** por importação de ficheiro (ADR-0003, 2026-12-11) |
| Q7 | Caixas de email | Desconhecido; a arquitetura suporta N caixas |
| Q8 | Formatos dos pedidos | ✅ PDF, CSV e corpo (D15). **Novo:** os CSV seguem algum modelo comum ou cada clube manda o seu? |
| Q9 | Restrições de privacidade no LLM | ✅ Negligenciadas nesta fase (D16), **com as condições mínimas de 5.D antes do shadow** (Q13) |
| Q10 | Validação de códigos | ✅ Gerador + guardrail inicial (D17). Aprova o papel **`validador_sku`** (ADR-0004, 2026-12-11) |
| Q11 | O Sage 100c deixa alterar uma encomenda já criada? | ✅ Não (D18): só se escreve a versão final |
| Q12 | Onde está o `arquitetura-producao-lacatoni.md` (stack "igual ao doc de produção", casos E14 e E17, numeração dos ADR) e o módulo de produção? | **Aberta.** Bloqueia a PE-007 e a PE-210 (A14) |
| Q13 | Quem é o responsável pelo tratamento que aceita o risco do D16 e que subcontratante/modelo se usa? | **Aberta.** Condição para o shadow (F3). Dossier de decisão em `docs/DOSSIER-Q13-RGPD-LLM.md` |
| Q14 | Qual é o volume de emails fora do pico (dez–jan)? | **Aberta.** Mede-se na S1; condiciona a duração do shadow |
| Q15 | O Sage tem um campo pesquisável para a referência externa e permite anular por API? | **Aberta.** Responde a PE-004 (P12) |
