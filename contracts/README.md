# Contrato escritor do Sage ↔ app (PE-012)

**Estado: RASCUNHO v0, revisto pelo [ADR-0006](../docs/adr/0006-sage-so-na-faturacao.md) (2026-12-22).**

O que mudou com o ADR-0006:

- **Quem executa:** um processo Python na rede da Lacatoni (o *escritor*), que escreve no Sage por SQL com a mesma
  ligação das leituras (`SAGE_CONN_STR`). Deixa de haver Bridge em C# e API COM. A app continua sem acesso ao Sage.
- **Quando:** só na faturação. Antes disso nada vai para o Sage.
- **O quê:** `CRIAR_ARTIGO` por `INSERT` em `ARTIGOS`. `CRIAR_ENCOMENDA` **não se executa por SQL** (assinatura dos
  documentos certificados, ver o ADR); só existe para a opção B (API do Sage). `ANULAR_ENCOMENDA` deixa de ser preciso
  no caminho normal.
- **Antes de escrever:** correr `python -m lacatoni_ops.sage --diagnostico` (só lê) e preencher o que está marcado
  `x-pendente-esquema` com as colunas obrigatórias de `ARTIGOS`.

Os endpoints não mudam: o escritor usa a mesma API (lease, renovação, resultado, leituras, heartbeat). Onde os
ficheiros dizem "Bridge", leia-se "escritor". Tudo o que dependia das respostas do PE-004 está marcado
`x-pendente-pe004`; com o ADR-0006 só se mantém o que afeta `CRIAR_ARTIGO`.

- [bridge.openapi.yaml](bridge.openapi.yaml): endpoints (lease, renovação, resultado, leituras, heartbeat).
- [comando.schema.json](comando.schema.json): envelope do comando assinado e payloads.
- [fixtures/](fixtures/): exemplos partilhados pelos testes de contrato.

## O escritor, em SQL

- Uma transação curta por comando: `SELECT` para ver se o código já existe; se existir **com a mesma descrição**,
  confirma sem escrever (idempotência); se existir com outra, é um erro **definitivo** (colisão de SKU, KN3); se não
  existir, `INSERT` e `COMMIT`.
- Erros de rede ou de bloqueio antes do `COMMIT`: **transitório**. A ligação cai depois do `COMMIT` enviado e sem
  resposta: **resultado desconhecido** (`INCERTO`); a leitura seguinte de artigos resolve-o.
- Só escreve fora das janelas em que o Sage está carregado (ver a análise do servidor) e nunca no pico sem acordo.
- Conta: a recomendação é uma conta só com `INSERT`/`SELECT` em `ARTIGOS`. Enquanto for a `sa`, o código do escritor
  só aceita um `INSERT INTO dbo.ARTIGOS` e `SELECT`s, como a leitura só aceita `SELECT`.

Regras já decididas na arquitetura (4.3, 4.4, 5.E) e refletidas aqui: fencing por `lease_token`,
estado `INCERTO`, comandos assinados com anti-replay, `CRIAR_ENCOMENDA` só depois dos artigos
`CONFIRMADO`, taxonomia de erros transitório/definitivo/desconhecido.

## O que a app já cumpre (0.0.2-draft, PE-201/202)

> Escrito para a Bridge COM. Continua válido para a API; a parte do COM e do `nao_encontrados` aplica-se ao escritor SQL da mesma forma ("chamada em dúvida" = `COMMIT` sem resposta).

A app tem a fila de comandos e estas rotas, testadas com uma Bridge falsa
([tests/sage_falso.py](../tests/sage_falso.py)). Está tudo desligado pela flag `sage.escrita`, e sem
quem assine (KMS, D20) não se cria nenhum comando. Antes de a ligar:

- **A fechar com o PE-004:** os níveis de artigo, onde se escreve o texto das personalizações (`valor`) e os campos da encomenda.
- **mTLS:** a app só verifica o token. O certificado do dispositivo tem de ser exigido no proxy, e ainda não está.
- **Anti-replay:** o `nonce` é do comando e repete-se quando ele volta à fila. A Bridge aceita o mesmo `nonce` só com um `lease_token` maior, e confirma sempre no Sage antes de escrever.
- **`nao_encontrados`:** a Bridge só o envia depois de a chamada COM em dúvida ter acabado. Antes disso, a repetição podia criar um segundo documento.
- **Token:** dura 72 h e roda-se em `/token`. Se o servidor estiver desligado mais tempo, a administração autoriza-o outra vez.
- **Anular encomendas** é o PE-206: até lá a app avisa quais se anulam à mão no Sage.
