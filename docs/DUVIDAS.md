# Dúvidas e decisões (Qx)

Registo das questões abertas e das respostas. Fonte: secção 9 de
[ARQUITETURA-PRE-ENCOMENDA.md](ARQUITETURA-PRE-ENCOMENDA.md) e [TICKETS.md](TICKETS.md).
Atualizado em 2026-12-22.

| Q | Questão | Estado | Resposta / próximo passo | Afeta |
| :--- | :--- | :--- | :--- | :--- |
| **Q4** | Molde global ou por cliente? Artigo repetido mantém o SKU ou ganha `AA` novo? | ✅ Decidido 2026-12-11 | Molde **global**. Artigo repetido **reutiliza o SKU** e mantém o `AA` de criação. Contradizia D11/C13/C14 à letra; textos ajustados. [ADR-0002](adr/0002-molde-global-e-sku-reutilizado.md) | PE-102, PE-109, PE-114 |
| **Q6** | Onde se mantém a tabela de preços depois de carregada? | ✅ Decidido 2026-12-11 | **Na app**, por importação de ficheiro. Fecha o ADR-12. [ADR-0003](adr/0003-tabela-de-precos-na-app.md) | PE-106 |
| **Q10** | Quem aprova os SKUs enquanto a guardrail estiver ativa? | ✅ Decidido 2026-12-11 | Papel **`validador_sku`**, atribuível na administração. [ADR-0004](adr/0004-validador-sku.md) | PE-115 |
| **Q13** | Quem é o responsável pelo tratamento que aceita o risco do D16 e que fornecedor/modelo de LLM se usa? | ⏳ **Aberta** | Não é decisão técnica: cabe ao responsável pelo tratamento da Lacatoni. Dossier pronto para ele: [DOSSIER-Q13-RGPD-LLM.md](DOSSIER-Q13-RGPD-LLM.md). **Sem resposta, o shadow (F3) não arranca.** | PE-310, PE-313 |
| **Q1** | Versão do Sage 100c, parceiro Sage e empresa de testes | 🔶 Parcial 2026-12-22 | A app **é a camada por cima do Sage**: guarda tudo, e o Sage recebe só o necessário para faturar, **só na faturação**. Escreve-se por SQL como nas leituras (`SAGE_CONN_STR`); faturas nunca por SQL (assinatura). A "empresa de testes" é só uma **cópia da base** para testar as escritas. Falta: correr `python -m lacatoni_ops.sage --diagnostico` e montar a cópia. [ADR-0006](adr/0006-sage-so-na-faturacao.md) | PE-012, PE-201, F2 |
| **Q12** | Onde estão `arquitetura-producao-lacatoni.md` e o módulo de produção | 🔶 Parcial 2026-12-22 | **Esta app passa a ser a de gestão de produção**; o `gestao-producao-lacatoni` vai ser descontinuado. Falta: o que da app atual se traz para cá, e quando. [ADR-0006](adr/0006-sage-so-na-faturacao.md) | PE-210, estado "pronta a faturar" |
| **Login** | Método de login sem Microsoft 365 | ✅ Decidido 2026-12-22 | Login próprio; 2FA com app autenticadora só para a administração. [ADR-0005](adr/0005-login-proprio.md) | PE-008 |

## Confirmações pendentes que dependem destas decisões
- Q4: confirmar com o negócio que o `AA` de um SKU reutilizado pode ser o do ano de criação (ver ADR-0002).
- Q10: atribuir o papel `validador_sku` a pelo menos uma pessoa antes das primeiras aprovações com artigos novos.
- Q13: identificar o responsável pelo tratamento; só depois escolher fornecedor, assinar o DPA e fazer a AIPD.

## Outras questões ainda abertas (resumo)
| Q | Questão | Dono |
| :--- | :--- | :--- |
| Q8 | Modelo comum de CSV dos clientes (por omissão: mapeamento por cliente) | Comerciais |
| Q14 | Volume de emails fora do pico | Diogo (medir na S1) |
| Q15 | Campo pesquisável para a referência externa no Sage e anulação por API | Spike PE-004 |
