# ADR-0002 · Molde global e artigo repetido reutiliza o SKU (Q4)

- **Estado:** Aceite · 2026-12-11 · Decisor: Diogo Amaral
- **Contexto:** o gerador precisa de saber se a sequência do molde é global ou por cliente, e o
  que fazer quando um artigo de uma época anterior volta a ser encomendado (D11/C13/C14 sugeriam
  um `AA` novo).
- **Decisão:**
  1. O molde (`012` no SKU) é **global**: o número seguinte da sequência do catálogo, atribuído
     na geração. Os dados reais mostram o mesmo molde com vários prefixos (`QC`, `TT`, `LC`).
  2. Um **artigo repetido reutiliza o SKU existente** (pesquisa obrigatória, C13). O `AA` fica o
     do ano em que o SKU foi criado e **nunca é recalculado**. SKUs novos recebem o `AA` do ano
     civil da aprovação (D11/C14, fuso de Lisboa).
- **Alternativas:** SKU novo por época (cumpre D11 à letra, mas duplica artigos no Sage e no
  catálogo); molde por cliente (sequências independentes, colisões entre clientes que partilham
  moldes).
- **Consequências:** o catálogo não cresce com repetições; o `AA` deixa de significar "ano da
  encomenda" para artigos reutilizados e passa a ser "ano de criação do SKU". D11 e C13 foram
  ajustados na arquitetura. Se o negócio mudar de ideias, só mudam a pesquisa (PE-109) e
  `garantir_sku` (PE-114); `proximo_molde` e `garantir_molde` mudam se o molde passar a ser por cliente.
