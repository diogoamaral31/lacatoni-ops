# PE-124 · Arranque do piloto com os comerciais

Para quem administra a app. O guia dos comerciais está na própria app, na página **Ajuda**.

## Por decidir antes de começar

| Decisão | Resposta |
| :--- | :--- |
| Comerciais que começam | |
| Dono do suporte durante o piloto | |
| Canal de dúvidas | |
| Dia de arranque (fora do pico, dez–jan) | |
| Quem conta os pedidos recebidos todas as semanas | |

Pôr o dono e o canal em `LACATONI_SUPORTE` (texto livre, por exemplo `Grupo de WhatsApp «Piloto», das 9h às 18h`). Aparece no topo da página Ajuda. Não vai para o Git: o repositório é público.

## 1. Preparar

1. Criar os comerciais em **Utilizadores**, com o papel Comercial. A importação encontra-os pelo email.
2. Confirmar que os clientes e os artigos do Sage já estão na app ([DEPLOY.md](../DEPLOY.md)).

## 2. Fazer a lista das propostas em curso

1. Em **Arranque**, descarregar o modelo CSV e abri-lo no Excel.
2. Cada comercial junta **todas** as suas propostas em aberto, com uma linha por artigo. As linhas da mesma proposta levam a mesma `referencia`.
3. As que não vale a pena trazer também entram na lista, com o motivo em `fora` (por exemplo «já está em produção»). Basta uma linha com a referência, o cliente e o motivo.

| Coluna | O que leva |
| :--- | :--- |
| `referencia` | Um nome único para a proposta, por exemplo o número do orçamento |
| `cliente` | Código do Sage, ou o nome exato se não houver dois iguais |
| `comercial` | Email do comercial na app |
| `artigo` | Código de 15 caracteres, se o artigo já existir. A cor e o tamanho vêm do código |
| `descricao`, `cor`, `tamanho` | Só para um artigo novo. A cor são dois códigos seguidos (`AZBR`) |
| `quantidade`, `preco` | Preço por unidade, com vírgula: `12,50` |
| `fora` | Motivo de ficar de fora |

**A lista tem nomes de clientes e preços:** não a pôr no Git nem em chats.

## 3. Importar

1. Em **Arranque**, escolher o ficheiro e pré-visualizar. Os erros indicam a linha.
2. Importar. As propostas sem erros entram; as outras ficam por corrigir.
3. Corrigir o ficheiro e importá-lo outra vez, inteiro. As que já entraram não se repetem.
4. Está completo quando a pré-visualização não mostra erros e todas as referências aparecem em «Propostas tratadas».

Cada proposta entra como **v1 em rascunho**, mesmo que já tenha sido enviada ao cliente. O comercial confirma as linhas, junta as personalizações e envia-a pela app. Nada segue para o cliente com a importação.

Uma proposta que ficou de fora pode entrar mais tarde, com a mesma referência e o campo `fora` vazio. Uma importada por engano cancela-se na própria proposta.

## 4. Formação (cerca de 45 minutos, até 5 pessoas)

1. Entrar e ver a página Ajuda (5 min).
2. Criar uma proposta com um artigo existente e enviá-la, na versão de testes (15 min).
3. Pedir um artigo novo e a maquete; registar um pedido de alteração do cliente (15 min).
4. Cada comercial abre uma proposta sua que foi importada e confirma as linhas (10 min).

| Comercial | Data da formação |
| :--- | :--- |
| | |

## 5. Rever o uso todas as semanas

1. À segunda-feira, contar os pedidos de clientes recebidos na semana anterior por **todos** os canais (email, telefone, WhatsApp).
2. Escrever o número em **Arranque**, em «Uso por semana». A app divide as propostas criadas por esse número; as importadas não contam.
3. Se a percentagem descer, perguntar a quem criou menos propostas o que o fez sair da app, e registar a causa.

Depois de registada a primeira semana, a administração recebe um alerta se faltar a última semana completa. Quando o correio estiver ligado, a contagem pode passar a ser automática.
