#!/usr/bin/env bash
# Publica uma imagem, verifica a saúde e volta à anterior se falhar (rollback).
# Uso: deploy/deploy.sh <imagem:tag> [--janela <referência>]
# Requer: SECRETS_DIR, docker compose. Guarda a imagem em curso em deploy/.imagem-atual.
set -euo pipefail
cd "$(dirname "$0")/.."

IMAGEM="${1:?uso: deploy.sh <imagem:tag> [--janela <referência>]}"
JANELA=""
if [ "${2:-}" = "--janela" ]; then
  JANELA="${3:?falta a referência da janela}"
  [[ "$JANELA" =~ ^[A-Za-z0-9._#/-]{1,64}$ ]] || { echo "referência de janela inválida" >&2; exit 2; }
fi
ESTADO=deploy/.imagem-atual
COMPOSE=(docker compose -f deploy/docker-compose.prod.yml)
URL="${HEALTH_URL:-http://127.0.0.1:8000}"

# As verificações correm dentro da imagem nova, para o servidor não precisar de Python.
corre() { IMAGE="$IMAGEM" "${COMPOSE[@]}" run --rm --no-deps -T app "$@"; }

# 1. nada de deploys no pico sem janela acordada (PE-125)
IMAGE="$IMAGEM" "${COMPOSE[@]}" pull app
if [ -n "$JANELA" ]; then corre python -m lacatoni_ops.platform.janela --janela "$JANELA"
else corre python -m lacatoni_ops.platform.janela; fi

# 2. as migrações têm de ser expand/contract
corre python -m lacatoni_ops.platform.migracoes_seguras

ANTERIOR=""
[ -f "$ESTADO" ] && ANTERIOR="$(cat "$ESTADO")"

saudavel() {  # 40 tentativas de 3 s
  for _ in $(seq 1 40); do
    if curl -fsS "$URL/readyz" >/dev/null 2>&1; then return 0; fi
    sleep 3
  done
  return 1
}

# 3. migrar com a imagem nova (idempotente) e arrancar
corre python -m lacatoni_ops.platform.migrate
IMAGE="$IMAGEM" "${COMPOSE[@]}" up -d app worker

if saudavel; then
  echo "$IMAGEM" > "$ESTADO"
  echo "deploy concluído: $IMAGEM"
  exit 0
fi

echo "FALHOU a verificação de saúde de $IMAGEM" >&2
if [ -n "$ANTERIOR" ]; then
  echo "rollback para $ANTERIOR" >&2
  IMAGE="$ANTERIOR" "${COMPOSE[@]}" up -d app worker
  saudavel && echo "rollback concluído" >&2 || echo "ATENÇÃO: o rollback também não ficou saudável" >&2
else
  echo "sem versão anterior para repor" >&2
fi
exit 1
