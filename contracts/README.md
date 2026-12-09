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
