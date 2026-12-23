# ADR-0006 · O Sage só recebe dados na faturação, e escreve-se por SQL (PE-012)

- **Estado:** Aceite · 2026-12-22 · Decisor: Diogo Amaral
- **Substitui em parte:** o desenho da Bridge em C# com a API COM (arquitetura 4.3/4.4) e o momento de registo
  "na aprovação" (A1, `a_registar_sage`).

## Contexto

- Esta app é a **camada por cima do Sage**: guarda tudo (propostas, versões, maquetes, SKUs, aprovações, produção). O
  Sage, que é o software certificado, recebe só o que precisa para faturar. A ideia nunca foi abandonada; a dúvida Q1
  ("empresa de testes") existe apenas para testar **escritas** sem tocar na base real.
- A app passa a ser a **app de gestão de produção**. O `gestao-producao-lacatoni` vai ser descontinuado (responde à Q12
  na parte "onde fica o módulo de produção": fica aqui).
- Os projetos atuais (`sage_con`, `gestao-producao-lacatoni`) só leem o Sage, por SQL direto com `SAGE_CONN_STR`
  (pyodbc, instância `sage2018`, base `CLAREZA_1GCO`). Vão passar a escrever pela mesma via.

## Decisão

1. **Momento:** nada se escreve no Sage antes da faturação. Antes disso não há encomendas provisórias no Sage, por
   isso também não há anulações (o C04 e o `ANULAR_ENCOMENDA` deixam de ser precisos no caminho normal).
2. **Via:** SQL direto, com a mesma ligação das leituras. Quem escreve é um processo Python na rede da Lacatoni (o
   **escritor**), não a app: a app continua sem acesso ao Sage e só entrega comandos pela API da fila que já existe
   (lease, `lease_token`, resultado, leituras, heartbeat; [contrato](../../contracts/README.md)). Deixa de ser precisa uma
   Bridge em C#.
3. **O quê:**
   - **Artigos novos** (SKUs): `INSERT` em `ARTIGOS`. São dados mestres, sem assinatura fiscal.
   - **O documento de faturação:** **não por `INSERT`** (ver problema 1). Fica por escolher entre as opções abaixo,
     depois do diagnóstico.

## Problemas específicos da escrita por SQL

1. **Assinatura dos documentos (o principal).** O software certificado assina cada fatura, nota de crédito, guia e
   documento de conferência que se possa entregar ao cliente: hash encadeado com a chave privada do Sage, e ATCUD.
   Um documento inserido por SQL não tem hash válido. Quebra a cadeia da série, o SAF-T sai com erros e põe em causa a
   certificação. **Faturas nunca por SQL.** As encomendas (ENC) podem estar na mesma situação: confirma-se com o
   diagnóstico (`python -m lacatoni_ops.sage --diagnostico`), que vê se o `DOCGCCAB` tem colunas de hash/ATCUD
   preenchidas nos ENC.
2. **Numeração.** As séries não podem ter buracos nem repetidos. Um `INSERT` concorrente com alguém a faturar no Sage
   pode gerar os dois.
3. **O que o Sage faz e o SQL salta:** totais, IVA, descontos, stocks e reservas, contas correntes, tabelas auxiliares
   (`CLDOCGC`, registos internos). Muitas regras estão no programa, não na base.
4. **Esquema não documentado:** colunas obrigatórias e valores por omissão de `ARTIGOS` são desconhecidos, e podem mudar
   numa atualização do Sage. O parceiro Sage pode recusar suporte a uma base escrita por fora.
5. **Conta `sa`:** escreve em tudo. Recomenda-se uma conta só com `INSERT` em `ARTIGOS` para o escritor (decisão do
   Diogo; para as leituras ficou a conta atual).
6. **Testes:** só numa **cópia** da base, numa instância separada. É isto a "empresa de testes" da Q1.

## Opções para o documento de faturação

| Opção | Como | Prós | Contras |
| :--- | :--- | :--- | :--- |
| **A. Recomendada agora** | A app marca a encomenda "pronta a faturar" com as linhas, preços e cliente; o escritor cria os artigos que faltam; uma pessoa cria a fatura no Sage (importação de documentos do Sage, se existir, ou à mão) | Assinatura e numeração ficam com o Sage; começa já | Passo humano por fatura |
| B. API do próprio Sage | O escritor chama a API COM/SDK do Sage 100c, que assina | Sem passo humano | Licença da API e parceiro; é a parte da Q1 que continua em aberto |
| C. `INSERT` da fatura | — | — | **Rejeitada:** problema 1 |

## Consequências

- ~~O código atual enfileira os comandos na **aprovação** (PE-201).~~ **Feito (2026-12-23):** a proposta aprovada e
  codificada passa a `em_producao` e ganha uma encomenda de produção na mesma transação; quando tudo está embalado
  passa a `a_registar_sage` ("pronta a faturar") e só aí nascem os comandos. A escrita continua desligada (flag
  `sage.escrita`).
- Opção A por omissão: a fila só leva `CRIAR_ARTIGO`. A pessoa que cria a fatura no Sage regista-a na proposta
  ("Registar fatura", papéis planeamento e administração), ou a leitura de encomendas encontra-a pela referência
  `LAC-P-…/n`. A flag `sage.documento_pela_api` liga a opção B (também `CRIAR_ENCOMENDA`).
- Cancelar só até `em_producao` (a encomenda de produção fica suspensa com o motivo); pronta a faturar já não se
  cancela, só depois de pedir alteração (C04).
- O escritor SQL está em `python -m lacatoni_ops.sage --escrever`: só `SELECT` e um `INSERT` parametrizado em
  `dbo.ARTIGOS`, com as colunas obrigatórias em `SAGE_ARTIGOS_COLUNAS` (do diagnóstico). Testado contra um SQLite;
  ainda não correu contra nenhum Sage. Falta verificar a assinatura dos comandos (chave pública do KMS, D20) e a
  janela de escrita fora das horas de carga.
- `CRIAR_ENCOMENDA` mantém-se no contrato só para a opção B; com a opção A o escritor só recebe `CRIAR_ARTIGO`.
- Os KPIs KN1 (anulações pré-aprovação) e KN5 passam a ser 0 por construção dentro do âmbito da app; continuam a medir-se
  pela leitura do Sage para a baseline.
