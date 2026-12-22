# lacatoni-ops

Pré-encomenda Lacatoni: propostas versionadas, geração de SKUs e escrita no Sage 100c.
Arquitetura: [docs/ARQUITETURA-PRE-ENCOMENDA.md](docs/ARQUITETURA-PRE-ENCOMENDA.md) · Tickets: [docs/TICKETS.md](docs/TICKETS.md)

## Desenvolvimento

```bash
docker compose up -d db                      # Postgres em localhost:5433
docker compose --profile tests run --rm tests  # ruff + mypy + pytest (como no CI)
docker compose --profile e2e run --rm e2e      # a interface no Chromium (não ao mesmo tempo que os testes: mesma base)
```

Os testes correm em contentor porque, em algumas máquinas Windows, a política de controlo de
aplicações bloqueia a DLL do `psycopg`. Com `LACATONI_TEST_DATABASE_URL` definida e `psycopg`
funcional, `pytest` corre diretamente.

- `src/lacatoni_ops/{comercial,catalogo,design,comunicacao,sage}`: módulos de domínio. O grafo de
  dependências está em `tests/unit/test_architecture.py` e é verificado no CI.
- `src/lacatoni_ops/kernel`: eventos de domínio partilhados. `platform`: BD, migrations, fila, flags.
- `migrations/*.sql`: aplicadas por ordem; uma migration já aplicada nunca se edita.
- Nenhum dado real de clientes ou segredo no Git.

## Painel de acompanhamento

Abrir `frontend/index.html` no browser (duplo clique; sem build nem servidor). Os dados estão em `frontend/dados.js` e atualizam-se à mão no fim de cada lote.

## Correr a app (desenvolvimento)

```
docker compose up app        # base de dados + seed de demonstração + API e FE em http://localhost:8000
```

Entra escolhendo um utilizador (Ana/Rui comerciais, Marta design, Paulo validador de SKUs, Admin). O login de
desenvolvimento só existe com `LACATONI_DEV_LOGIN=1` (já definido no compose); o login real (palavra-passe, e app autenticadora para a administração) é o ADR-0005. A app usa a base
`lacatoni_app`, separada da dos testes. Para recomeçar do zero:
`docker compose exec db psql -U lacatoni -d postgres -c "DROP DATABASE lacatoni_app"` e `docker compose restart app`.
API documentada em `/api/docs`. O FE está em `frontend/app/` (sem build).
