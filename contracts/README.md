# Contrato Bridge ↔ app (PE-012)

**Estado: RASCUNHO v0.** Só se fecha (v1) quando o PE-004 responder às 8 perguntas da sua
aceitação, porque o payload de `CRIAR_ENCOMENDA` depende dos campos que o Sage exige.
Tudo o que depende dessas respostas está marcado `x-pendente-pe004` nos ficheiros.

- [bridge.openapi.yaml](bridge.openapi.yaml): endpoints (lease, renovação, resultado, leituras, heartbeat).
- [comando.schema.json](comando.schema.json): envelope do comando assinado e payloads.
- [fixtures/](fixtures/): exemplos partilhados pelos testes de contrato em Python e C#.

Regras já decididas na arquitetura (4.3, 4.4, 5.E) e refletidas aqui: fencing por `lease_token`,
estado `INCERTO`, comandos assinados com anti-replay, `CRIAR_ENCOMENDA` só depois dos artigos
`CONFIRMADO`, taxonomia de erros transitório/definitivo/desconhecido.

## O que a app já cumpre (0.0.2-draft, PE-201/202)

A app tem a fila de comandos e estas rotas, testadas com uma Bridge falsa
([tests/sage_falso.py](../tests/sage_falso.py)). Está tudo desligado pela flag `sage.escrita`, e sem
quem assine (KMS, D20) não se cria nenhum comando. Antes de a ligar:

- **A fechar com o PE-004:** os níveis de artigo, onde se escreve o texto das personalizações (`valor`) e os campos da encomenda.
- **mTLS:** a app só verifica o token. O certificado do dispositivo tem de ser exigido no proxy, e ainda não está.
- **Anti-replay:** o `nonce` é do comando e repete-se quando ele volta à fila. A Bridge aceita o mesmo `nonce` só com um `lease_token` maior, e confirma sempre no Sage antes de escrever.
- **`nao_encontrados`:** a Bridge só o envia depois de a chamada COM em dúvida ter acabado. Antes disso, a repetição podia criar um segundo documento.
- **Token:** dura 72 h e roda-se em `/token`. Se o servidor estiver desligado mais tempo, a administração autoriza-o outra vez.
- **Anular encomendas** é o PE-206: até lá a app avisa quais se anulam à mão no Sage.
