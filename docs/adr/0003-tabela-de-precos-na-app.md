# ADR-0003 · Tabela de preços mantida na app (Q6, fecha o ADR-12)

- **Estado:** Aceite · 2026-12-11 · Decisor: Diogo Amaral
- **Contexto:** o orçamento é a v1 da proposta e precisa de preços por artigo e escalão de
  quantidade. A tabela existe (D14), mas faltava dizer onde se mantém depois de carregada.
- **Decisão:** a tabela vive **na app** (`tabela_preco`, `preco`), carregada por **importação de
  ficheiro** com pré-visualização. Cada importação regista o hash do ficheiro e quem a fez; os
  preços têm vigência por escalão de quantidade, sem sobreposição (garantido pela base de dados).
  O preço aplicado fica na linha da versão, por isso uma importação posterior não altera
  propostas já enviadas.
- **Alternativas:** manter no Sage 100c (a app só lê; depende da empresa de testes do Sage e
  da leitura de tabelas de preço, ainda por validar).
- **Consequências:** é preciso manter a tabela atualizada por importação (responsável: quem
  gere preços na Lacatoni). Uma futura sincronização com o Sage pode substituir a importação
  sem mudar o modelo, porque as linhas já guardam o preço aplicado (`preco_unit`, `preco_tabela_id`).
