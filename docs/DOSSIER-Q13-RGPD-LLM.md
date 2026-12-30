# Dossier de decisão · Q13 · RGPD e fornecedor do LLM

**Para:** o responsável pelo tratamento de dados da Lacatoni (a identificar).
**Estado:** Q13 **aberta**. O modo sombra (F3, PE-310/313) **não arranca** sem as decisões abaixo.
**Contexto:** D16 aceita que o RGPD não condicione a escolha do LLM *nesta fase*; o risco tem de
ser aceite por quem responde pelo tratamento, com as condições mínimas da secção 5.D da arquitetura.

## 1. O que se pede
1. Indicar quem é o **responsável pelo tratamento** que aceita o risco e assina o registo.
2. Escolher o **fornecedor e o modelo** (secção 4) ou mandar usar um modelo local.
3. Confirmar as condições mínimas (secção 3) e quem as executa.

## 2. Que dados passam pelo LLM
| Dado | Presente? | Tratamento previsto |
| :--- | :--- | :--- |
| Corpo e assunto dos emails de clientes (clubes) | Sim | Enviado ao LLM para propor ação e resposta |
| Nomes e números de atletas, incluindo **menores** | Possível (listas de personalização) | **Pseudonimizar antes** do envio e repor depois |
| Assinaturas, moradas, IBAN | Possível | Removidos antes do envio |
| Histórico de outros clientes | Não | Nunca incluído no contexto |
| Anexos (PDF/CSV de pedidos) | Sim | Extração por regras quando possível; texto sem dados pessoais acima |

## 3. Condições mínimas antes do shadow (5.D)
- [ ] Contrato de subcontratante (art. 28.º RGPD) com o fornecedor.
- [ ] Tratamento na UE; **sem treino com os dados**; retenção zero ou mínima.
- [ ] Avaliação de impacto (AIPD) feita e arquivada.
- [ ] Pseudonimização de menores implementada e testada (a app ainda **não** a tem: PE-313).
- [ ] Procedimento de apagamento (art. 17.º) compatível com a retenção de 2 anos e a imutabilidade (anonimizar o conteúdo, manter o evento).
- [ ] Logs e traces sem dados pessoais; rate limit por remetente.
- [ ] Retenção: prompts e respostas do LLM 90 dias (exceto golden set); MIME e anexos 2 anos.

## 4. Opções de fornecedor (a validar com o responsável e o DPO/jurista)
| Opção | Vantagens | A confirmar |
| :--- | :--- | :--- |
| API de um fornecedor com região UE e DPA (ex.: Claude via nuvem com região UE, Azure OpenAI UE) | Qualidade, sem hardware | Região efetiva, cláusula de não treino, retenção zero, subcontratantes ulteriores |
| Modelo local/auto-alojado | Dados não saem da Lacatoni | Hardware (o servidor atual não tem GPU), qualidade em português, manutenção |
| Híbrido: regras e CSV sem LLM; LLM só para intenção | Menos dados enviados | Já previsto (pré-filtro por regras) |
| Gemini API, plano gratuito (em uso desde 2026-12-30, **só com emails inventados**) | Sem custos | **Não serve para emails de clientes:** os termos pedem que não se enviem dados pessoais e exigem o plano pago para disponibilizar a app a utilizadores na UE ([termos](https://ai.google.dev/gemini-api/terms)) |

A porta `InterpretadorMensagens` permite trocar de opção sem mexer no domínio.

## 5. Riscos a aceitar
- Fuga de dados pessoais de menores para o fornecedor se a pseudonimização falhar.
- Dependência de um subcontratante e das suas alterações de política.
- Mensagens interpretadas erradamente (mitigado: o LLM só propõe; nada é enviado sem aprovação humana, e o shadow não responde a clientes).

## 6. Registo da decisão (a preencher)
| Campo | Valor |
| :--- | :--- |
| Responsável pelo tratamento | |
| Fornecedor e modelo | |
| Região / DPA assinado em | |
| AIPD concluída em | |
| Risco aceite em (data e assinatura) | |
