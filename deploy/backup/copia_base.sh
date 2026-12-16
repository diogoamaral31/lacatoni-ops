#!/usr/bin/env bash
# Cópia de base (diária) para PITR, com verificação. Uso: copia_base.sh <destino>
# Ligação pelas variáveis PG* (PGHOST, PGUSER, PGPASSFILE); a conta precisa de REPLICATION.
set -euo pipefail
DESTINO="${1:?uso: copia_base.sh <destino>}/base-$(date -u +%Y%m%dT%H%M%SZ)"
pg_basebackup -D "$DESTINO" -Fp -X stream -P
pg_verifybackup "$DESTINO"
echo "$DESTINO"
