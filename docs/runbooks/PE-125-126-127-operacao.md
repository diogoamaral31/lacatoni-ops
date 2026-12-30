# Operação: entrega, observabilidade e segredos (PE-125, PE-126, PE-127)

## 1. Entrega (PE-125)
- **Imagem:** `Dockerfile` (utilizador sem privilégios, `HEALTHCHECK` em `/healthz`). Constrói-se no workflow `cd.yml`.
- **Ambientes:** dev (`docker-compose.yml`), staging e produção (`deploy/docker-compose.prod.yml`, segredos em ficheiros).
- **Fluxo:** tag `v*` → imagem → verificações (`migracoes_seguras`, janela de pico) → staging (automático) → produção (ambiente GitHub com aprovação manual).
- **Deploy:** `deploy/deploy.sh <imagem:tag> [--janela <ref>]`. Corre as guardas dentro da imagem, migra, arranca a app **e o worker** e espera `/readyz`; **se falhar volta à imagem anterior** (guardada em `deploy/.imagem-atual`).
- **Migrações expand/contract:** `python -m lacatoni_ops.platform.migracoes_seguras` recusa DROP, RENAME, mudança de tipo, `SET NOT NULL`, `TRUNCATE`, `DELETE` sem `WHERE` e `ADD COLUMN NOT NULL` sem `DEFAULT`. Só passam num ficheiro `NNNN_contract_*.sql` com o comentário `-- contract: <motivo>`, e nunca no pico. A regra vale da 0013 em diante (as anteriores correram antes de haver dados); um ficheiro sem prefixo `NNNN_` também é recusado, porque o migrador aplica qualquer `*.sql`. Os blocos `DO` são recusados (SQL dinâmico não verificável).
- **Pico (dez–jan):** `python -m lacatoni_ops.platform.janela` bloqueia deploy e migração sem `--janela <referência>` (letras, dígitos e `._#/-`, até 64 caracteres). O mês conta-se em Lisboa. O `cd.yml` só corre se o CI passar e passa as entradas por variáveis de ambiente.
- **Antes de migrar em produção:** ensaiar a migração numa cópia (`pg_dump` → base temporária → `python -m lacatoni_ops.platform.migrate`).

## 2. Observabilidade (PE-126)
- **Logs:** uma linha JSON por evento (`lacatoni.web`), com `id_pedido`, método, **modelo da rota** (nunca o URL com valores), estado e duração. Texto livre passa por `ocultar_pii` (email, telefone, IBAN, NIF). Exceções registam só o tipo. O log de acesso do uvicorn está desligado (`--no-access-log`) porque traz a query string; o `X-Request-ID` vai em todas as respostas, incluindo os 500. Não há traces distribuídos (só o `X-Request-ID`).
- **Saúde:** `GET /healthz` (vivo, sem base de dados) e `GET /readyz` (base de dados e migrações aplicadas; 503 se faltar alguma; os nomes em falta vão para o log, não para a resposta). Usar `/readyz` no balanceador e `/healthz` no *uptime* externo.
- **Métricas:** `GET /metrics` (Prometheus), com `Authorization: Bearer $LACATONI_METRICS_TOKEN` (também por `LACATONI_METRICS_TOKEN_FILE`); sem token configurado devolve 404. Com a base em baixo responde na mesma, com `lacatoni_db_up 0`. Em produção `/api/docs` e `/api/openapi.json` estão desligados.
- **Alertas:** `GET /api/alertas` (administração) e a gauge `lacatoni_alertas_ativos`: worker sem terminar um ciclo há mais de 15 min (`worker_parado`), fila parada (>15 min), jobs falhados ou com lease expirado, ≥5 erros 5xx nos últimos 15 min (janela deslizante; limpa-se sozinho), notificações falhadas e credenciais a expirar (`LACATONI_CREDENCIAIS_EXPIRAM="graph=2027-03-01,sage=2027-06-30"`: aviso a 30 dias, crítico a 7).
- **Por configurar fora do código:** sonda de *uptime* externa sobre `/healthz`, regras de alerta no Prometheus/Alertmanager (ou equivalente) e o canal de plantão ([PE-214](PE-214-incidentes.md)). O alerta `worker_parado` tem de ser vigiado de fora: é o worker que entrega os avisos.

- **Proteção dos pedidos (PE-215):** todas as respostas levam os cabeçalhos de segurança (CSP sem scripts embutidos no HTML: usar sempre `addEventListener`, nunca `onclick="…"`), os corpos têm limite de tamanho por rota e as consultas da web param aos 30 s.

## 3. Segredos (PE-127)
- Os segredos entram por ficheiro montado pelo cofre (`NOME_FILE=/run/secrets/nome`) ou, só em desenvolvimento, por variável. Só `LACATONI_ENV=dev` ou `test` dispensam as regras de produção (qualquer outro valor, ou a variável em falta, conta como produção). Em produção a app **recusa arrancar** com `LACATONI_DEV_LOGIN=1`, `LACATONI_SAGE_VERIFICADO=1`, a palavra-passe de desenvolvimento na base de dados ou um `LACATONI_STORAGE_SECRET` ou `LACATONI_2FA_SECRET` ausente, curto ou conhecido.
- **Chave do 2FA (`LACATONI_2FA_SECRET`, ADR-0005):** os segredos da app autenticadora derivam dela. Não tem rotação sem impacto: trocá-la obriga cada administrador a configurar o 2FA outra vez (`python -m lacatoni_ops.platform.utilizadores --repor-2fa EMAIL`). Trocar só se tiver sido exposta.
- **Rotação sem downtime** (exemplo, `LACATONI_STORAGE_SECRET`): 1) pôr o valor atual em `LACATONI_STORAGE_SECRET_ANTERIOR`; 2) pôr o novo em `LACATONI_STORAGE_SECRET`; 3) nada a reiniciar: a app lê os segredos a cada pedido (em produção, montar o ficheiro `storage_secret_anterior` do compose); 4) passados os 5 minutos de validade dos URLs, retirar o `_ANTERIOR`.
- **Chave dos comandos para o Sage (D20):** não existe na app. A porta `AssinadorComandos` pede a assinatura ao cofre/KMS; sem KMS (`SemAssinador`) falha de forma explícita. Entra com o PE-201.
- **Git:** o workflow `ci.yml` corre o gitleaks. Um segredo que tenha estado em Git considera-se comprometido: rodar e limpar o histórico.

## 4. Worker (PE-117, PE-311)
- **O que faz:** um ciclo a cada `LACATONI_WORKER_INTERVALO_S` (60 s; mínimo 5): entrega as notificações e apaga o que passou a retenção (MIME e anexos 2 anos; sugestões 90 dias, exceto golden set). Com `LACATONI_IMAP_HOST`, também lê o correio. **Ainda não chama o LLM** (Q13).
- **Arranque:** serviço `worker` em `docker-compose.yml` e em `deploy/docker-compose.prod.yml` (mesma imagem e segredos da app); à mão, `python -m lacatoni_ops.worker`. Em produção recusa arrancar com a mesma configuração inválida que a app.
- **Várias réplicas:** um lock na base deixa correr um ciclo de cada vez.
- **Falhas:** cada passo é independente e fica no log (`passo do worker falhou`). A entrega repete com espera de 1, 2, 4 e 8 minutos e desiste à 5.ª tentativa; vigiar os alertas de notificações falhadas e de notificações por enviar há mais de 15 min em `/api/alertas`.
- **Retenção:** o apagamento é irreversível; as cópias de segurança (PE-212) guardam os dados até expirarem.

