# Lacatoni — Pré-encomenda: tickets de implementação e KPIs

> Versão 0.2 · 2026-12-09 · Deriva de [ARQUITETURA-PRE-ENCOMENDA.md](ARQUITETURA-PRE-ENCOMENDA.md) v0.4
> Os códigos D, P, PP, C, E, Q e ADR são os do documento de arquitetura. `PE-` identifica tickets, `K` identifica KPIs e `A` identifica pontos a corrigir na arquitetura (secção 3).

**Como ler**
- **Prioridade:** `P0` bloqueia o gate da fase · `P1` necessário na fase · `P2` pode deslizar.
- **Estimativa** (dias ideais de uma pessoa): `S` = 1 · `M` = 3 · `L` = 5 · `XL` = 8. Um `XL` **tem de ser partido em passos do tamanho de um PR** antes de arrancar. São estimativas iniciais, a rever depois da S1.
- **Metas dos KPIs:** `doc` = está no documento de arquitetura · `prop.` = proposta deste ficheiro, a validar.
- **Definição de pronto (todos os tickets):** critérios de aceitação cumpridos, testes automáticos no CI, migrations aplicáveis numa base vazia, alterações de estado auditadas (quem, quando, o quê) e nenhum dado real de clientes no Git.

---

## 1. Resumo e gates

| Fase | Tickets (n · dias) | Gate de saída (tudo obrigatório) |
| :--- | :--- | :--- |
| **S1 · Spikes e fundações** | PE-001 a PE-012 (13 · 46) | Artigo e encomenda de teste criados **e anulados** pela API, 2 execuções = 1 registo (`doc`) · critérios de go/no-go escritos antes do PE-004 · contrato Bridge↔app fechado (PE-012) · golden set rotulado, com o n calculado · baselines recolhidas · decisão go / no-go / F2' |
| **F1 · Propostas** | PE-101 a PE-127 e PE-212 (28 · 102) | 1 proposta real do início à aprovação sem anular nada no Sage (`doc`) · KN3 = 0 · KN6 ≥ 80 % no piloto (âmbito ativo como dado, ≥ 20 encomendas) · pipeline de produção em uso e backup restaurado **antes** do piloto |
| **F2 · Sage 100c** | PE-201 a PE-216, sem o PE-212 (15 · 78) | KS1 = 0 durante 2 semanas (`doc`) · KS2 = 0 (`doc`) · KS7 sem divergências por resolver há mais de 1 dia útil · KN6 ≥ 95 % · KP1 e KP2 já provados na F1. O C04 (PE-206) **não** é gate |
| **F3 · LLM em shadow** | PE-301 a PE-315 (15 · 44) | Pelo **limite inferior do IC a 95 %**: KI1 ≥ 95 %, KI2 ≥ 90 % corpo e PDF (`doc`) · CSV 100 % por testes de propriedades · KI3 com 0 erros no conjunto adversarial · n mínimo por intenção e formato · D16 revisto (PE-313) |
| **F4 · LLM assistido** | PE-401 a PE-405 (5 · 13) | KI4 ≥ 70 % pelo limite inferior do IC, n ≥ 100 (`doc`) · KI5 = 0 por auditoria aleatória |
| **F5 · Canais e autonomia** | PE-501 a PE-503 (3 · 9) | Critério KN4 cumprido antes de desligar a guardrail |
| **F6 · Agente de pedidos** | PE-601 a PE-615 (15 · 33) | O E2E "o comercial confirma o rascunho e a Design recebe a tarefa" passa · com a flag desligada, nada muda · KI4 medido nos pedidos novos antes de ligar o agente para os comerciais ([ADR-0007](adr/0007-agente-de-pedidos.md)) |

**Total:** 94 tickets, ~325 dias ideais de uma pessoa (a v0.1 tinha 63 e ~207; a F6 juntou 15 e ~33), sem contar esperas (piloto, 2 semanas de cutover, 4 semanas de shadow, e ~15 dias de esperas externas: Sage, IT, M365). O aumento vem de tickets em falta (operação, segurança, adoção, contrato) e da reestimativa dos tickets `XL`.

**Calendário** (estimativa: 65 % de foco, 21 dias úteis por mês, arranque em jan de 2027, 2 pessoas = ×1,7):

| | 1 pessoa | 2 pessoas |
| :--- | :--- | :--- |
| S1 (46 d) | ≈ 14 semanas | ≈ 8 semanas |
| Até ao fim da F2 (226 d) | ≈ 17 meses: cutover por volta de **mai de 2028** | ≈ 10 meses: cutover por volta de **out de 2027** |
| Até ao fim da F5 (292 d) | ≈ 21 meses | ≈ 13 meses |

Com 1 pessoa, o pico 27/28 apanha a F2 a meio: **não se faz cutover em dez–jan**. A F3 não depende da F2 e pode correr em paralelo com a segunda pessoa.

**Caminho crítico até ao Sage:** (externos: Q1, Q12, informática, consentimento M365) → PE-009 → PE-010 → **PE-004** → PE-012 → PE-201 → PE-202 → PE-203 → PE-204 → PE-205 → PE-207 → PE-210 → PE-213. A PE-201 precisa ainda de PE-104 e PE-115 (que vêm de PE-007 → PE-103) e do go da PE-004; o PE-213 precisa também do PE-121 (o KS1 = 0 exige propostas reais) e de todos os `P0` da F2. Em paralelo: PE-202 ‖ PE-203 (com o contrato fechado), PE-204 ‖ PE-207 ‖ PE-208, a F3 (PE-301, 305, 306, 307) ‖ F2, e o PE-002a e o PE-002b com tudo (a rotulagem só depois do pico).

**Se a PE-004 for no-go (F2'):** Excel + Bridge só de leitura. Saem PE-204, 205, 206, 211 e parte da 202/203 (≈ −20 d); o PE-005 e o PE-120 passam a ser o caminho principal.

**Urgente (hoje é 9 dez, o pico está a decorrer).** O pico só volta daqui a um ano.
- **Seguro agora (aditivo ou de leitura):** PE-002a (exportar emails), PE-009 (conta nova só de leitura), PE-001 (fora de horas), PE-003 (Graph em caixa de teste), PE-006 (só `SELECT`), PE-007 (sem tocar em produção), e os pedidos de espera longa: Q1, parceiro Sage, consentimento M365, regras de rede, Q12.
- **Não fazer agora:** rotação do `sa` (PE-011), qualquer teste COM no servidor de produção, escritas na empresa real, deploys ou migrations na base de produção, cutover. **Congelar alterações ao servidor Sage e à app de produção até ao fim do pico.**
- **Só depois do pico:** PE-002b (pede os comerciais), PE-004 e PE-011.

**Arranque (9–22 dez):**
- **Dia 1 (0,5 d):** pedir a Q1, o parceiro Sage e a empresa de testes, o consentimento M365 admin com caixa de teste, a conta SQL só-leitura e as regras de rede à IT; confirmar o Q12.
- **Semana 1:** PE-002a (1 d) → PE-009 → PE-001 (queries fora de horas, método e KN1 a 12 meses) → início do PE-003.
- **Semana 2:** PE-003, PE-006 e amostras de dezembro para KN2, KN7 e KN8; com 2 pessoas, o PE-007 em paralelo (esqueleto, CI e staging).
- **Parar a 23 dez.**

---

## 2. KPIs

### 2.1 Regras de medição
- Cada KPI tem uma única fonte. A partir da F1 é calculado no servidor, a partir de eventos imutáveis (PE-118), e nunca à mão.
- Durações em **horas úteis** (dias úteis, 09:00–18:00, feriados excluídos), salvo indicação. Reporta-se p50 e p90, não a média.
- Um KPI com menos de 20 observações na janela aparece como "amostra insuficiente" e não conta para um gate, salvo os KPIs de tolerância zero.
- **Os gates de qualidade (KI1 a KI5, KN4) usam o limite inferior unilateral a 95 % do intervalo de confiança** (Wilson ou Clopper-Pearson), e não a estimativa pontual. Quando o n não chega, o KPI reporta-se com o intervalo e **sem gate**; um KPI de tolerância zero prova-se com o n mínimo da regra dos três (0 erros em n casos dá um limite superior de ≈ 3/n; para ≤ 1 % são precisos 299).
- O âmbito ativo do KN6 é **um dado** (lista de clientes e tipos de encomenda), guardado e versionado no arranque do piloto.
- Metas relativas (−X %) só ficam fechadas depois da baseline (PE-001). Se a baseline não for mensurável, a meta passa a absoluta e isso fica registado.

### 2.2 Negócio

| ID | KPI | Fórmula | Fonte | Baseline | Meta | Janela |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **KN1** | Anulações pré-aprovação (PP1) | N.º de documentos provisórios anulados no Sage antes da aprovação ÷ N.º de encomendas definitivas. As anulações pós-aprovação (C04) contam à parte | Sage (leitura) | PE-001 | **0** no âmbito da app (`doc`, F1) | Mensal |
| **KN2** | Tempo de criação de códigos (PP2) | Da aprovação da versão até todos os SKUs novos estarem validados | Eventos `versao_aprovada` → `skus_validados` | PE-001 (pedido → código criado) | Com guardrail: p50 ≤ 1 h, p90 ≤ 4 h · sem guardrail: p95 ≤ 1 min de relógio (`prop.`) | 4 semanas |
| **KN3** | Colisões de SKU | N.º de SKUs gerados que chegam ao Sage com um código já usado por outro artigo | `sage_comando` + exceções | PE-001, se mensurável | **0** (`doc`, C11) | Contínua |
| **KN4** | Correção humana de SKUs | SKUs corrigidos ou rejeitados na guardrail ÷ SKUs gerados | Validação de SKU | — | **0** durante 4 semanas **e** ≥ 200 SKUs (ver A10) | Móvel |
| **KN5** | Artigos pendentes na conversão (PP3) | Encomendas definitivas com linhas diferentes da versão aprovada ÷ encomendas definitivas | Comparação versão aprovada ↔ Sage | PE-001 | **0 %** (`doc`, ADR-12) | Mensal |
| **KN6** | Cobertura do pipeline (PP4) | Encomendas definitivas no Sage com proposta na app ÷ todas as encomendas definitivas **do âmbito ativo** | Sage + app | 0 % | Piloto ≥ 80 % · fim da F2 ≥ 95 % (`prop.`) | Semanal |
| **KN7** | Lead time da pré-encomenda | Do primeiro pedido até à versão aprovada, decomposto em espera do comercial, do Design e do cliente | Eventos de estado | PE-001 (amostra ≥ 30) | p50 −20 %, sem contar a espera do cliente (`prop.`) | Trimestral |
| **KN8** | Resposta a um pedido de alteração | Do email com a alteração até ao envio da versão N+1 | Mensagem + `enviada_em` | PE-001 (amostra ≥ 30) | p50 −30 % na F1, −50 % na F4 (`prop.`) | 4 semanas |
| **KN9** | Versões por proposta aprovada | Média e p90 de `n` na aprovação. Contextualiza KN1 e KN7 e **não tem meta**: mais versões podem ser só mais clientes exigentes | App | — | Informativo | Mensal |

### 2.3 Integração Sage

| ID | KPI | Fórmula | Fonte | Meta | Janela |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **KS1** | Encomendas digitadas à mão | Encomendas definitivas do âmbito sem `sage_comando` confirmado na origem | Sage + `sage_comando` | **0** (`doc`) | 2 semanas seguidas |
| **KS2** | Duplicados no Sage | Artigos com o mesmo código, ou encomendas não anuladas com a mesma referência externa, acima de 1 | Query de reconciliação diária | **0** (`doc`) | Contínua |
| **KS3** | Tempo até ao registo | De `a_registar_sage` a `registada`, com a Bridge online | Eventos | p95 ≤ 10 min de relógio (`prop.`) | 4 semanas |
| **KS4** | Sucesso sem intervenção | Comandos `CONFIRMADO` sem ação humana ÷ comandos terminados | `sage_comando` | ≥ 98 % (`prop.`) | 4 semanas |
| **KS5** | Disponibilidade da Bridge | Minutos úteis com heartbeat ÷ minutos úteis | Heartbeat (1/min) | ≥ 99 % (`prop.`) | Mensal |
| **KS6** | Deteção de falha da Bridge | Do último heartbeat ao alerta entregue | Alertas | ≤ 6 min (`doc`: 5 min, mais 1 de entrega) | Por incidente |
| **KS7** | Divergência app ↔ Sage | Encomendas registadas em que linhas, quantidades ou preços diferem da versão aprovada | Reconciliação diária | **0** por resolver há mais de 1 dia útil (`prop.`) | Diária |

### 2.4 LLM e email

| ID | KPI | Fórmula | Fonte | Meta | Janela |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **KI1** | Exatidão da intenção | Emails com a intenção certa ÷ emails. Classes: pedido novo, alteração, aprovação, dúvida, outro | Golden set e shadow | ≥ 95 % (`doc`) | Por versão de prompt ou modelo |
| **KI2** | Linhas exatas | Linhas com artigo, cor, tamanho e quantidade todos certos ÷ (linhas do rótulo ∪ linhas extraídas). Uma linha inventada conta como erro | Golden set e shadow, por formato | Corpo e PDF ≥ 90 % · CSV 100 % (`doc`) | Idem |
| **KI3** | Falsas aprovações | Emails classificados como aprovação que não o são (inclui C02 e C03) ÷ emails classificados como aprovação | Golden set e shadow | ≤ 1 % (`prop.`) | Idem |
| **KI4** | Sugestões aceites sem edição | Sugestões aceites com `diff_humano` vazio ÷ sugestões decididas | `interpretacao` | ≥ 70 % (`doc`), n ≥ 100 | 4 semanas |
| **KI5** | Erros escapados | Sugestões aceites em que se descobre depois um erro de quantidade, tamanho, artigo ou aprovação que chegou ao cliente ou ao Sage | Exceções com causa `llm` | **0** (`prop.`) | Contínua |
| **KI6** | Latência da ingestão | Da receção na caixa à mensagem gravada na app | `mensagem` | p95 ≤ 2 min (`doc`, ADR-18) | Semanal |
| **KI7** | Associação automática | Mensagens ligadas à proposta certa sem triagem ÷ respostas a propostas existentes | `mensagem` + correções | ≥ 90 % (`prop.`); associação errada ≤ 0,5 % | 4 semanas |
| **KI8** | Custo do LLM | € por mês e € por email interpretado | Uso do fornecedor | ≤ 40 €/mês a ~200 emails/dia (`doc`) | Mensal |
| **KI9** | Mensagens perdidas | Mensagens nas pastas vigiadas que não existem na app | Reconciliação diária | **0** (`prop.`) | Diária |

### 2.5 Plataforma

| ID | KPI | Meta | Como se prova |
| :--- | :--- | :--- | :--- |
| **KP1** | RPO | ≤ 5 min (`doc`) | Restauro point-in-time cronometrado (PE-212) |
| **KP2** | RTO | ≤ 4 h (`doc`) | Idem, num ambiente limpo |
| **KP3** | Cobertura das funções críticas (gerador de SKU, máquina de estados, diff, validações) | ≥ 95 % de ramos (`prop.`) | Relatório do CI |
| **KP4** | Transições sem autor humano | **0** decisões de versão sem `utilizador_id` (`doc`, ADR-15) | Constraint na base de dados e query diária |

---

## 3. Pontos a corrigir na arquitetura

Encontrados ao decompor o documento e ao cruzá-lo com o `gestao-producao-lacatoni` e o `sage_con`. Os tickets assumem a resolução indicada; **se alguma estiver errada, muda o ticket referido.**

**Na arquitetura v0.4 já estão incorporados** A1, A2 (D19), A4, A5, A6, A7 (C22), A8, A9, A10, A12 e A13, e o A3 em parte (o `XX` confirma-se na PE-006). Continuam só nos tickets o A11, e o A14, que passou a Q12. Os pontos A15 a A22 vêm da revisão de 09/12.

| # | Ponto | Resolução assumida | Tickets |
| :--- | :--- | :--- | :--- |
| A1 | A secção 4.3 põe os comandos na outbox "na transação da aprovação", mas com a guardrail ativa os SKUs ainda não estão validados (2.1, 3.2) | Enfileirar na transição para `a_registar_sage` | PE-201 |
| A2 | Se a referência externa for só o n.º da proposta, no C04 a Bridge encontra a encomenda anterior e conclui "já existe" | Referência = proposta + versão (`LAC-P-2026-0123/4`); documentos anulados são ignorados | PE-205, PE-206 |
| A3 | `XX` = cliente não bate com os exemplos reais: a encomenda 26ENC/2053, de um só clube, tem SKUs `MT` e `LC`. Parece haver um prefixo da casa ou de catálogo | Tratar `XX` como catálogo próprio, não como `cliente.codigo`, até PE-006 confirmar | PE-006, PE-102, PE-114 |
| A4 | Não há estado para a proposta perdida ou cancelada | Acrescentar `cancelada`, com motivo obrigatório | PE-104 |
| A5 | Há personalizações em várias regras (C08, C09), mas sem tabela e sem regra de escrita no Sage. A produção espera-as **a seguir às peças** a que se aplicam, com códigos próprios (`NOME`, `NUMC`, `PUBC`…) | Tabela `personalizacao`; a Bridge preserva a ordem das linhas | PE-103, PE-205 |
| A6 | `sage_doc_atual` guarda um só documento, mas o ADR-21 exige o mapeamento de todos | Tabela `proposta_sage_doc` (histórico) | PE-103, PE-206 |
| A7 | Um cliente novo tem de existir no Sage antes da encomenda e não há comando para o criar | Criação manual no Sage; a proposta não avança para `a_registar_sage` sem código Sage do cliente | PE-101, PE-201 |
| A8 | `tipo` (ORÇAMENTO, PROVISÓRIA, DEFINITIVA) muda depois do envio, mas a versão é imutável | `tipo` passa a derivado: `n = 1` é orçamento, `aprovada` é definitiva | PE-103 |
| A9 | No C04, passar logo `aprovada → não aprovada` deixa a encomenda sem versão válida se o cliente desistir da alteração | A versão aprovada só é substituída **quando N+1 for aprovada** | PE-104, PE-206 |
| A10 | O critério da guardrail, "4 semanas **ou** 200 SKUs", cumpre-se com 2 SKUs num mês parado ou com 1 dia de pico | Usar **e** | PE-502 |
| A11 | A leitura do Sage já existe no `lacatoni_sage` e só vê documentos com `APROVADO` ativo e não anulados. Uma encomenda criada sem essa marca nunca seria confirmada | Reutilizar as queries; a Bridge aprova o documento ou o sync procura-o pela referência. Uma só leitura ativa de cada vez | PE-004, PE-207, PE-213 |
| A12 | Entre a F1 e a F2 a encomenda definitiva teria de ser digitada à mão | Antecipar a exportação Excel (P11) para a F1 | PE-120 |
| A13 | `TT` "04 … XL" não cobre valores reais: `MM`, `LL`, `2X`, `00` (emblemas). O segmento 8–9 nem sempre é malha (`EO` num emblema) | Carregar os catálogos a partir do Sage, não da tabela 3.3 | PE-006, PE-102 |
| A14 | O `arquitetura-producao-lacatoni.md`, de onde vêm o stack "igual ao doc de produção" e os casos E14 e E17, não está neste repositório | Confirmar antes de PE-007 e PE-210 (agora **Q12**) | PE-007, PE-210 |
| A15 | O PE-009 juntava a conta só de leitura (aditiva) com a rotação do `sa`, que pode partir os consumidores atuais em pleno pico | Dividido: PE-009 (leitura), PE-010 (conta COM no ambiente de testes), PE-011 (inventário e rotação, **depois do pico**) | PE-009, PE-010, PE-011 |
| A16 | O PE-001 dizia "Depende de: —", mas só tem o `sa` para ler o Sage | Depende do PE-009; consultas fora de horas | PE-001 |
| A17 | O caminho crítico da v0.1 omitia PE-101, PE-207, PE-210 e PE-121, e o backup só chegava na F2 | Recalculado na secção 1; PE-212 antecipado para antes do piloto | PE-212, secção 1 |
| A18 | PE-005, PE-111, PE-117, PE-120, PE-209, PE-304, PE-311 e PE-404 eram P1 mas bloqueiam tickets P0 | Passam a P0 | os mesmos |
| A19 | Não havia plano para o no-go da API COM | Critérios de no-go escritos **antes** do PE-004; F2' (arquitetura 8.2): Excel + Bridge só de leitura (≈ −20 d: sem PE-204, 205, 206, 211) | PE-004, PE-005 |
| A20 | O gate F3 não prova KI1 a KI3 com 150 emails de avaliação | Gate pelo limite inferior do IC, n por intenção e formato, conjunto adversarial e veto determinístico | PE-002b, PE-309, PE-310, PE-314 |
| A21 | O contrato Bridge↔app só aparecia na PE-202, depois do provider | PE-012 fecha-o no fim da S1 | PE-012, PE-202 |
| A22 | Não havia pipeline de produção, observabilidade, segredos, runbooks nem adoção | PE-124, PE-125 a PE-127, PE-214, PE-215 | os mesmos |

### Decisões em falta

| Questão | Bloqueia | Por omissão, se não houver resposta |
| :--- | :--- | :--- |
| Q1 · Versão do Sage 100c, parceiro Sage e **empresa de testes** (pedido no dia 1; tem dono: Diogo, até a IT responder) | PE-010, PE-004 | Nenhuma: **não se testa escrita na empresa real** |
| Q12 · Onde estão o `arquitetura-producao-lacatoni.md` e o módulo de produção | PE-007, PE-210 | Nenhuma: sem isto o stack "igual ao doc de produção" é uma suposição |
| Q13 · Responsável pelo tratamento e fornecedor do LLM (D16) | PE-313, PE-310 | Nenhuma: **o shadow não arranca** |
| Q14 · Volume de emails fora do pico | PE-001, PE-310 | Medir na S1; o shadow dura até haver n por intenção e formato |
| Q15 · Campo pesquisável para a referência externa e anulação por API | PE-004 | Nenhuma: é resultado do spike (P12) |
| ✅ Q4 · Molde global ou por cliente | PE-102 | **Decidido (2026-12-11): global** (ADR-0002) |
| ✅ Q4 · Artigo repetido mantém o SKU ou ganha `AA` novo | PE-109, PE-114 | **Decidido (2026-12-11): reutiliza o SKU** e o `AA` original (ADR-0002) |
| ✅ Q6 · Onde se mantém a tabela de preços | PE-106 | **Decidido (2026-12-11): na app**, por importação de ficheiro (ADR-0003) |
| Q8 · Modelo comum de CSV | PE-305 | Mapeamento de colunas por cliente |
| ✅ Q10 · Quem aprova SKUs | PE-115 | **Decidido (2026-12-11):** papel `validador_sku`, atribuível na administração (ADR-0004) |
| Nova · C04 numa encomenda já parcialmente expedida ou faturada | PE-206 | Não anular; abrir exceção manual |
| Nova · Os 4 níveis de código (D12) existem como registos no Sage, ou só o SKU? | PE-004, PE-204 | Nenhuma: é resultado do spike |

---

## 4. S1 · Spikes e fundações

### PE-001 · Medir as baselines dos KPIs no pico
`P0` · `M` · Depende de: PE-009 · KPI: KN1, KN2, KN3, KN5, KN7, KN8

**Objetivo:** ter números de "antes" enquanto o processo atual ainda existe.
**Âmbito:** identificar no Sage o tipo de documento da encomenda provisória e do orçamento; contar anulações por mês; medir o tempo dos pedidos de código e das respostas a alterações numa amostra de emails; registar o método.

**Aceitação**
- [ ] Cada KPI listado tem valor, n, período e query ou método repetível, ou a nota "não mensurável, porque…".
- [ ] 12 meses de dados do Sage para KN1; amostra ≥ 30 para KN2, KN7 e KN8, com emails de dezembro e janeiro.
- [ ] Metas relativas da secção 2 substituídas por valores absolutos.
- [ ] Consultas ao Sage **fora de horas** e só com a conta do PE-009; nada corre no servidor de produção durante o pico além de leituras.
- [ ] Volume de emails por dia fora do pico medido (Q14).

### PE-002a · Recolher os emails do golden set
`P0` · `S` · Depende de: — · KPI: KI1, KI2, KI3

**Objetivo:** ter o material em bruto antes de o pico terminar, sem ocupar os comerciais.
**Âmbito:** exportar 200 emails reais (o documento admite 100–200) para um repositório fora do Git; só leitura.

**Aceitação**
- [ ] Guardados fora do Git, com acesso restrito (podem conter nomes de menores, D16); nada se altera nas caixas.
- [ ] Mistura registada por formato (corpo, PDF, CSV), língua (PT-PT, EN) e cliente; threads com citações incluídas.
- [ ] Um segundo lote, do pico, reservado para o shadow (teste virgem).

### PE-002b · Rotular o golden set
`P0` · `L` · Depende de: PE-002a · KPI: KI1, KI2, KI3

**Objetivo:** conjunto de avaliação que decide o gate da F3. **Pede tempo aos comerciais: só depois do pico.**
**Âmbito:** intenção, linhas e personalizações rotuladas; separação entre desenvolvimento e avaliação **por thread, cliente e modelo de CSV** (nunca por email).

**Aceitação**
- [ ] O n necessário é **calculado e registado antes de rotular** (intervalo de Wilson). Ordem de grandeza: ~300 emails para provar KI1 ≥ 95 % se a exatidão real for 98 %; ≥ 60 casos em cada classe rara (aprovação, alteração); ≥ 220 linhas independentes por formato (corpo, PDF). Onde o n não chegar, o KPI reporta o intervalo e não faz gate.
- [ ] Quotas por célula (intenção × formato × língua); casos C01, C02, C03 e C08 em número suficiente. Os que faltem são sintéticos, marcados como tal e reportados à parte.
- [ ] Guia de rotulagem escrito, com política para emails de várias intenções; 30 emails rotulados por duas pessoas com **kappa** ≥ 0,9 na intenção e acordo medido também nas linhas. Sem pré-rótulo do modelo avaliado (viés de ancoragem).
- [ ] **Holdout selado**, usado uma vez por versão (release); o shadow é o teste virgem. O conjunto de avaliação não se usa para ajustar prompts.
- [ ] Um erro lido do holdout passa a caso de regressão permanente no conjunto de desenvolvimento.
### PE-003 · Spike Microsoft Graph
`P0` · `M` · Depende de: — · KPI: KI6

**Âmbito:** registo da aplicação, permissões de **aplicação** limitadas às caixas necessárias, delta query numa caixa, rascunho e envio na mesma thread. O consentimento do administrador M365 e uma caixa de teste pedem-se no dia 1.

**Aceitação**
- [ ] Acesso a uma caixa autorizada e **recusa comprovada** noutra caixa.
- [ ] Delta em ≥ 2 pastas, porque a delta query é por pasta e as regras do Outlook movem mensagens.
- [ ] Enviar por *criar rascunho → enviar*, guardando `internetMessageId` e `conversationId` (o `sendMail` direto não os devolve).
- [ ] P8 respondido: n.º e tipo de caixas, ou quem responde e quando.
- [ ] Restrição por RBAC for Applications / ApplicationAccessPolicy; credencial por certificado com data de expiração registada; envio limitado aos contactos da proposta.

### PE-004 · Spike API COM do Sage 100c
`P0` · `XL` · Depende de: PE-009, PE-010 · KPI: KS2, KS4

**Objetivo:** decidir go/no-go da escrita por API antes de investir na F2.
**Âmbito:** Bridge mínima na **empresa de testes** (PE-010): criar artigo, criar encomenda, **anular encomenda**. Partir em passos de ≤ 5 d (criar, anular/idempotência, concorrência e soak).

**Aceitação**
- [ ] **Critérios de go / no-go escritos antes de começar** (ex.: referência pesquisável, anulação por API, p95 por encomenda, 0 duplicados em 200 execuções), assinados pelo parceiro Sage.
- [ ] Artigo e encomenda criados; a 2.ª execução não cria nada (`doc`); **a anulação** funciona e é idempotente (anular o já anulado não falha).
- [ ] Respostas escritas: (1) que campo guarda a referência externa (proposta + versão, D19) e é **pesquisável** (P12); (2) como fica `APROVADO` e se a leitura atual vê o documento; (3) a ordem das linhas é preservada; (4) níveis de código (D12); (5) preços, descontos e IVA, e os campos que o Sage exige (data de entrega, condições, série); (6) anulação e o que acontece às linhas; (7) concorrência e licenças da API; (8) o que acontece quando uma chamada COM bloqueia e o que fica gravado (alimenta o estado `INCERTO`).
- [ ] 50 encomendas seguidas sem fuga de memória nem bloqueio COM; p95 por encomenda medido.
- [ ] Decisão **go / no-go / F2'** (Excel + Bridge só de leitura) registada como ADR, com a opinião do parceiro Sage.
### PE-005 · Spike importação Excel (fallback P11)
`P0` · `M` · Depende de: PE-010

**Aceitação**
- [ ] Formato de importação documentado com um ficheiro de exemplo aceite na empresa de testes, com ordem de linhas e personalizações.
- [ ] Comportamento conhecido na importação repetida do mesmo ficheiro (cria duplicado ou recusa).
- [ ] A referência proposta + versão cabe num campo importável e pesquisável (D19). É o único caminho da A12 e o fallback do no-go (A19).

### PE-006 · Engenharia reversa dos SKUs do Sage
`P0` · `M` · Depende de: PE-009 · KPI: KN3

**Objetivo:** confirmar a regra 3.3 com dados e obter os catálogos iniciais.

**Aceitação**
- [ ] Todos os artigos classificados: conforme ou não conforme, por categoria e por ano; % de conformidade por segmento.
- [ ] Valores distintos e frequência de `XX`, molde, malha, cor e tamanho exportados para revisão.
- [ ] A3, A13 e "molde global ou por cliente" respondidos com contagens.
- [ ] Anomalias listadas: códigos com ≠ 15 caracteres, cores em ordem trocada, tamanhos ambíguos.

### PE-007 · Fundação do repositório
`P0` · `L` · Depende de: Q12 (A14) · KPI: KP3

**Âmbito:** monólito modular (`comercial`, `catalogo`, `design`, `comunicacao`, `sage`), Postgres com migrations, fila com `SKIP LOCKED`, feature flags, CI, ambientes de desenvolvimento e staging.

**Aceitação**
- [ ] Um teste de arquitetura falha se um módulo importar o interior de outro, se houver um **ciclo** entre módulos ou uma FK entre módulos que não esteja declarada (grafo acíclico da arquitetura, secção 4); a comunicação entre módulos faz-se por eventos de domínio.
- [ ] CI com lint, tipos, testes e migrations numa base vazia em ≤ 10 min.
- [ ] Fila: 2 workers e 1 000 jobs, nenhum executado duas vezes com sucesso; um job abandonado volta à fila.
- [ ] Segredos fora do código e verificação de segredos no CI.
- [ ] Cobertura ≥ 80 % e ≥ 95 % de ramos nas funções críticas (KP3); análise de CVEs das dependências; esqueleto de testes E2E (Playwright) no CI.
- [ ] Os dados de teste são sintéticos ou anonimizados; nenhum dado real de clientes no Git. A definição de pronto não se aplica a código descartável dos spikes (PE-003 a PE-006), que se reescreve em TDD antes de entrar na base.

### PE-008 · Autenticação, papéis e auditoria
`P0` · `L` · Depende de: PE-007 · KPI: KP4

**Âmbito:** papéis comercial, design, validador_sku, planeamento e administração; registo de auditoria só de acréscimo.

**Aceitação**
- [ ] Matriz papel × ação testada, incluindo as recusas.
- [ ] A auditoria não pode ser alterada nem apagada pela conta da aplicação.
- [ ] Decisão de versão sem utilizador é recusada pela base de dados (KP4).
- [ ] Método de login decidido (SSO/MFA); **propriedade do objeto**: um comercial não vê propostas de outro nem caixas PESSOAL de terceiros (teste de IDOR).
- [ ] Segregação de funções: o `validador_sku` não pode ser quem aprovou a versão; o preço editável tem teto, e acima dele exige aprovação.

### PE-009 · Conta Sage só de leitura
> **Decisão de 2026-12-16: não se faz.** A leitura usa `SAGE_CONN_STR` e a conta que o `sage_con` e o `lacatoni_sage` já usam; ver [runbook](runbooks/PE-009-PE-010-PE-011-sage.md). Onde outros tickets pedem "a conta do PE-009", leia-se esta ligação.

`P0` · `S` · Depende de: informática · **Segurança**

**Contexto:** o `sage_con` liga-se com a conta `sa` e a palavra-passe está em claro em `db.py` e `test.py`. Este ticket é **aditivo** (cria uma conta nova) e por isso seguro no pico. A rotação do `sa` é o PE-011.

**Aceitação**
- [ ] Conta SQL dedicada, só `SELECT`, nas tabelas necessárias; escrita recusada em teste.
- [ ] Ligação por variável de ambiente ou cofre; nada de palavras-passe novas em ficheiros.
- [ ] Os novos tickets que leem o Sage (PE-001, PE-006, PE-207) usam esta conta, e não o `sa`.
### PE-010 · Ambiente de testes do Sage 100c
`P0` · `M` · Depende de: Q1 · KPI: KS2

**Objetivo:** ter onde testar a escrita COM sem tocar na empresa real (P13).
**Âmbito:** máquina separada da de produção, empresa de testes com cópia anonimizada, licença da API COM, regras de rede (só ligações de saída), parceiro Sage contactado; conta própria para a API COM, distinta da de leitura.

**Aceitação**
- [ ] A empresa de testes existe, está isolada da de produção, e uma escrita nela não é visível na real.
- [ ] Conta de serviço da Bridge e conta COM criadas com permissões mínimas, e provado que a de leitura não escreve.
- [ ] Parceiro Sage identificado, com contacto e disponibilidade para a decisão do PE-004.

### PE-011 · Inventário e rotação do `sa`
`P1` · `M` · Depende de: PE-009, fim do pico (janela acordada com a informática) · **Segurança**

**Contexto:** rodar o `sa` pode partir os consumidores atuais. **Não se faz durante o pico (dez–jan).**

**Aceitação**
- [ ] Inventário dos consumidores do `sa` (`lacatoni_sage`, `sage_con` e os que forem descobertos), com dono e plano de migração para contas próprias.
- [ ] Rotação feita numa janela acordada, com rollback preparado e ensaiado.
- [ ] A palavra-passe antiga considera-se **comprometida**: removida dos ficheiros **e do histórico do Git**.

### PE-012 · Contrato Bridge ↔ app
`P0` · `M` · Depende de: PE-004 · KPI: KS3, KS4

**Objetivo:** fechar o contrato antes de se desenvolver a Bridge e a app em paralelo (arquitetura 4.4).
**Âmbito:** OpenAPI e JSON Schema em `contracts/`, com as respostas da PE-004.

**Aceitação**
- [ ] Endpoints de lease, renovação, resultado (com `lease_token`), leituras e heartbeat; payload por comando com os campos que o Sage exige.
- [ ] Taxonomia de erros (transitório, definitivo, resultado desconhecido) e o que cada um provoca; regras de lease e de elegibilidade (`CRIAR_ENCOMENDA` só depois dos artigos).
- [ ] Assinatura do comando, anti-replay e versão do contrato; a Bridge recusa um contrato que não conhece.
- [ ] Fixtures partilhadas e testes de contrato a correr em Python e C# no CI.

---

## 5. F1 · Propostas

### PE-101 · Clientes e contactos
`P0` · `M` · Depende de: PE-007, PE-009 · KPI: KI7

**Aceitação**
- [ ] Importação idempotente dos clientes do Sage; um cliente ausente fica inativo, nunca apagado.
- [ ] `contacto_cliente` com papel e "pode aprovar" (C18); domínio de email para sugestão (C05).
- [ ] Cliente sem código Sage pode ter proposta, mas aparece assinalado e bloqueia o registo (A7).

### PE-102 · Catálogos de codificação
`P0` · `M` · Depende de: PE-006, PE-007 · KPI: KN3

**Aceitação**
- [ ] `molde`, `malha` (com `processo_padrao`), `cor`, `tamanho` (com ordem) e prefixo `XX` carregados a partir de PE-006 e revistos por uma pessoa.
- [ ] Códigos com comprimento fixo e únicos, garantidos na base de dados; valores usados não podem ser apagados, só desativados.
- [ ] ≥ 95 % dos artigos PACAB conformes e ativos decompõem-se nos catálogos (`prop.`).
- [ ] `CO` classifica como produto de Corte por `malha.processo_padrao`, igual à regra atual em 100 % dos artigos PACAB.
- [ ] `XX` tratado como catálogo próprio até a PE-006 confirmar (A3); tamanhos como `MM`, `LL`, `2X` e `00` cobertos (A13).

### PE-103 · Modelo de proposta, versão, linha e personalização
`P0` · `L` · Depende de: PE-007, PE-101 · KPI: KN1, KN5

**Âmbito:** **todas** as tabelas da 3.5 do módulo comercial, incluindo `personalizacao`, `proposta_sage_doc`, `linha_sku` e `evento` (A5, A6); numeração `LAC-P-AAAA-NNNN`.

**Aceitação**
- [ ] Um trigger recusa alterar linhas, personalizações, preços e maquetes de uma versão a partir de `pendente`; só os campos de estado mudam.
- [ ] Linha com SKU **ou** pedido de artigo novo, nunca ambos nem nenhum (constraint).
- [ ] 50 criações concorrentes geram números únicos.
- [ ] `tipo` é derivado (A8).
- [ ] `UNIQUE(proposta_id, n)`; no máximo uma versão `pendente` e uma `aprovada` por proposta; `CHECK` que liga `decidida_por` aos estados de decisão; FK circular `DEFERRABLE`; enums ou `CHECK` nos estados.
- [ ] O trigger de imutabilidade cobre também as linhas filhas, `INSERT`, `DELETE` e `TRUNCATE`, e a app não é dona das tabelas imutáveis; o SKU de um pedido novo liga-se por `linha_sku`, fora do trigger.
- [ ] Emite o evento de cada mudança na mesma transação (PE-118).

### PE-104 · Máquina de estados da versão e da proposta
`P0` · `M` · Depende de: PE-103, PE-008 · KPI: KP4, KN7

**Aceitação**
- [ ] Tabela de transições única (arquitetura 3.2); toda a combinação não prevista é recusada (teste exaustivo). O C04 parte de `registada`, `a_registar_sage`, `erro_sage` e `em_producao`; versão `substituida` quando a N+1 é aprovada.
- [ ] Política dos comandos em voo: `PENDENTE` cancelam-se, `EXECUTANDO` e `INCERTO` esperam pelo resultado.
- [ ] Cada transição emite o seu evento na mesma transação (PE-118).
- [ ] No máximo uma versão `pendente` por proposta; aprovar uma versão substituída abre exceção (C01).
- [ ] Estado da proposta calculado num só sítio; inclui `cancelada` com motivo (A4).
- [ ] No C04, a versão aprovada só é substituída quando N+1 for aprovada (A9).
- [ ] Duas decisões simultâneas sobre a mesma versão: uma ganha, a outra recebe conflito.

### PE-105 · Diff entre versões
`P0` · `M` · Depende de: PE-103 · KPI: KN8

**Aceitação**
- [ ] Linhas acrescentadas, removidas e alteradas (quantidade, tamanho, cor, preço, personalização, maquete) por `linha_key`.
- [ ] Propriedade testada: `aplicar(diff(N, N+1), N) = N+1`.
- [ ] Reordenar linhas não gera diferenças de conteúdo.
- [ ] 500 linhas em ≤ 300 ms no servidor.
- [ ] Visualização do diff na interface (acrescentadas, removidas, alteradas), usada nos PE-107 e PE-113.

### PE-106 · Tabela de preços
`P0` · `M` · Depende de: PE-102, Q6 · KPI: KN5

**Aceitação**
- [ ] Importação com pré-visualização, erros por linha e tudo ou nada.
- [ ] Vigências sem sobreposição para a mesma chave; escalão escolhido pela quantidade.
- [ ] Preço sugerido na linha; a edição manual guarda o autor e o preço de tabela original.
- [ ] Alterar a tabela não muda versões já enviadas.

### PE-107 · Editor de proposta
`P0` · `XL` · Depende de: PE-103, PE-104, PE-106, PE-109 · KPI: KN8

**Aceitação**
- [ ] Criar a v1 e derivar N+1 de N; grelha cor × tamanho, totais e personalizações.
- [ ] Um comercial cria uma proposta de 10 linhas em ≤ 5 min, medido com ≥ 2 comerciais.
- [ ] Edição simultânea detetada; nenhuma alteração é perdida em silêncio.
- [ ] Diff entre N e N+1 visível no editor.

### PE-108 · Pipeline comercial
`P1` · `M` · Depende de: PE-104 · KPI: KN6, KN7

**Aceitação**
- [ ] Cada proposta ativa mostra estado, de quem se está à espera e há quantas horas úteis.
- [ ] Filtros por comercial, cliente e estado; paginação no servidor; 2 000 propostas em ≤ 1 s (p95).
- [ ] Realce por tempo de espera, com limiares configuráveis por estado.

### PE-109 · Pesquisa de artigo e pedido de artigo novo
`P0` · `M` · Depende de: PE-102, Q4 · KPI: KN3

**Aceitação**
- [ ] Um pedido de artigo novo exige uma pesquisa registada e, havendo candidatos, o motivo de não reutilizar (C13).
- [ ] Pesquisa por molde, malha, cor, cliente e texto em ≤ 500 ms (p95).
- [ ] O rascunho não ganha SKU antes da aprovação.

### PE-110 · Tarefas de Design e maquetes
`P0` · `L` · Depende de: PE-103, PE-111 · KPI: KN7

**Aceitação**
- [ ] Tarefa com briefing, anexos, prazo e responsável; pedido de alteração cria nova versão da maquete (C10).
- [ ] A versão da proposta aponta para uma maquete concreta, que não muda depois do envio.
- [ ] Não é possível enviar uma versão com artigo novo sem maquete vigente.
- [ ] O tempo em `aguarda_design` é medido por tarefa.

### PE-111 · Object storage
`P0` · `S` · Depende de: PE-007

**Aceitação**
- [ ] Armazenamento na UE, sem acesso público; URLs temporários só depois de verificar permissões.
- [ ] Hash e tipo verificados no carregamento; um original nunca é sobrescrito.
- [ ] Descarga sempre como `attachment`; limites de tamanho; análise antes de abrir (C21).

### PE-112 · PDF da versão e envio ao cliente
`P0` · `XL` · Depende de: PE-003, PE-104, PE-110, PE-116, PE-117 · KPI: KN8, KI7

**Aceitação**
- [ ] O PDF guardado é exatamente o enviado (hash), com as maquetes e o token `LAC-P-…` no assunto.
- [ ] A versão só passa a `pendente` com o envio confirmado; repetir após falha não envia dois emails.
- [ ] O email fica na thread e nos "Enviados" do comercial.
- [ ] Pré-visualização e confirmação humana antes de cada envio.
- [ ] Grava na versão o `email_envio_id` (`internetMessageId`) e `enviada_por`; sem isto o C01 não se resolve. Partir em: geração do PDF; envio idempotente por Graph.
- [ ] Emite o evento do envio na mesma transação (PE-118).

### PE-113 · Registo da resposta do cliente
`P0` · `M` · Depende de: PE-104, PE-105 · KPI: KN1, KP4

**Objetivo:** trabalhar sem LLM na F1 e como recurso permanente.

**Aceitação**
- [ ] Aprovação, pedido de alteração ou dúvida sempre ligados a uma versão e à evidência (email ou nota).
- [ ] Percursos C01, C02 e C03 com testes ponta a ponta; **nenhum** resulta em aprovação parcial.
- [ ] A versão-alvo resolve-se por `In-Reply-To`/`References` contra o email de envio da versão (C01); sem resolução, exceção. Guarda `decidida_por` e a evidência.
- [ ] A versão com diff visível para quem decide (PE-105).
- [ ] Aprovação por contacto sem "pode aprovar" exige justificação.

### PE-114 · Gerador de SKU
`P0` · `L` · Depende de: PE-102, PE-103, PE-122, Q4 · KPI: KN2, KN3, KP3

**Aceitação**
- [ ] Função pura: versão aprovada + catálogos + códigos existentes → níveis em falta, de cima para baixo, ou lista de erros.
- [ ] Testes de propriedades (≥ 10 000 casos): 15 caracteres, segmentos no catálogo, unicidade, determinismo, e **apenas** as combinações cor × tamanho da versão.
- [ ] `AA` vem da data de aprovação, com teste dez → jan (C14) e fuso de Lisboa.
- [ ] Reproduz ≥ 99 % dos SKUs conformes do Sage a partir dos seus segmentos; as exceções ficam explicadas.
- [ ] **Mesmos componentes → reutiliza o SKU; código igual com atributos diferentes → exceção**; nunca sobrescreve nem inventa sufixo (C11, C13).
- [ ] Unicidade na base de dados: `UNIQUE(codigo)` por nível, `UNIQUE(artigo_pai_id, malha_id)`, `UNIQUE(artigo_cor_id, tamanho_id)`, `CHECK(length(codigo)=15)`; níveis em falta com `INSERT … ON CONFLICT (codigo) DO NOTHING`; duas propostas concorrentes que partilhem o pai não colidem.
- [ ] O `AA` grava-se na aprovação e nunca se recalcula (um C04 em janeiro reutiliza os SKUs `26…`).
- [ ] Com a Bridge offline: estado "verificação pendente", sem enfileirar nada.

### PE-115 · Guardrail de aprovação de SKUs
`P0` · `M` · Depende de: PE-114, PE-008, Q10 · KPI: KN2, KN4

**Aceitação**
- [ ] Flag `sku.aprovacao_humana` ativa por omissão; a alteração é auditada.
- [ ] Aprovar, corrigir (com motivo e tipo de erro) ou rejeitar, por lote; regista `validado_por`.
- [ ] KN4 calculado automaticamente, com a data em que o critério se cumpre.
- [ ] Segregação de funções: quem valida SKUs não aprovou a versão; desligar a flag exige duas pessoas.

### PE-116 · Validação de personalizações
`P0` · `M` · Depende de: PE-103 · KPI: KI5

**Aceitação**
- [ ] Nomes e números comparados com as quantidades por tamanho; divergências linha a linha.
- [ ] Uma divergência não impede gravar, mas impede enviar (C09); só se levanta corrigindo.
- [ ] Números duplicados na mesma equipa dão aviso, não bloqueio.

### PE-117 · Canais de mensagens (cliente e interno) e notificações
`P0` · `L` · Depende de: PE-007, PE-003 · KPI: KN7

**Aceitação**
- [ ] Portas `CanalCliente` (ingestão e envio ao cliente via Graph) e `CanalInterno` (notificações entre equipas, D9), com adaptador de email; um teste de contrato corre contra o adaptador real e um falso. Os detalhes do Graph ficam só no adaptador.
- [ ] Maquete pedida, maquete entregue, SKUs por validar e exceção Sage: uma notificação por evento, sem duplicados após retry.
- [ ] Falha do canal não bloqueia a transição de estado.

### PE-118 · Instrumentação e painel de KPIs
`P0` · `L` · Depende de: PE-104, PE-119, PE-009 · KPI: todos

**Aceitação**
- [ ] Tabela `evento` imutável (`REVOKE UPDATE, DELETE`): `tipo`, chave de idempotência, proposta, versão, `comando_id`, de → para, autor, `ocorrido_em` distinto de `registado_em`; gravados **na mesma transação do facto**. Cada ticket que muda estado (PE-104, 110, 112, 115, 201…) emite o seu evento, e isso é critério de aceitação dele.
- [ ] Cada KPI da secção 2.2 tem query versionada e teste com dados fixos de resultado conhecido; os das secções 2.3 e 2.4 juntam-se ao painel nos tickets que os produzem.
- [ ] KN1, KN5 e KN6 usam, até à PE-207, uma leitura diária do Sage com a conta só de leitura.
- [ ] O painel mostra valor, n, baseline, meta e janela, e assinala amostra insuficiente.

### PE-119 · Calendário útil
`P0` · `S` · Depende de: PE-007 · KPI: KN2, KN7, KN8

**Aceitação**
- [ ] Horas úteis com feriados nacionais e municipal; testes de fronteira (fim de semana, feriado, mudança da hora).

### PE-120 · Exportação Excel para o Sage (importação manual)
`P0` · `M` · Depende de: PE-005, PE-115 · KPI: KS1, KN5

**Objetivo:** evitar dupla digitação até à F2 e servir de fallback depois (A12).

**Aceitação**
- [ ] Um clique gera artigos e encomenda da versão aprovada, aceites sem edição na empresa de testes.
- [ ] Segunda exportação exige confirmação e fica auditada; o ficheiro leva a referência proposta + versão.
- [ ] Bloqueada se já houver comando da Bridge ativo ou confirmado para a mesma versão.

### PE-121 · Piloto F1
`P0` · `M` · Depende de: todos os `P0` da F1 · KPI: KN1, KN2, KN3, KN6

**Âmbito:** 5 clientes e ≥ 2 comerciais (`prop.`), durante 4 semanas.

**Aceitação**
- [ ] ≥ 1 proposta real completa sem anulações no Sage (`doc`); objetivo de 20 propostas.
- [ ] KN6 ≥ 80 % no piloto, medido sobre o âmbito ativo definido como dado, com ≥ 20 encomendas (senão o gate é qualitativo, e fica registado); KN3 = 0; relatório KPI vs. baseline com decisão de avançar.
- [ ] Pipeline de produção em uso (PE-125 a PE-127), backup restaurado (PE-212) e auditoria de prontidão feita (PE-215) **antes** de arrancar com dados reais.
- [ ] Cada comercial do piloto passou pela formação (PE-124).
- [ ] Todos os contornos fora da app registados com a causa.

### PE-122 · Sincronização contínua de artigos e clientes do Sage
`P0` · `M` · Depende de: PE-006, PE-007, PE-009 · KPI: KN3

**Objetivo:** a app conhecer sempre os códigos que já existem no Sage (C11), e não só os da carga inicial.

**Aceitação**
- [ ] Leitura periódica só de leitura (conta do PE-009) de artigos e clientes; idempotente; um cliente ou artigo ausente fica inativo, nunca apagado.
- [ ] Atraso ≤ 15 min entre uma criação no Sage e a app a vê-la; diferenças entre a app e o Sage assinaladas.
- [ ] O PE-114 usa estes dados para distinguir reutilização de colisão.

### PE-123 · Manutenção de catálogos
`P1` · `M` · Depende de: PE-102, PE-008 · KPI: KN2

**Objetivo:** o ADR-13 prevê catálogos a manter; falta a interface e o processo.

**Aceitação**
- [ ] Criar, editar e desativar moldes, malhas (com `processo_padrao`), cores, tamanhos e prefixos `XX`, por quem tem o papel certo; valores usados só se desativam.
- [ ] Alteração auditada; o catálogo novo só afeta SKUs futuros.
- [ ] A consequência para a produção (`malha.processo_padrao` substitui a regra "`CO` = corte") tem ticket no módulo de produção, dependente da Q12.

### PE-124 · Adoção, formação e migração das propostas em curso
`P0` · `M` · Depende de: PE-107, PE-113 · KPI: KN6

**Objetivo:** os comerciais passam mesmo a trabalhar na app (risco "comerciais fora da app").

**Aceitação**
- [ ] Lista das propostas em curso no arranque do piloto, cada uma importada como v1 ou deixada de fora com motivo.
- [ ] Formação e guia curto; canal de dúvidas e dono do suporte durante o piloto.
- [ ] Uso medido (propostas criadas na app ÷ pedidos recebidos) e semanalmente revisto.

### PE-125 · Ambientes, entrega contínua e rollback
`P0` · `L` · Depende de: PE-007 · **Operação**

**Objetivo:** o piloto corre com dados reais; precisa de ambiente de produção e de uma forma segura de lá chegar.

**Aceitação**
- [ ] Ambientes dev, staging e produção; CD com *health checks* e rollback ensaiado.
- [ ] Migrations em *expand/contract* (a base é partilhada com a produção), testadas numa cópia.
- [ ] Nenhum deploy nem migration na base de produção durante o pico sem janela acordada.

### PE-126 · Observabilidade e alertas
`P0` · `M` · Depende de: PE-125 · **Operação**

**Aceitação**
- [ ] Logs estruturados sem dados pessoais, métricas e traces; *uptime* medido de fora.
- [ ] Alertas para erros da aplicação, fila parada, falha de ingestão e expiração de credenciais (por exemplo, a do Graph).
- [ ] Um dono de plantão definido (PE-214).

### PE-127 · Segredos e cofre
`P0` · `S` · Depende de: PE-007 · **Segurança**

**Aceitação**
- [ ] Cofre na UE com rotação e auditoria; a chave que assina os comandos (D20) **não** está na app.
- [ ] Nenhum segredo em Git; um segredo que lá esteve considera-se comprometido.
- [ ] Rotação de um segredo ensaiada sem downtime.

---

## 6. F2 · Sage 100c

### PE-201 · Outbox `sage_comando`
`P0` · `L` · Depende de: PE-004 (go), PE-012, PE-104, PE-115, PE-122 · KPI: KS2, KS4

**Aceitação**
- [ ] Comandos criados na transação que leva a `a_registar_sage` (A1); falha na transação = nenhum comando.
- [ ] `idempotency_key` única = proposta + versão + tipo + código; `seq` e `depende_de` explícitos (pai → malha → cor → SKU → encomenda); `payload_hash` e assinatura do comando (D20).
- [ ] Estados `PENDENTE`, `LEASED`, `EXECUTANDO`, `INCERTO`, `CONFIRMADO`, `FALHADO`, `CANCELADO` e `lease_token`; índice parcial para o lease.
- [ ] **Um só escritor global (D22):** a query de lease exclui comandos cujos predecessores não estão `CONFIRMADO`; `UNIQUE` parcial no `CRIAR_ARTIGO` impede dois comandos do mesmo código.
- [ ] Cliente sem código Sage impede o enfileiramento, com mensagem clara (A7).

### PE-202 · API da Bridge
`P0` · `L` · Depende de: PE-201, PE-012 · KPI: KS3, KS5

**Aceitação**
- [ ] Endpoints de lease, renovação, resultado, leituras e heartbeat, conforme o contrato da PE-012, com testes de contrato em Python e C#.
- [ ] Token por dispositivo de curta duração, com mTLS, revogável, rodável, guardado com hash e limitado aos endpoints da Bridge; a app trata as leituras como não confiáveis até reconciliar.
- [ ] Dois pedidos de lease simultâneos nunca recebem o mesmo comando.
- [ ] **Fencing:** os resultados só se aceitam com o `lease_token` atual (`UPDATE … WHERE lease_token = $2`). Um `CONFIRMADO` tardio com a referência certa é conciliado; um `FALHADO` tardio de um lease antigo é rejeitado.
- [ ] Um lease que expire em `EXECUTANDO` passa a `INCERTO`, que só avança depois de uma leitura por referência.

### PE-203 · Sage Bridge: serviço Windows
`P0` · `XL` · Depende de: PE-004, PE-202 · KPI: KS5

**Aceitação**
- [ ] Só ligações HTTPS de saída, sem portas à escuta; arranca com o servidor sem sessão iniciada; instância única (mutex).
- [ ] Regista `EXECUTANDO` **antes** de cada chamada COM e renova o lease durante a chamada (TTL maior que o timeout do COM). Partir em: serviço; empacotamento e *soak* de 72 h.
- [ ] Polling de 15–30 s com jitter; sem estado local obrigatório; credenciais protegidas no servidor.
- [ ] ≤ 100 MB de RAM estável em 72 h (a arquitetura estima ~50 MB).
- [ ] Instalação e atualização documentadas; reinstalação do zero ≤ 30 min.

### PE-204 · Handler `CRIAR_ARTIGO`
`P0` · `M` · Depende de: PE-203 · KPI: KN3, KS2

**Aceitação**
- [ ] Verifica antes de criar; existente e igual → `CONFIRMADO`; existente e diferente → exceção, sem escrever.
- [ ] "Igual" definido campo a campo e testado.
- [ ] Executado 2× e interrompido após a criação: 1 registo.
- [ ] Depois de um resultado `INCERTO`, lê pela referência antes de qualquer repetição.

### PE-205 · Handler `CRIAR_ENCOMENDA`
`P0` · `XL` · Depende de: PE-204 · KPI: KS2, KS7, KN5

**Aceitação**
- [ ] Referência proposta + versão no campo definido em PE-004; pesquisa ignora anulados (A2).
- [ ] Linhas, quantidades, preços e ordem iguais à versão aprovada; personalizações logo a seguir às peças (A5).
- [ ] O documento fica visível à leitura (A11); total conferido antes de `CONFIRMADO`.
- [ ] Timeout ambíguo do COM: o comando fica `INCERTO` e a repetição só acontece depois de ler pela referência; encontra o documento e não cria outro.
- [ ] Preenche os campos que o Sage exige (data de entrega, condições, descontos, IVA, série) conforme o contrato.

### PE-206 · `ANULAR_ENCOMENDA` e recriação (C04)
`P1` · `XL` · Depende de: PE-205, PE-207, PE-210 · KPI: KS2, KN1

**Nota:** o C04 é uma exceção e **sai do gate do cutover** (arquitetura 8.2): até este ticket existir, a anulação faz-se à mão.

**Aceitação**
- [ ] **Cria** o documento novo (`proposta/N+1`) e **só depois anula** o antigo, com o `ref_sage` explícito no payload e `depende_de` o passo anterior (D19); a anulação é idempotente (já anulada = `CONFIRMADO`).
- [ ] Falha definitiva na criação: a antiga mantém-se e abre-se uma exceção; falha entre os dois passos retoma sem intervenção e sem duplicar.
- [ ] Anular uma encomenda já no Sage exige dupla confirmação (C20).
- [ ] Na janela em que existem dois documentos ativos, a reconciliação (KS2) não os trata como duplicado e a produção **não** trata a encomenda como cancelada.
- [ ] `proposta_sage_doc` guarda todos os documentos e o motivo.
- [ ] Encomenda parcialmente expedida ou faturada → exceção manual, sem anular.

### PE-207 · Leitura do Sage e confirmação
`P0` · `XL` · Depende de: PE-009, PE-203 · KPI: KS3, KS7

**Âmbito:** levar para a Bridge a leitura que o `lacatoni_sage` já faz (identidade de linha por ano, tipo, série, documento e `NUMLINHA`; anuladas), com confirmação.

**Aceitação**
- [ ] Mesmos dados que a leitura atual: 0 diferenças não explicadas em 5 dias de comparação.
- [ ] Encomenda visível → proposta `registada`, com `ref_sage`; leitura vazia ou falhada nunca fecha nem anula nada.
- [ ] Reconciliação **bidirecional** versão aprovada ↔ Sage: incremental de 15 em 15 min e completa por dia, sem correção automática; alimenta KS2 e KS7. Encomendas no Sage sem proposta na app (por exemplo, após um restauro) são assinaladas.
- [ ] Lê também o estado de expedição e faturação (necessário ao PE-206); o heartbeat cobre a leitura.

### PE-208 · Erros, dead-letter e reprocessamento
`P0` · `M` · Depende de: PE-203 · KPI: KS4

**Aceitação**
- [ ] Erros transitórios: backoff exponencial com jitter e limite de tentativas; erros definitivos: dead-letter sem retry.
- [ ] Circuit breaker abre com o Sage em baixo, sem gastar tentativas, e fecha sozinho na recuperação.
- [ ] Dead-letter na app com causa legível e "reprocessar" auditado.

### PE-209 · Heartbeat, métricas e alertas
`P0` · `M` · Depende de: PE-202, PE-117 · KPI: KS5, KS6

**Aceitação**
- [ ] Sem heartbeat 5 min → alerta único entregue até ao minuto 6; recuperação também notificada.
- [ ] Alertas para dead-letter, comando há mais de 30 min em fila e divergência KS7.
- [ ] Em 2 semanas, ≤ 1 alerta falso por semana.

### PE-210 · Ligação à produção
`P0` · `XL` · Depende de: PE-207, Q12 (A14), módulo de produção · KPI: KN6

**Aceitação**
- [ ] `registada` cria uma e só uma encomenda de produção, ligada à **proposta** (ADR-21), como `importada` ou `em_espera` (C19).
- [ ] Recriação no Sage (C04) gera um delta, nunca uma encomenda nova. Partir em: registo 1:1; delta do C04.
- [ ] Encomendas sem proposta (`WEB`, `EIP`, antigas) continuam a entrar como hoje.

### PE-211 · Testes de falha da saga
`P0` · `L` · Depende de: PE-205, PE-208 (e PE-206, quando existir) · KPI: KS2

**Aceitação**
- [ ] Matriz automatizada: matar a Bridge antes e depois de cada chamada, rede cortada, resposta perdida, **lease expirado com a chamada ainda a executar**, Sage reiniciado, duas Bridges ligadas, e base restaurada a um ponto anterior.
- [ ] ≥ 200 execuções com falhas aleatórias na empresa de testes: **0 duplicados e 0 comandos perdidos**.

### PE-212 · Backup e restauro
`P0` · `L` · Depende de: PE-007, PE-125 · KPI: KP1, KP2

**Nota:** **antecipado para antes do PE-121** (piloto com dados reais). A parte "a Bridge concilia" só se fecha com o PE-207.

**Aceitação**
- [ ] PITR ativo; restauro cronometrado em ambiente limpo: perda ≤ 5 min, recuperação ≤ 4 h.
- [ ] O backup inclui o object storage (MIME, anexos, maquetes).
- [ ] Depois de restaurar para um ponto anterior, a reconciliação é **bidirecional** (encomendas órfãs no Sage são assinaladas) e a Bridge não cria duplicados; o runbook repõe a sequência `LAC-P-AAAA-NNNN` com margem (ou o token leva sufixo aleatório) para não reutilizar tokens já enviados.
- [ ] Runbook executado por alguém que não o escreveu.

### PE-213 · Cutover e desligar a leitura antiga
`P0` · `M` · Depende de: todos os `P0` da F2, PE-121 · KPI: KS1, KS2, KS7

**Aceitação**
- [ ] Paralelo de 5 dias úteis; depois **uma só** leitura ativa (a antiga fica desligada, com rollback documentado).
- [ ] 2 semanas com KS1 = 0 e KS2 = 0 (`doc`).
- [ ] Exportação Excel (PE-120) mantida como fallback e ensaiada uma vez (é a importação manual, distinta da leitura antiga que se desliga).
- [ ] Rollback do cutover com gatilhos definidos e ensaiado antes; auditoria de prontidão (PE-215) repetida antes do cutover.
- [ ] KN6 ≥ 95 % e KS7 sem divergências por resolver há mais de 1 dia útil.

### PE-214 · Runbooks, dono e plantão
`P0` · `M` · Depende de: PE-126, PE-208 · **Operação**

**Aceitação**
- [ ] Runbooks para dead-letter, Bridge parada, credencial do Graph expirada, fornecedor do LLM em baixo e restauro.
- [ ] Dono e plantão definidos, com um contacto na informática; cada runbook executado por alguém que não o escreveu.

### PE-215 · Auditoria de prontidão e testes de carga
`P0` · `M` · Depende de: PE-125, PE-126 · **Operação**

**Objetivo:** uma passagem do tipo *production-audit* antes do piloto (PE-121) e outra antes do cutover (PE-213).

**Aceitação**
- [ ] Relatório com o que quebra em produção (segredos, migrations, health checks, rollback, limites), cada achado com dono e prazo.
- [ ] Testes de carga: 2 000 emails/dia (10×) na ingestão e 2 000 propostas no pipeline, com os limites medidos.

### PE-216 · Segurança da Bridge
`P0` · `L` · Depende de: PE-012, PE-127 · **Segurança**

**Aceitação**
- [ ] A Bridge só executa comandos com assinatura válida (chave fora da app), dentro da allowlist e do schema, com tetos por hora (por exemplo, anulações) e alerta de comando anómalo.
- [ ] Teste: um token roubado ou uma BD comprometida **não** conseguem enfileirar uma anulação que a Bridge execute.
- [ ] Serviço Windows com conta gerida (gMSA), nunca `LocalSystem`, com permissões COM mínimas e SQL só de leitura; binários assinados e dependências auditadas.

---

## 7. F3 · LLM em shadow

### PE-301 · Ingestão de N caixas
`P0` · `XL` · Depende de: PE-003, PE-007, PE-111 · KPI: KI6, KI9

**Aceitação**
- [ ] Um cursor por caixa **e pasta**; acrescentar uma caixa é só configuração; um só job ativo por caixa e o cursor só avança depois do commit.
- [ ] MIME original imutável; `internetMessageId` único entre caixas (C15).
- [ ] Cursor expirado → ressincronização sem perdas nem duplicados.
- [ ] Carga de 2 000 emails/dia (10×) com p95 ≤ 2 min; uma caixa em erro não atrasa as outras.

### PE-302 · Correlação mensagem → proposta
`P0` · `M` · Depende de: PE-301, PE-101, PE-112 · KPI: KI7

**Aceitação**
- [ ] Ordem: `In-Reply-To`/`References` → token → thread. O remetente sozinho só **sugere**, nunca associa.
- [ ] A associação automática nunca sobrescreve a humana (`UPDATE … WHERE proposta_id IS NULL`, `associacao_origem`); duas mensagens da mesma thread em paralelo não criam duas propostas.
- [ ] Uma sugestão de aprovação só se gera com remetente autenticado (PE-315).
- [ ] Token de um remetente que não é contacto do cliente → triagem.
- [ ] KI7 medido no golden set: ≥ 90 % certo, ≤ 0,5 % errado.

### PE-303 · Triagem
`P0` · `M` · Depende de: PE-302 · KPI: KI7

**Aceitação**
- [ ] Criar proposta, associar ou descartar com motivo; sugestão de cliente pelo domínio e histórico (C05).
- [ ] Corrigir uma associação move a mensagem e regista o erro para KI7.

### PE-304 · Pré-filtro por regras
`P0` · `S` · Depende de: PE-301 · KPI: KI8, KI9

**Aceitação**
- [ ] Newsletters e respostas automáticas não chamam o LLM e continuam visíveis e recuperáveis.
- [ ] **0** emails comerciais do golden set filtrados por engano.

### PE-305 · Extrator CSV
`P0` · `M` · Depende de: PE-102, Q8 · KPI: KI2

**Aceitação**
- [ ] 100 % de linhas exatas no golden set CSV (`doc`), sem LLM quando o cabeçalho é reconhecido (C06).
- [ ] Separadores, codificações e decimais PT tratados; linha inválida é mostrada, nunca ignorada.
- [ ] Mapeamento de colunas por cliente guardado após a primeira confirmação.

### PE-306 · Extrator PDF
`P0` · `M` · Depende de: PE-111 · KPI: KI2

**Aceitação**
- [ ] Texto e tabelas com pdfplumber; PDF sem texto útil → revisão manual (C07).
- [ ] Limites de tamanho, páginas e tempo; ficheiro corrompido ou protegido não pára o worker.
- [ ] Análise antes de abrir, parsing em processo isolado e **sem credenciais**, anti zip-bomb, só texto visível (C21).
- [ ] Os números vêm do extrator (`extract_tables`); o LLM só mapeia colunas.

### PE-307 · Porta `InterpretadorMensagens` e contrato de saída
`P0` · `L` · Depende de: PE-007, PE-105 · KPI: KI1, KI2, KI8

**Aceitação**
- [ ] Contrato Pydantic → JSON Schema com intenção, confiança, operações por `linha_key`, personalizações e rascunho; saída inválida → "sem sugestão".
- [ ] Interpreta contra a versão vigente e guarda a `versao_base_id`, o modelo (snapshot fixo) e a versão do prompt; à aceitação recusa se a versão-base já não é a vigente (C16).
- [ ] Dados pessoais de menores pseudonimizados antes do envio ao LLM e repostos depois (5.D).
- [ ] Concorrência de 4 por omissão; rate limit e falha do fornecedor com backoff; falha definitiva não bloqueia o comercial.
- [ ] Dois adaptadores (real e falso) passam o mesmo teste de contrato.

### PE-308 · Validação determinística
`P0` · `M` · Depende de: PE-307, PE-102, PE-116 · KPI: KI2, KI5

**Aceitação**
- [ ] Catálogos, tamanhos, quantidades (> 0, inteiras), `linha_key` existente e coerência de personalizações.
- [ ] Soma das quantidades contra o total declarado; cada número ancorado no texto-fonte; duplicados; tamanho válido para o molde; valores atípicos contra o histórico; SKU existente.
- [ ] **Preço só da tabela:** um preço vindo do LLM é ignorado. O texto livre → SKU é um resolvedor determinístico; o LLM nunca inventa códigos.
- [ ] Nenhuma operação inválida é aplicável; o motivo aparece por operação.
- [ ] Uma sugestão feita sobre uma versão já substituída é marcada obsoleta e recalculada.

### PE-309 · Avaliação automática
`P0` · `M` · Depende de: PE-002b, PE-307, PE-308 · KPI: KI1, KI2, KI3

**Aceitação**
- [ ] Um comando produz KI1–KI3 por formato, com n, intervalo de confiança a 95 %, **limite inferior unilateral** (o que o gate usa) e matriz de confusão.
- [ ] Mudar prompt ou modelo exige avaliação registada. A comparação é **emparelhada por email** (McNemar ou bootstrap) com k execuções (pass^k, k = 3 a 5), porque "> 2 p.p." com n = 150 são só 3 emails. Qualquer erro novo no conjunto adversarial (PE-314) impede a promoção.
- [ ] Modelo fixado por snapshot; o holdout re-corre-se semanalmente para detetar *drift*; há plano de migração quando o fornecedor retira o modelo.
- [ ] Cada KI5 passa a caso de regressão permanente.

### PE-310 · Modo shadow
`P0` · `M` · Depende de: PE-301 a PE-309, PE-311, PE-313, PE-314, PE-315, PE-113 · KPI: KI1, KI2, KI3

**Aceitação**
- [ ] Nada do LLM é visível ao comercial; testado por papel.
- [ ] Compara com o que o humano fez (PE-113), sem tratar automaticamente toda a diferença como erro do LLM: amostra semanal de 50 revista.
- [ ] ≥ 4 semanas **e** n mínimo por célula (intenção × formato), com o prolongamento do shadow se o tráfego não chegar (volume fora do pico: Q14). O gate da F3 avalia-se no holdout **e** em shadow, pelo limite inferior do IC (secção 2.1); onde o n não chega, o KPI reporta o intervalo e não faz gate.

### PE-311 · Custos e retenção
`P0` · `M` · Depende de: PE-307 · KPI: KI8

**Aceitação**
- [ ] Custo por chamada e por mês, **em € por email** (meta ≈ 0,01 €); orçamento por dia e por caixa, teto de tokens por mensagem e limite de retries e recálculos; alerta a 75 % e corte a 100 % (o comercial continua sem sugestões). Ativo **antes** do shadow, que também gasta.
- [ ] O custo das avaliações (golden set × versões × execuções) tem orçamento próprio, fora do KI8; modelo pequeno por omissão e *batch* para o shadow.
- [ ] MIME e anexos 2 anos; prompts e respostas 90 dias, exceto golden set (`doc`); apagamento automático testado.

### PE-312 · Segurança contra instruções maliciosas
`P0` · `S` · Depende de: PE-307 · KPI: KI5, KP4

**Aceitação**
- [ ] ≥ 30 ataques no corpo, PDF e CSV (C17): **0** alterações de estado, envios ou fugas de dados de outros clientes.
- [ ] O contexto enviado ao LLM contém só dados da proposta e do cliente em causa (**também** no C05: nada de histórico de outros clientes).
- [ ] **Lista fechada (5.F):** o LLM nunca devolve IDs de proposta, preços, estados, comandos Sage, envios nem "pode aprovar"; teste automático por campo. Instrução separada dos dados; nomes tratados como tokens opacos.
- [ ] HTML de emails sanitizado na interface.

### PE-313 · Revisão do D16 (RGPD) antes do shadow
`P0` · `S` · Depende de: Q13 · **Privacidade**

**Aceitação**
- [ ] Responsável pelo tratamento da Lacatoni identificado e decisão registada por ele (não pelo owner do produto).
- [ ] Contrato de subcontratante (art. 28.º), tratamento na UE, sem treino com os dados e retenção mínima; AIPD feita.
- [ ] O que não vai ao LLM definido e testado (menores pseudonimizados, assinaturas, moradas, IBAN, outros clientes); procedimento de apagamento (art. 17.º) compatível com a retenção de 2 anos.

### PE-314 · Conjunto adversarial e veto determinístico da KI3
`P0` · `M` · Depende de: PE-307 · KPI: KI3

**Objetivo:** com 150 emails, KI3 ≤ 1 % não se prova por amostragem (0 erros exigem ≥ 299 aprovações): prova-se por contagem num conjunto fixo e por uma regra determinística.

**Aceitação**
- [ ] Conjunto fixo com ≥ 100 negativos duros (C02, C03, "ok mas…", citações, respostas a versões antigas, instruções maliciosas): **0** classificados como aprovação.
- [ ] Veto determinístico: uma sugestão de aprovação exige resposta na thread ou token da última versão pendente, contacto "pode aprovar" e remetente autenticado, sem números novos nem "mas".
- [ ] KPI novo de **recall** da aprovação (aprovações lidas como dúvida), reportado junto com a KI3.

### PE-315 · Autenticação do remetente
`P0` · `S` · Depende de: PE-301 · **Segurança**

**Aceitação**
- [ ] Lê-se `Authentication-Results` (SPF, DKIM, DMARC alinhados); um remetente não autenticado nunca gera sugestão de aprovação e vai para triagem com o aviso (C20).
- [ ] 30 emails com From falsificado e token válido no assunto: **0** sugestões de aprovação.

---

## 8. F4 · LLM assistido

### PE-401 · Revisão da sugestão
`P0` · `L` · Depende de: PE-310 (gate F3), PE-105 · KPI: KI4, KN8

**Aceitação**
- [ ] Email original, versão vigente e diff lado a lado; aceitar, editar ou rejeitar por operação.
- [ ] Aprovações mostram o excerto que as justifica e exigem uma ação própria, distinta de aceitar alterações.
- [ ] Nenhuma sugestão vem pré-aceite. Mediana de revisão medida e ≤ 2 min para até 10 operações (`prop.`).

### PE-402 · Aplicar a sugestão
`P0` · `M` · Depende de: PE-401, PE-104 · KPI: KI5, KP4

**Aceitação**
- [ ] Alteração: N → `não aprovada` e N+1 com origem LLM, na mesma transação.
- [ ] "Aprovo, mas…" nunca aprova (C02); aprovação só de contacto com "pode aprovar" (C18) e da última `pendente` (C01).
- [ ] Autor humano registado em todas as decisões.

### PE-403 · Rascunho de resposta
`P1` · `M` · Depende de: PE-401, PE-112 · KPI: KN8

**Aceitação**
- [ ] Rascunho editável na thread; envio sempre por ação humana.
- [ ] Preços, quantidades e datas vêm da base de dados; valores que não coincidam são assinalados.
- [ ] Percentagem de rascunhos enviados sem edição medida.

### PE-404 · Captura das correções
`P0` · `S` · Depende de: PE-401 · KPI: KI4, KI5

**Aceitação**
- [ ] `diff_humano` estruturado e motivo da rejeição.
- [ ] Botão "erro detetado depois" liga a exceção à interpretação (KI5).
- [ ] ≥ 20 casos novos por mês revistos para o golden set, sem tocar no conjunto de avaliação congelado.

### PE-405 · Ativação gradual
`P0` · `S` · Depende de: PE-402, PE-404 · KPI: KI3, KI4, KI5

**Aceitação**
- [ ] Flag por comercial e por tipo de intenção; ordem: alterações → pedidos novos → aprovações.
- [ ] Interruptor geral desativa em ≤ 1 min sem publicar código.
- [ ] Qualquer KI5 suspende a intenção em causa até à análise; gate: **limite inferior do IC** de KI4 ≥ 70 % (79/100 passa; 70/100 não), n ≥ 100 em 4 semanas; KI5 verificado por auditoria aleatória semanal de ~10 % (a deteção por pessoas subestima).
- [ ] Gatilho de rollback se KI1 ou KI2 caírem em produção ou o modelo mudar.

---

## 9. F5 · Canais e autonomia

### PE-501 · Canal in-app entre equipas
`P2` · `L` · Depende de: PE-117

**Aceitação**
- [ ] Novo adaptador de `CanalMensagens` sem alterar `comercial` nem `design` (verificado pelo teste de arquitetura).
- [ ] Preferência por pessoa; passa o mesmo teste de contrato do email.

### PE-502 · Desligar a guardrail de SKU
`P2` · `S` · Depende de: PE-115, PE-205 · KPI: KN2, KN3, KN4

**Aceitação**
- [ ] KN4 cumprido: 4 semanas **e** ≥ 200 SKUs sem correção (A10), contados por proposta ou nó de catálogo (os SKUs de uma proposta partilham pai, malha e cor). Com 0 erros em 200, a taxa real ainda pode ir até ~1,5 % (95 % de confiança).
- [ ] Decisão assinada pelo validador **e por uma segunda pessoa**; combinações com valor de catálogo novo continuam a exigir aprovação.
- [ ] Amostra de 10 % por semana durante 4 semanas; um erro volta a ligar a guardrail.

### PE-503 · Webhooks Graph (condicional)
`P2` · `M` · Depende de: PE-301 · KPI: KI6

**Aceitação**
- [ ] Só se faz se KI6 falhar 2 semanas seguidas **ou** o negócio pedir latência abaixo de 1 min.
- [ ] A delta query continua como rede de segurança; perder notificações não perde mensagens.

---

## 10. F6 · Agente de pedidos

O desenho está no [ADR-0007](adr/0007-agente-de-pedidos.md). O LLM só classifica e extrai, e todas as decisões são determinísticas. O comercial confirma o rascunho e envia a proposta.

Os tickets PE-601 a PE-605 não alteram nada que se veja. Os tickets PE-606 a PE-612 ficam atrás da flag `agente.pedidos`.

### PE-601 · Fila com dono
`P0` · `S` · Depende de: — · KPI: KS2

**Aceitação**
- [x] O `claim` devolve `Job.dono` e aceita um lease por fila.
- [x] `complete`, `fail`, `renovar` e `adiar` exigem o `dono` e devolvem `bool`. Quem perdeu o lease não altera nada.
- [x] `adiar` não gasta tentativa.
- [x] Muitos jobs com as tentativas esgotadas não fazem rebentar a pilha (o `claim` usa um ciclo em vez de recursão).
- [x] A migração `0029` é expand-only e os testes antigos da fila continuam verdes.

### PE-602 · Entrada segura
`P0` · `S` · Depende de: PE-315

**Aceitação**
- [x] O ciclo do worker passa o `authserv_id`. Em produção, recusa ler IMAP real sem ele.
- [x] Um `In-Reply-To` vindo de um remetente que não é contacto só gera uma sugestão de associação; não associa.
- [x] Coluna `caixa_email.sintetica`: só as caixas marcadas podem chegar a um fornecedor gratuito.

### PE-603 · Quota do LLM partilhada
`P0` · `S` · Depende de: — · KPI: KI8

**Aceitação**
- [x] `llm_quota` em Postgres, com reserva atómica por minuto e por dia. Duas ligações juntas nunca passam de 15 pedidos por minuto.
- [x] Um 429 PerDay marca a quota esgotada até à meia-noite do Pacífico.
- [x] A reserva conta mesmo que o job faça rollback.
- [x] A app e o agente usam a tabela. O ficheiro JSON fica só para a gravação offline (`interpretacao.gravar`).

### PE-604 · Consumidor genérico
`P0` · `S` · Depende de: PE-601

**Aceitação**
- [x] O efeito e o `complete` correm na mesma transação. Se o lease se perdeu, o efeito é desfeito.
- [x] Um erro transitório adia o job sem gastar tentativa. Um erro definitivo falha-o com backoff.
- [x] O consumidor para ao receber um sinal sem perder o job em curso.
- [x] Nenhuma transação fica aberta durante uma chamada HTTP.

### PE-605 · Contrato de extração do pedido
`P0` · `M` · Depende de: PE-307, PE-603 · KPI: KI1, KI2

**Aceitação**
- [x] `ExtracaoPedido` tem `classe`, `confianca`, `linhas`, `prazo_texto` e `notas_design`, todos com limites de tamanho.
- [x] Os campos proibidos (`preco`, `sku`, `cliente_id`, `proposta_id`, `aprovar`…) são descartados e listados.
- [x] Os nomes e os emails não chegam ao fornecedor.
- [x] Com as flags desligadas, o fornecedor não é chamado.
- [x] Perante 429, 5xx ou quota esgotada, levanta `Indisponivel(ate=…)` em vez de gravar `sem_sugestao`.

### PE-606 · Módulo `agente`: semeador e extração
`P0` · `M` · Depende de: PE-602, PE-604, PE-605

**Aceitação**
- [x] Cada mensagem gera um pedido e um job. Semear duas vezes não duplica nada.
- [x] Não entram: mensagens não autenticadas; mensagens de caixas reais quando o fornecedor é gratuito; nada com a flag desligada.
- [x] Com a quota esgotada, o pedido fica `por_classificar` e é repetido mais tarde.
- [x] Repetir um job depois de perder o lease não duplica linhas.
- [x] `agente` está em `DEPENDENCIES` (sem `comunicacao`) e as tabelas novas estão em `TABELA_MODULO`.

### PE-607 · Resolução determinística
`P0` · `M` · Depende de: PE-606 · KPI: KN3

**Aceitação**
- [x] Os nomes de molde, malha, cor e tamanho só se aceitam por igualdade exata depois de normalizados (acentos, maiúsculas, plural simples). Se forem ambíguos, ficam `por_decidir`.
- [x] O cliente resolve-se por um contacto ativo e exato de um remetente autenticado, de um cliente ativo (`contacto`). Sem contacto, um domínio que só corresponda a um cliente fica como sugestão (`dominio`), visível ao comercial, que confirma o rascunho. Se o domínio corresponder a dois clientes, ou a nenhum, o comercial escolhe.
- [x] Código completo encontrado → `existente`. Sem candidatos → `novo`, com um briefing. Nos outros casos → `por_decidir`.
- [x] Um SKU citado no texto é reconhecido por regex e validado.
- [x] A resolução nunca chama o LLM.

### PE-608 · Confirmação do rascunho e API
`P0` · `M` · Depende de: PE-607 · KPI: KI4, KP4

**Aceitação**
- [x] Numa só transação, em nome do comercial, cria a proposta, as linhas, os pedidos de artigo e as tarefas de Design.
- [x] Uma segunda confirmação ou uma revisão desatualizada dá 409 e não duplica nada. Uma falha a meio não deixa proposta.
- [x] Estas situações impedem a confirmação:
  - uma linha `por_decidir`;
  - uma linha "novo" com candidatos e sem motivo;
  - uma linha sem preço na tabela e sem preço escrito pelo comercial.
- [x] Ações novas: `VER_PEDIDOS` (comercial, administração) e `CONFIRMAR_PEDIDO` (só comercial). A Design e o validador são recusados. Uma caixa pessoal de outra pessoa dá 404.
- [x] `GET /api/pedidos/{id}/estado` responde com `Cache-Control: no-store`.
- [x] O preço da tabela escolhe o escalão pela quantidade do artigo todo, a mesma do rascunho (`aplicar_preco_de_tabela(..., qtd_escalao=)`). Com a flag desligada, as rotas respondem 404.

### PE-609 · Fase da proposta e avisos
`P1` · `S` · Depende de: PE-608

**Aceitação**
- [x] A fase (`aguarda_maquete`, `pronta_a_enviar`, `enviada`) calcula-se a partir das tarefas e de `envio_versao` (o da última versão). Aparece na lista e no pedido; um pedido "Pronta a enviar" volta a "Por tratar".
- [x] O pedido à Design leva o artigo, o briefing e o prazo. O prazo é a data lida do texto do cliente por regras fixas; na dúvida, a Design recebe só o texto.
- [x] A última maquete avisa o comercial uma só vez: "Pronta a enviar", em vez de mais um "Maquete entregue".

### PE-610 · Acessibilidade de base
`P1` · `S` · Depende de: —

**Aceitação**
- [x] O modal tem `role=dialog`, prende o foco, fecha com Esc e devolve o foco a quem o abriu.
- [x] Os separadores usam `role=tablist` e mudam-se com as setas. O toast é anunciado (`role=status`).
- [x] As linhas clicáveis são ligações. Há `:focus-visible` e o `--warn` tem contraste ≥ 4,5:1 (as outras cores de texto também: o `--ok` e o `--acc` do tema claro escureceram).

### PE-611 · Ecrãs Pedidos e confirmação
`P0` · `M` · Depende de: PE-608, PE-610

**Aceitação**
- [x] A lista de pedidos mostra o estado em texto (não só por cor). Os filtros são botões `aria-pressed`. O polling só corre com a página visível.
- [x] O ecrã de confirmação mostra o email original ao lado do rascunho:
  - campos pré-preenchidos, com "o cliente escreveu: …";
  - candidatos ou "Artigo novo", com briefing;
  - um resumo do que vai ser criado e um só botão de confirmar (há também "Guardar" e "Descartar", secundários).
- [x] E2E (com o interpretador simulado): o comercial confirma o rascunho e a Design recebe a tarefa.

### PE-612 · Próximo passo, Design e triagem
`P1` · `M` · Depende de: PE-609, PE-611

**Aceitação**
- [x] A proposta mostra um banner "Próximo passo" e uma linha temporal (`<ol>` com `aria-current="step"`).
- [x] O ecrã da Design mostra:
  - miniaturas das maquetes, a partir do endpoint de download;
  - o prazo, com "atrasado" escrito em texto;
  - o briefing.
- [x] A triagem mostra a classe dada pelo agente e liga ao pedido (só a quem pode abrir esse pedido).

### PE-613 · Identidade Lacatoni na app (prova de conceito)
`P2` · `S` · Depende de: —

**Aceitação**
- [x] O logótipo (wordmark) aparece no login e no menu, com `role=img` e o nome "Lacatoni". Há um favicon.
- [x] As cores vêm do site da marca: tinta `#1f1d1e`, fundo `#f5f4f0` (revisto em 2026-12-30: sempre tema claro), verde-menta `#64deab`. O texto tem contraste ≥ 4,5:1.
- [x] Os tipos de letra (Bebas Neue, Inter e DM Mono, todos com licença OFL) são servidos pela própria app. Nenhum pedido sai para a Google (RGPD e CSP).
- [ ] Trocar pelos ficheiros oficiais da marca quando a Lacatoni os enviar.

### PE-614 · Preços praticados
`P1` · `S` · Depende de: PE-608 · KPI: KN6

**Aceitação**
- [x] Um preço escrito pelo comercial para uma linha sem preço na tabela fica guardado em `preco_praticado`, com o artigo, o cliente, o preço, a pessoa e a data (e a proposta). O artigo é molde + malha + cor. Aceitar a sugestão também conta como preço praticado.
- [x] O rascunho seguinte do mesmo artigo sugere o último preço praticado: primeiro o desse cliente; se não houver, o mais recente de qualquer cliente. A sugestão aparece marcada como tal e nunca vem do LLM. Muda com a cor, o molde, a malha ou o cliente.
- [x] O comercial vê só os preços que já poderia ver nas propostas.

### PE-615 · Distribuição e emails simulados
`P0` · `S` · Depende de: PE-606

**Aceitação**
- [x] Um pedido que chega a uma caixa partilhada vai para o comercial ativo com menos trabalho pendente: pedidos por confirmar mais propostas ainda não enviadas. Em caso de empate, ganha quem recebeu um pedido há mais tempo. Um pedido que chega a uma caixa pessoal fica com o dono da caixa.
- [x] Um conjunto de emails de encomenda inventados (`src/lacatoni_ops/agente/simulados.json`, sobre os dados de demonstração) cobre estes casos:
  - artigo existente, citado pelo SKU;
  - artigo existente, descrito por nome;
  - artigo novo;
  - mistura de artigos existentes e novos;
  - um email que não é um pedido;
  - um email ambíguo;
  - personalização;
  - remetente desconhecido.

  Cada email traz a extração esperada e a decisão esperada por linha. Um intérprete simulado responde com a extração esperada, sem LLM nem quota.
- [x] Um comando de desenvolvimento (`python -m lacatoni_ops.agente.simular`) põe esses emails numa caixa `sintetica`, pela ingestão a sério. Em produção é recusado. Com o agente desligado, pede para o ligar primeiro.
- [x] O processo do agente (`python -m lacatoni_ops.agente`, serviço `agente` no compose de desenvolvimento) semeia e corre as duas filas. Escolhe o intérprete em `LACATONI_AGENTE_LLM` (`simulado` por omissão, ou `gemini`). Em produção não arranca.

---

## 11. Rastreabilidade

| Origem | Tickets | KPI de prova |
| :--- | :--- | :--- |
| PP1 · anular e refazer | PE-103, 104, 105, 113 | KN1 |
| PP2 · criação de códigos | PE-006, 102, 114, 115, 204 | KN2, KN3, KN4 |
| PP3 · artigos pendentes | PE-103, 106, 205, 207 | KN5, KS7 |
| PP4 · estado disperso | PE-104, 108, 118 | KN6, KN7 |
| Objetivo 3 · LLM propõe, humano confirma | PE-301 a 312, 401 a 405 | KI1 a KI5, KP4 |
| Objetivo 4 · definitiva no Sage, idempotente | PE-201 a 211 | KS1 a KS4 |
| C01, C02, C03 | PE-104, 113, 402 | KI3, KI5 |
| C04 | PE-206, 210 | KS2 |
| C05, C15, C16, C18 | PE-101, 301, 302, 303, 307, 402 | KI7, KI9 |
| C06, C07, C08 | PE-305, 306, 307, 308 | KI2 |
| C09 | PE-116, 308 | KI5 |
| C10 | PE-110 | KN7 |
| C11, C13, C14 | PE-109, 114 | KN3 |
| C12 | PE-204, 205, 211 | KS2 |
| C17 | PE-312 | KI5 |
| C19 | PE-210 | KN6 |
| Degradação sem Bridge (P11) | PE-005, 120, 209 | KS1, KS6 |
| D19 · referência proposta + versão; criar antes de anular | PE-004, 012, 201, 205, 206 | KS2 |
| D20 · Bridge não confia cegamente na app | PE-012, 127, 202, 216 | KS2, KS4 |
| D21 · LLM só sugere, aprovação autenticada | PE-307, 312, 314, 315, 401, 402, 605, 607, 608 | KI3, KI5 |
| Agente de pedidos (ADR-0007) | PE-601 a 615 | KI4, KN3, KP4 |
| D22 · escritor único | PE-201, 203, 211 | KS2 |
| C20, C21 · remetente falso e anexos maliciosos | PE-306, 111, 315 | KI3, KI5 |
| C22, C23 · cliente sem código Sage e proposta cancelada | PE-101, 104 | KN6 |
| Dados de menores no LLM (D16, 5.D) | PE-313, 307, 311 | KI8 |
| Operação, adoção e segurança operacional (A22) | PE-124 a 127, 212, 214, 215 | KP1, KP2, KN6 |
| Contrato Bridge↔app (4.4) | PE-012, 202 | KS3 |
