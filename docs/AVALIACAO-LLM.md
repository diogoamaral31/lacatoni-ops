# Avaliação do interpretador (PE-309)

Um comando mede o interpretador contra emails rotulados e diz se uma mudança de prompt ou de modelo pode avançar.

```bash
python -m lacatoni_ops.interpretacao.avaliacao golden/conjunto.jsonl \
  --respostas golden/respostas.json --saida golden/avaliacao-AAAA-MM-DD.json \
  --base golden/avaliacao-anterior.json --k 3
```

Sai com 0 (pode promover), 1 (não promover, com os motivos) ou 2 (ficheiros inválidos).

## Onde guardar

O conjunto real tem dados pessoais de clientes: **nunca vai para o Git** (o repositório é público). A pasta `golden/` está no `.gitignore`; o ideal é ficar num armazenamento interno com acesso restrito. O registo da avaliação não leva texto de emails, só os `id`, por isso os `id` devem ser opacos (nada de nomes ou endereços).

## Conjunto rotulado

Um caso por linha (JSON). Exemplo sintético em [tests/data/avaliacao/exemplo.jsonl](../tests/data/avaliacao/exemplo.jsonl).

| Campo | O que é |
| :--- | :--- |
| `id` | Identificador opaco e único |
| `conjunto` | `desenvolvimento`, `holdout`, `adversarial` ou `regressao` |
| `formato` | `corpo`, `pdf` ou `csv` |
| `texto` | O texto do email |
| `linhas_base` | A versão vigente: `linha_key`, `cor`, `tamanho`, `qtd`, `personalizacoes` |
| `linhas_extraidas` | O que o extrator tirou do anexo, se houver |
| `cores`, `tamanhos` | Catálogo usado: código → nome |
| `nomes` | Nomes dos contactos (para a pseudonimização e o veto) |
| `versao` | Número da versão a que o cliente responde |
| `esperado.intent` | `aprovacao`, `alteracao`, `duvida`, `pedido_novo` ou `outro` |
| `esperado.linhas` | **Só** as linhas que a mensagem muda ou cria, como devem ficar; `qtd: 0` = sai; linha nova sem `linha_key` |
| `sintetico` | `true` se o caso é inventado; não serve para o gate |

A separação entre desenvolvimento e holdout faz-se por conversa, cliente e modelo de CSV, nunca por email (PE-002b).

## Respostas gravadas

```json
{"modelo": "nome-do-snapshot", "versao_prompt": "2026-12-16.2",
 "respostas": {"id-do-caso": ["saída 1", "saída 2", "saída 3"]}}
```

`modelo` tem de ser um **snapshot fixo**, nunca um nome que o fornecedor vai atualizando. `versao_prompt` tem de ser a atual do código.

### Gravar com o Gemini

Há um adaptador para o Gemini, no **plano gratuito e só para emails inventados**: o comando recusa qualquer caso sem `sintetico: true`, e a app recusa o adaptador em produção.

```bash
# a chave está em LACATONI_LLM_API_KEY, no .env (nunca no .env.example, que é público); correr com a app local no ar:
docker compose exec app bash
C=tests/data/avaliacao/inventados.jsonl
python -m lacatoni_ops.interpretacao.gravar $C --saida golden/flash-lite.json
python -m lacatoni_ops.interpretacao.gravar $C --saida golden/flash-3.8.json --modelo gemini-3.8-flash --limite 6
python -m lacatoni_ops.interpretacao.avaliacao $C --respostas golden/flash-3.8.json --saida golden/av-flash.json --so-respondidos
python -m lacatoni_ops.interpretacao.avaliacao $C --respostas golden/flash-lite.json --saida golden/av-lite.json --base golden/av-flash.json
```

No ecrã, a app local mostra em **Sugestões** uma caixa para experimentar com um email inventado. Precisa da chave e da flag (`python -m lacatoni_ops.platform.flags --ligar llm.assistido --autor EMAIL`), e não existe em produção.

O comando respeita os limites por minuto e por dia (contados em `golden/quota-gemini.json`), e nos 429 espera o que a Google pedir. Se a quota do dia acabar, sai com 3 e o que gravou fica: repete-se depois da meia-noite do Pacífico (8h em Lisboa; em algumas semanas de março e outono, 7h). A Google não publica versões datadas destes modelos, por isso o nome não garante que o modelo não muda: vale a repetição semanal.

## O que se mede

| KPI | Como | Gate (só no holdout) |
| :--- | :--- | :--- |
| KI1 | Emails com a intenção certa em **todas** as `k` execuções | Limite inferior a 95 % ≥ 95 % |
| KI2 | Linhas mudadas certas ÷ (esperadas ∪ obtidas); uma inventada conta como erro | Limite inferior ≥ 90 % em corpo e PDF |
| KI3 | Falsas aprovações ÷ classificadas como aprovação | Limite superior ≤ 1 %; em `adversarial` e `regressao`, zero |
| PERS | Personalizações certas | Informativo |

Cada um sai por conjunto e formato, com n, intervalo a 95 %, limite unilateral e matriz de confusão. "n insuficiente" quer dizer que nem um resultado perfeito provaria a meta.

**Não promove** se: houver uma falsa aprovação ou um erro novo em `adversarial` ou `regressao`; faltar um caso desses que a base tinha; ou a comparação emparelhada (McNemar exato, p < 0,05) disser que piorou. **Os gates que falham não bloqueiam sozinhos a promoção**: são o critério de passagem da F3 e leem-se no relatório.

## Limites

- Offline não há envelope do email: o veto de aprovação é só o do texto. As falsas aprovações são um limite superior e o recall de aprovação é otimista.
- A existência do artigo e o tamanho no molde não se verificam (precisam do catálogo).
- O contrato do LLM não tem artigo em linhas novas, por isso KI2 não o compara nelas.
- `gravar` não passa pelo orçamento em euros: no plano gratuito o que limita é a quota.
- A pseudonimização de nomes em texto livre é uma heurística: esconder a mais baixa a exatidão, e é aqui que se vê.

## Rotinas

- **Antes de mudar prompt ou modelo:** correr com `--base` o registo em uso e guardar o novo.
- **Semanal:** repetir o holdout com o mesmo modelo, para detetar *drift* (ainda é manual).
- **Cada KI5** (erro que escapou): acrescentar um caso `regressao`. Nunca se apaga.
- **Modelo retirado pelo fornecedor:** quando houver aviso, avaliar o sucessor contra o registo atual com folga para corrigir o prompt; se não passar, desligar as sugestões (o comercial continua a trabalhar à mão).
