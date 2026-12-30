# TODO · Itens em espera por blockers

> Atualizado em 2026-12-28. Lista só o que **ficou para trás** durante a implementação por depender de algo fora do código. Quando um blocker se resolve, mover o item para o ticket correspondente em [TICKETS.md](TICKETS.md) e apagá-lo daqui.
> Os códigos PE, Q, P, D e C são os de [ARQUITETURA-PRE-ENCOMENDA.md](ARQUITETURA-PRE-ENCOMENDA.md) e [TICKETS.md](TICKETS.md).

## 1. Blockers externos (pessoas e terceiros)

| Blocker | Quem | Bloqueia | Pedido / próximo passo |
| :--- | :--- | :--- | :--- |
| Primeira leitura real do Sage pela app | **Diogo** | PE-001, PE-006, PE-122, PE-207 | Decidido (2026-12-16): sem conta própria; usa-se `SAGE_CONN_STR` como no `sage_con`/`lacatoni_sage`. Falta pôr a cadeia no `.env`, instalar o extra `[sage]` e correr `python -m lacatoni_ops.sage --dry-run` ([runbook](runbooks/PE-009-PE-010-PE-011-sage.md)). Depois, escolher a máquina e ligar o agendamento de 15 min (PE-122, [DEPLOY.md](DEPLOY.md) 2.1). |
| Q1: **cópia da base do Sage** para testar escritas | **Diogo** | PE-012 (escritor), PE-201 ligado | Decidido (ADR-0006, 2026-12-22): o Sage só recebe dados na faturação, por SQL, como nas leituras. Passos: 1) correr `python -m lacatoni_ops.sage --diagnostico` fora de horas e guardar o resultado fora do Git; 2) restaurar uma cópia da `CLAREZA_1GCO` noutra instância; 3) só então ligar o escritor à cópia. A API COM só volta a ser precisa se se quiser criar a fatura sem passo humano (opção B). |
| Dados do servidor de email e caixa de teste | Quem gere o email | PE-003, PE-112, ligar os adaptadores do PE-117 e do PE-301 | Esclarecido (2026-12-17): o email é um **servidor IMAP próprio**, não Microsoft 365. Os adaptadores IMAP (ler, só leitura) e SMTP (enviar) estão feitos (2026-12-23) e testados contra servidores falsos; ligam-se com as variáveis de [DEPLOY](DEPLOY.md) secção 4. Pedir servidores, portas e TLS, uma caixa de teste, a pasta dos enviados, os limites de envio e se o servidor escreve `Authentication-Results`. Responder também à P8 (n.º e tipo de caixas). |
| Piloto: lista das propostas em curso, quem começa, dono e canal do suporte | Diogo e comerciais | PE-124, PE-121 | Preencher o quadro do [runbook](runbooks/PE-124-adocao.md). O código está feito. |
| Q12: o que se traz da app de produção atual | Diogo | PE-210 completo | Decidido: esta app substitui o `gestao-producao-lacatoni` (ADR-0006). **Primeira versão feita (2026-12-23):** encomenda por proposta aprovada, carteira por área, transferes, reversão com motivo, fila global e "pronta a faturar". Falta comparar com o que a app atual faz (planeamento por máquina, datas, impressões) e a ordem da migração. |
| Q8: modelo comum de CSV dos clientes | Comerciais | PE-305 | Por omissão: mapeamento de colunas por cliente. |
| Q13: responsável pelo tratamento e fornecedor do LLM (D16) | Lacatoni (RGPD) | PE-313, PE-310 e o arranque do shadow (F3) | Sem resposta o shadow não arranca. Condições mínimas em 5.D. Dossier pronto para o responsável: [DOSSIER-Q13-RGPD-LLM.md](DOSSIER-Q13-RGPD-LLM.md). |
| Q14: volume de emails fora do pico | Diogo | PE-001, PE-310 | Medir na S1. |

## 2. Esperar pelo fim do pico (dez–jan)

Congelar alterações ao servidor Sage e à app de produção até lá.

- [ ] **PE-011** (feito pelo Diogo, sem TI): inventário dos consumidores do `sa` e rotação. Já conhecidos: `sage_con` e a tarefa agendada `lacatoni_sage` do servidor (o `.env` dela tem `SAGE_CONN_STR`). O `sa` está em claro em `sage_con/db.py` e `test.py`; considerar a palavra-passe comprometida, limpar o histórico do Git e rodar numa janela acordada. Passos no [runbook](runbooks/PE-009-PE-010-PE-011-sage.md).
- [ ] **PE-002b:** rotular o golden set (pede tempo aos comerciais).
- [ ] **PE-004** (COM em escrita) e qualquer teste COM no servidor de produção: só na empresa de testes, e depois do pico.
- [ ] Deploys e migrations na base de produção, e cutover (PE-213): nunca no pico. Com 1 pessoa, não se faz cutover em dez–jan (ver calendário em TICKETS.md).

## 3. Código deixado por fazer, por depender de outro ticket

| Item | Origem | Depende de | Nota |
| :--- | :--- | :--- | :--- |
| Cancelar `sage_comando` por executar ao cancelar a proposta ou numa alteração pós-aprovação (C04, C23) | PE-104 | — | **Feito** no PE-201 (`sage.sincronizar_comandos`). Um artigo de que outra proposta precisa fica na fila. |
| Factos de integração reais: `skus_validados` (`sku.validado_por`), `erro_sage`, `registada` (leitura do Sage), `producao_concluida` (módulo de produção) | PE-104 | — | **Feito.** `em_producao` passou a ser o estado depois de aprovada e codificada; o fim da produção grava `proposta_producao_concluida`. |
| Cliente sem código Sage não é enfileirado (A7) | PE-104 | — | **Feito** no PE-201: a proposta fica em `a_registar_sage` e mostra porquê. |
| Registar a resposta a partir do email (`registar_resposta`) | PE-113 | PE-117 (Graph), F4 (PE-401/402) | A ingestão já lê `In-Reply-To`/`References` e associa a mensagem à proposta; o registo da resposta continua manual, de propósito. |
| `sku` e `pedido_artigo` são stubs (id, código, descrição) | PE-103 | PE-102, PE-109, PE-114 | Estender em expand/contract. O mesmo para `cliente` (PE-101), `interpretacao_id` (F3) e `preco_tabela_id` (PE-106): colunas sem FK por enquanto. |
| Numeração `LAC-P-AAAA-NNNN` limitada a 9999/ano | PE-103 / 5.B | — | O `CHECK` recusa a proposta nº 10 000. A reposição após restauro já existe (`restauro avancar`). |
| `set_flag` genérico ainda aceita um só autor | PE-008 / PE-115 | — | Para a guardrail a regra das duas pessoas já está aplicada em `desligar_guardrail` (PE-115). Falta o mesmo para qualquer outra flag crítica, se vierem a existir. |
| `lacatoni_app` com `LOGIN` e palavra-passe do cofre; app deixa de ligar como dona das tabelas | PE-008 | PE-127 (cofre), PE-125 (ambientes) | Hoje o papel é `NOLOGIN` e só serve para os testes de privilégios. |
| Hash encadeado e cópia WORM da auditoria dos eventos críticos | PE-008 / 5.E | PE-118, PE-125 | |
| Contrato escritor ↔ app **v1** | PE-012 | Diagnóstico do Sage, cópia da base | Rascunho revisto para o escritor SQL ([contracts/](../contracts/README.md)). Faltam as colunas obrigatórias de `ARTIGOS` (`x-pendente-esquema`, vão para `SAGE_ARTIGOS_COLUNAS`), a verificação da assinatura (chave pública do KMS) e a janela de escrita. O escritor (`--escrever`) e o momento "pronta a faturar" estão feitos (2026-12-23). |
| Respostas às 8 perguntas da aceitação do PE-004 | PE-004 | PE-010 | Alimentam o payload de `CRIAR_ENCOMENDA` e a decisão go / no-go / F2'. |
| Critérios de go/no-go do PE-004 **escritos e assinados pelo parceiro Sage antes de começar** | PE-004 | Q1 (parceiro identificado) | |

### 3.0000 FE da app (PE-107, primeira versão)

| Item | Nota |
| :--- | :--- |
| Login | Próprio (ADR-0005): palavra-passe, e app autenticadora para a administração. O de desenvolvimento (`X-Utilizador`, `LACATONI_DEV_LOGIN=1`) é recusado em produção. |
| Enviar | Sem `LACATONI_SMTP_HOST`, regista o envio com um Message-ID de desenvolvimento (em memória); com ele, envia pelo servidor de email. Em produção sem SMTP, recusa. |
| Gerar SKUs | Em desenvolvimento assume-se o Sage verificado; em produção não se geram SKUs até à verificação real (PE-203). |
| Pesquisa de artigos | Cada pesquisa fica registada (é pré-condição do pedido de artigo novo): carregar em "Pesquisar" cria registo. O catálogo vem do Sage sincronizado; no seed há 4 artigos de exemplo. |
| Maquetes | Upload em base64 por JSON (sem `python-multipart`); descarga sempre como anexo. Sem pré-visualização inline (por regra C21). |
| Testes de browser | `tests/e2e/` (Chromium), no CI e com `docker compose --profile e2e run --rm e2e`. Cobrem a entrada (dev, e palavra-passe com app autenticadora), o menu de cada papel, proposta e linha, maquete/troca/cancelamento, comparação entre versões, abandono de uma alteração, rejeição e correção de um SKU, aprovação de SKUs, envio e resposta do cliente, preços, importação de CSV, prefixos de um cliente e utilizadores. Ficam de fora: catálogos e triagem (só se abrem). |
| Papéis | Só vê/edita o comercial dono; Design e validador veem todas. Gestão de utilizadores e catálogos na app. |

### 3.000 PE-110 (Design) e PE-118 (KPIs)

| Item | Nota |
| :--- | :--- |
| Enviar versão com artigo novo **só** por `design.enviar_versao_com_maquetes` | A regra "sem maquete vigente não se envia" vive em `design` (comercial não pode importar design). `comercial.enviar_versao` continua a aceitar o envio direto: a UI (PE-107) e o PE-112 têm de usar a função de design para versões com artigos novos. Para impedir o desvio na base de dados seria preciso um trigger em `proposta_versao` a ler `versao_maquete`; não feito para não acoplar os esquemas — decidir. |
| Fact `sem_maquete` | Só entra por `design.estado_proposta(...)`; `comercial.estado_proposta_db` continua a ignorá-lo se chamado diretamente. |
| Tarefa de Design | Cancelar e trocar o artigo estão feitos. Cancelar a proposta cancela as tarefas dela e o Design é avisado. Anexos do briefing guardam só o hash: a ligação ao armazém (PE-111) fica ao chamador. Município (feriado) por configurar também afeta `tempo_em_design`. |
| PE-118: fonte dos KPIs | As queries usam os factos imutáveis (versões enviadas/decididas, SKUs, evento `resposta_registada`), não só a tabela `evento`: os instantes `versao_enviada`/`versao_decidida` estão nas próprias versões. A tabela `evento` imutável e a emissão na mesma transação já existiam (PE-103/104). |
| KPIs ainda sem query | KN1, KN5, KN6 (leitura diária do Sage), KN3, KS1, KS2 (escritor do Sage, ADR-0006). KS5 e KS6 já têm query (2026-12-23): cada heartbeat fica guardado em `sage_heartbeat`. KS3, KS4 e KS7 já têm query (2026-12-22): KS3 em minutos de relógio sem descontar o escritor parado, KS4 conta `FALHADO` como intervenção humana, KS7 é a última leitura de encomendas; KI1, KI2, KI4, KI5, KI6, KI9 (golden set e LLM real, F3), KP1/KP2 (restauro, PE-212). KP3 sai do CI. O KP4 verifica-se todos os dias no worker e avisa a administração se não for 0. A página lista-os em "Ainda por medir". |
| KN2 | Mede só "aprovação → último SKU validado". O alvo "sem guardrail: p95 ≤ 1 min de relógio" não está separado (usa horas úteis para tudo); falta o corte por guardrail ligada/desligada. KN7 mede do `criada_em` da proposta (não do "primeiro pedido" no email, que só existirá com ingestão). KN8 parte do registo da resposta, não do instante do email. |
| Painel | Há página (`#/kpis`) e registo de baselines; não há gate automático. Metas e janelas estão em `kpi.DEFINICOES`; baselines em `kpi_baseline` (imutável, nova linha por alteração; `valor=None` = não mensurável). O limite de Wilson está em `platform.estatistica`, mas só o KN4 o usa; os outros gates (KI) vêm com a F3. |

### 3.00 PE-117 (canais e notificações)

| Item | Nota |
| :--- | :--- |
| Adaptador real do email (`CanalCliente`, `CanalInterno`) | Agora IMAP/SMTP: depende dos dados do servidor de email (secção 1). Só existe o adaptador falso. O teste de contrato `tests/unit/test_canais_contrato.py` corre contra uma lista de adaptadores: acrescentar o real a `ADAPTADORES_*` (a correr só com credenciais). O `delta_cursor` fica no adaptador; a porta só vê um cursor opaco. |
| Email | O envio ao cliente e os avisos internos por email estão escritos (SMTP) e testados com um servidor falso; faltam os dados do servidor. |
| Evento `excecao_sage` | Emite-se quando um comando do Sage falha de vez (PE-201); o comercial é avisado com a causa. |
| Destinatários | Papel (design, validador_sku) ou dono da proposta; a resolução de papel → endereços fica no adaptador. |

### 3.000000000 PE-117, PE-118, PE-301 a PE-304, PE-311 a PE-315, PE-501 (lote com caixa falsa)

Tudo o que é correio foi feito contra uma **caixa falsa**: quando houver acesso real é de esperar retrabalho.

| Item | Nota |
| :--- | :--- |
| PE-301 · fonte real | Só `FonteFalsa`. Falta o adaptador Graph (cursor/delta, anexos grandes, limites de pedidos) e medir o p95 com caixas reais; a carga de 2 000 emails foi medida só com a falsa. |
| PE-302 / PE-304 · golden set | KI7 (≥ 90 % certo, ≤ 0,5 % errado) e "0 emails comerciais filtrados por engano" não se medem sem o golden set (PE-002b). |
| PE-315 · `Authentication-Results` | Só se lê o **primeiro** cabeçalho (o do servidor de receção). Confirmar no M365 real o formato e que um cabeçalho injetado nunca fica acima. |
| PE-312 / PE-314 · conjunto adversarial | Os ataques e os 100 negativos são **sintéticos, escritos por quem escreveu o veto**: provam a regra, não o comportamento com clientes reais nem com um modelo real. Acrescentar casos do golden set. |
| PE-314 · recall do veto | A aprovação só passa com um vocabulário fechado: frases invulgares ("fechado, avancem com isso") lêem-se como dúvida. Alargar com os dados do shadow, olhando para a KI3R. |
| PE-311 · preço e tokens | Preço do modelo é um valor de trabalho (0,50 / 2,00 € por milhão) e os tokens são estimados quando o adaptador não os devolve. "Modelo pequeno por omissão" e *batch* dependem do fornecedor (Q13). |
| PE-309 · avaliação | O comando corre sobre respostas gravadas ([AVALIACAO-LLM.md](AVALIACAO-LLM.md)). Falta o conjunto rotulado (PE-002b), o orçamento próprio da avaliação e agendar a repetição semanal do holdout. |
| PE-116 no CSV | Um nome sem número de camisola continua a bloquear o envio (regra existente); a pré-visualização avisa. |
| Interface | Testes automáticos em `tests/e2e/`; a triagem só se abre. |

### 3.00000000 PE-212 / PE-305 a PE-308

| Item | Nota |
| :--- | :--- |
| PE-212 · produção | Scripts e [runbook](runbooks/PE-212-backup-restauro.md) prontos e PITR ensaiado numa base vazia. Falta: ligar o PITR no servidor real, escolher o destino das cópias, agendar (cron), alerta de arquivo parado e um restauro cronometrado com dados reais **por outra pessoa**. Obrigatório antes do piloto (PE-121). |
| PE-212 · reconciliação Sage | A parte bidirecional e "a Bridge não duplica" só fecham com o PE-207. |
| PE-305 · golden set | O critério "100 % de linhas exatas no golden set CSV" espera pelo golden set (PE-002). Há testes de propriedades e o ecrã de importação. |
| PE-306 · isolamento | O processo do PDF corre sem credenciais no ambiente e com limites; o isolamento de utilizador e de rede é do deploy. |
| PE-306 · texto invisível | Filtra branco, < 3 pt e fora da página. Texto branco sobre fundo escuro perde-se; o modo de render invisível não é detetado. |
| PE-307 · adaptador real | Há um para o Gemini, no plano gratuito, só com emails inventados (2026-12-30). Para emails de clientes é preciso fechar a Q13 e, no Gemini, um plano pago. |
| PE-307 · pseudonimização | Os nomes escritos em texto livre são escondidos por uma **heurística** (lista de nomes próprios, maiúsculas e "nome:"). Um nome raro em minúsculas, ou que seja também uma palavra corrente, ainda segue em claro; palavras correntes desconhecidas podem ser escondidas. Medir as duas taxas no golden set (PE-002b) antes do shadow (PE-313). |
| PE-307 / 308 · uso | O worker **não** chama o LLM: `interpretar_ingerida` existe mas não está ligada a nenhum ciclo (Q13). |

### 3.0000000 PE-108 / PE-123 / PE-125 / PE-126 / PE-127

| Item | Nota |
| :--- | :--- |
| PE-108 · "desde quando" | É a data do último evento de **transição** da proposta (criação, versão criada/enviada/decidida/substituída, maquete pedida/entregue, SKUs gerados, cancelamento); preço editado, lembrete, dúvida, flag e limiares não repõem o relógio. A validação de SKUs só deixa rasto na auditoria, por isso o tempo em "A registar no Sage" conta desde a geração dos SKUs (emitir um evento ao validar fecharia isto). |
| PE-108 · estados Sage | `registada` deriva-se de `proposta_sage_doc` (documento ATIVO da versão mais recente) e `erro_sage` de `proposta_sage_erro`; `em_producao` fica por derivar (PE-210). Uma proposta aprovada sem documento fica em "A registar no Sage" e sobe a "Parada" ao fim de 16 h úteis: é o comportamento desejado enquanto a Bridge não existe. |
| PE-108 · volume | As propostas não canceladas carregam-se todas e filtram-se/paginam-se em Python (número de pedidos constante, medido). Com muito histórico, passar o filtro de estados terminais para SQL ou materializar o estado. |
| PE-108 · limiares | Valores iniciais por omissão (migração 0013): confirmar com os comerciais e ajustar na interface. |
| PE-123 · produção | A consequência de `malha.processo_padrao` para o módulo de produção continua sem ticket até a Q12 ser respondida; por isso o PE-123 fica **parcial**. Alterar o processo de uma malha muda a sugestão também para SKUs existentes (a produção lê o valor ao vivo): a auditoria guarda o valor anterior. Falta um filtro por "valor usado" na interface. |
| PE-125 · infraestrutura | Faltam os servidores de staging e produção, as chaves SSH/ambientes do GitHub e o **rollback ensaiado** (o `deploy.sh` faz rollback para a imagem anterior, mas só foi testado em sintaxe). O workflow `cd.yml` termina em passos por configurar. |
| PE-125 · migrações | Ensaiar cada migração numa cópia da base antes de produção (procedimento no runbook; ainda não automatizado). |
| PE-126 · plantão | Sonda de uptime externa, regras de alerta e canal de plantão (PE-214) são configuração fora do código. Os alertas chegam à administração como avisos na app, entregues pelo worker: com o worker parado ninguém é avisado, e não há email. |
| PE-122 · agendamento | `scripts/sage/agendar.ps1` está por correr: falta escolher a máquina. Só foi experimentado com um Python falso e `-WhatIf`, nunca contra o Sage real. |
| PE-126 · ingestão | O alerta `erro_de_ingestao` existe; só se prova em produção com a fonte real. |
| PE-127 · cofre | A app lê ficheiros montados (`*_FILE`); falta escolher e montar o cofre real (Key Vault na UE com rotação e auditoria). A rotação de um segredo sem downtime está testada para o `LACATONI_STORAGE_SECRET`; os restantes segredos futuros (Graph, SSO) devem seguir o mesmo padrão. |
| PE-126 · traces | Só existe `X-Request-ID` (e vai nos logs); não há traces distribuídos (OpenTelemetry). Entra com a Bridge/ingestão. |
| PE-126 · alerta de erros | Janela deslizante de 15 min **por processo** (memória); com várias réplicas cada uma alerta pelas suas. A regra definitiva fica no Prometheus (`rate(http_erros_5xx_total[15m])`). |
| PE-125 · pico | "Ficheiros de contrato nunca passam no pico" não é imposto por código: a guarda de pico bloqueia o deploy inteiro sem janela acordada; o ficheiro de contrato precisa de revisão humana. |
| PE-125 · índice em `evento` | A 0013 cria `evento_proposta_quando_idx` sem `CONCURRENTLY` (a migração corre numa só transação). Com a tabela pequena é imediato; com muitos eventos, criar o índice à parte em janela acordada. |
| PE-127 · rotação | O `LACATONI_STORAGE_SECRET_ANTERIOR` lê-se a cada pedido (sem reinício); o compose de produção monta o ficheiro `storage_secret_anterior` (vazio fora de rotações). Em produção a app só arranca se o anterior também tiver ≥ 32 bytes. |
| PE-127 · KMS dos comandos | Existe só a porta `AssinadorComandos` e o `SemAssinador`; a assinatura real depende de escolher o cofre (KMS). Sem ela, a fila do Sage não cria comandos. |

### 3.000000 PE-105 / PE-107 (editor)

| Item | Nota |
| :--- | :--- |
| Medição "10 linhas em ≤ 5 min" | Só com ≥ 2 comerciais reais; entra no piloto (PE-121). É o único critério do PE-107 que falta. |
| Grelha com várias cores | Um pedido por cor; falha a meio deixa as cores anteriores gravadas (cada pedido é atómico, o conjunto não). |
| Edição simultânea | Otimista por revisão (hash) + aviso a cada 8 s. Sem bloqueio pessimista nem merge: quem chega tarde recarrega. O preço (`/linhas/{id}/preco`) não exige revisão, mas altera-a, por isso a edição seguinte de outra pessoa é recusada. |

### 3.00000 PE-112 (PDF e envio ao cliente)

| Item | Nota |
| :--- | :--- |
| Adaptador Graph | O envio usa a porta `CanalCliente`; só existe o falso (`CanalClienteFake`). Na app, `CANAL_DEV` guarda os emails em memória (`/api/dev/emails`). Depende de PE-003 (consentimento/app registration). |
| "Email nas Enviados / no thread" | Critério só verificável com o Graph. Hoje fica o `message_id` do canal no registo `envio_versao`. |
| Maquetes | Vão como anexos PDF/imagem (incluídas no PDF). Regra: versão com artigo novo exige maquete vigente (`MaquetePendente`). |
| Atalho antigo | `comercial.enviar_versao` direto continua a existir e **não** aplica a regra da maquete nem gera PDF; a API/UI usam só `preparar_envio`/`confirmar_envio`. Remover o atalho quando os testes antigos migrarem. |
| Idempotência | A confirmação grava `a_enviar` antes de chamar o canal (fora de transação); falha no canal deixa `falhado` e permite repetir. Um envio que sai mas falha a gravar `enviado` fica `enviado_canal`: precisa de reconciliação manual até haver Graph. |
| Sage | `LACATONI_SAGE_VERIFICADO=1` assume a verificação do Sage como boa (ver 3.1). |

### 3.0 PE-113 (resposta do cliente)

| Item | Nota |
| :--- | :--- |
| Aprovação com ressalva | `com_alteracoes=True` (C02) e o tipo `ALTERACAO` (C03) tratam-se igual: N fica `nao_aprovada` e abre-se N+1. A distinção entre "ok mas mude o 10 para 12" e "só com as camisolas" fica só no texto da evidência. |
| Dúvida | Regista o evento `duvida_registada` ligado à versão; não muda estado nem avisa ninguém (notificação: PE-117). |
| Resposta a versão já substituída | `ExcecaoAprovacao` (vem de `decidir_versao`); a UI do PE-107 tem de mostrar a exceção e deixar o comercial decidir. |
| Contacto fora da lista | Tratado como "sem pode aprovar": exige justificação, que fica na evidência e no evento. |

### 3.1 Lote D (PE-114 / PE-115): o que ficou simplificado ou pendente

| Item | Nota |
| :--- | :--- |
| Verificação no Sage antes de gerar (C11) | `gerar_skus_da_versao(..., verificacao_sage_ok=...)` recebe o resultado como parâmetro, porque `comercial` não pode importar `sage`. Quem orquestra (PE-203) tem de fazer a pesquisa no Sage e passar `False` se o Sage estiver offline: nesse caso lança `VerificacaoPendente` e não gera nada. |
| SKU rejeitado (PE-115, **decidido 2026-12-16**) | `REJEITAR` devolve a proposta a `a_codificar`; o comercial corrige o pedido de artigo (prefixo, molde ou malha), os SKUs desse artigo saem das linhas e geram-se outros. O rejeitado fica anulado e o código não volta a ser usado. Erro de cor ou de tamanho: nova versão. `CORRIGIR` continua a aprovar o SKU com a correção registada. |
| Aviso de rejeição | **Feito**: o comercial recebe os códigos e o motivo, um aviso por lote. |
| Rejeição por engano | Não se desfaz: o mesmo código é recusado. Se for preciso, acrescentar uma operação do validador para levantar a rejeição, com motivo. |
| Critério para desligar a guardrail | Implementado como 200 nós de catálogo (`artigo_cor`) validados sem correção **e** 28 dias desde a última correção (ou desde o primeiro). Os números vêm do parecer A10; confirmar. `criterio_guardrail` só informa: `desligar_guardrail` não o exige, só as duas pessoas. |
| Molde (Q4, **decidido: global**, ADR-0002) | Molde global com o número seguinte (`proximo_molde`, lock consultivo), atribuído na geração se o pedido não tiver molde. Se a resposta for "molde por cliente", só muda `proximo_molde` e `garantir_molde`. |
| Prefixo XX | Vem do pedido de artigo (`prefixo_id`) ou, se faltar, do único `cliente_prefixo` do cliente. O comercial pode fixar o do pedido em "Corrigir artigo" (versão aprovada). A administração define os de cada cliente na página Clientes (PE-114). |
| Cor da linha | A geração exige `proposta_linha.cor` com 4 caracteres (CCCC). Falta decidir como a UI (PE-107) recolhe as duas cores. |
| `kn4` | Conta só SKUs com validação humana, por `gerado_em`; a janela é escolhida por quem consulta (painel, PE-118). |
| Cobertura | `registo.py` 93 %, `gerador.py` 95 %, `geracao.py` 97 %. |

### 3.2 PE-124 (adoção)

| Item | Nota |
| :--- | :--- |
| Pedidos recebidos | Escrevem-se à mão, por semana. Com o correio ligado (PE-301), podem contar-se a partir da triagem. |
| Personalizações | Não se importam: o comercial junta-as na proposta. |
| Estado de origem | Tudo entra como v1 em rascunho, mesmo o que o cliente já tinha recebido ou aprovado. |
| KPIs de tempo | Uma proposta importada conta o tempo a partir da importação, não do pedido original. |

## 4. Ambiente

- **`psycopg` bloqueado no Windows** pela política de controlo de aplicações (DLL do `pq`). Os testes correm em contentor: `docker compose --profile tests run --rm tests`. Como não há TI, aceitar o contentor como forma oficial de correr os testes localmente (ou desbloquear a DLL na política da máquina).
- **Docker Desktop** tem de estar a correr para os testes.
- **Python no Windows:** `Path.write_text` usa cp1252 por omissão e corrompe acentos. Usar sempre `encoding="utf-8"` (ou bytes). Já aconteceu uma vez em `authz.py` e foi corrigido.

### PE-201 e PE-202 (fila de comandos e API da Bridge, 2026-12-17)

Adiantados com uma Bridge falsa, antes do PE-004. Está tudo desligado pela flag `sage.escrita`.

| O que falta | Depende de |
| :--- | :--- |
| Fechar o contrato: níveis de artigo, texto das personalizações, campos da encomenda | PE-004 (empresa de testes do Sage) |
| Quem assina os comandos (KMS, D20): `assinador_do_ambiente` devolve sempre `SemAssinador` | Escolha do cofre |
| mTLS do dispositivo: exigir o certificado no proxy | Alojamento |
| Testes de contrato em C# | PE-203 |
| Criar o papel **superadmin**: só ele liga `sage.escrita` e `sage.documento_pela_api` (decidido em 2026-12-29). Até lá o comando recusa toda a gente | PE-008: definir quem é e que mais pode fazer |
| Anular a encomenda antiga numa alteração, ou a de uma proposta cancelada: a app só avisa | PE-206 |
| Validade do token da Bridge: 72 h, para aguentar um fim de semana desligado | Confirmar |
| Confirmar que `ARTIGOS.CODIGO` é único no Sage: o `--diagnostico` responde. É a última defesa contra duplicados (PE-211) | Primeira leitura real |

### PE-214, PE-215 e PE-401 a PE-404 (2026-12-28)

| O que falta | Depende de |
| :--- | :--- |
| Dono, plantão e contactos; cada runbook executado por quem não o escreveu | Lacatoni |
| Repetir a auditoria e o teste de carga no servidor real | Alojamento |
| Ligar as sugestões do LLM (`llm.assistido`): só foram testadas com o interpretador falso | Q13, modo shadow (PE-310) |
| Rever todos os meses ≥ 20 casos para o golden set (PE-404) | Sugestões em uso |
| Ativação por comercial e por intenção (PE-405); hoje a flag é geral | PE-310 |
