#!/usr/bin/env bash
# Ensaio de restauro a um ponto no tempo, em contentores descartáveis (não toca em nenhuma base real).
# Escreve A, marca o instante T, escreve B, mata o servidor e restaura para T: tem de ficar só A.
set -euo pipefail
export MSYS_NO_PATHCONV=1
P="ensaio-pitr-$$"
limpar() {
  docker rm -f "$P-pri" "$P-res" >/dev/null 2>&1 || true
  docker volume rm "$P-data" "$P-wal" "$P-base" "$P-novo" >/dev/null 2>&1 || true
}
trap limpar EXIT
esperar() { for _ in $(seq 1 60); do docker exec "$1" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
sql() { docker exec "$1" psql -U postgres -h 127.0.0.1 -tAc "$2"; }

docker run -d --name "$P-pri" -e POSTGRES_PASSWORD=ensaio -e PGPASSWORD=ensaio \
  -v "$P-data:/var/lib/postgresql/data" -v "$P-wal:/wal" -v "$P-base:/base" postgres:16 \
  -c wal_level=replica -c archive_mode=on -c archive_timeout=60 \
  -c 'archive_command=test ! -f /wal/%f && cp %p /wal/%f' >/dev/null
docker exec -u root "$P-pri" chown postgres:postgres /wal /base
esperar "$P-pri"
sql "$P-pri" "CREATE TABLE t (x text)" >/dev/null
docker exec -u postgres -e PGPASSWORD=ensaio "$P-pri" pg_basebackup -h 127.0.0.1 -U postgres -D /base/b -Fp -X stream
docker exec -u postgres "$P-pri" pg_verifybackup /base/b >/dev/null
sql "$P-pri" "INSERT INTO t VALUES ('A')" >/dev/null
sleep 1
T="$(sql "$P-pri" "SELECT clock_timestamp()")"
sleep 1
sql "$P-pri" "INSERT INTO t VALUES ('B')" >/dev/null
SEGMENTO="$(sql "$P-pri" "SELECT pg_walfile_name(pg_switch_wal())")"
for _ in $(seq 1 60); do docker exec "$P-pri" test -f "/wal/$SEGMENTO" && break; sleep 1; done

echo "desastre: o servidor é morto"
INICIO=$(date +%s)
docker kill "$P-pri" >/dev/null
docker run --rm -v "$P-base:/base" -v "$P-novo:/novo" -e T="$T" postgres:16 bash -c '
  cp -a /base/b/. /novo/ &&
  touch /novo/recovery.signal &&
  printf "%s\n" "restore_command = '"'"'cp /wal/%f %p'"'"'" "recovery_target_time = '"'"'$T'"'"'" \
    "recovery_target_action = '"'"'promote'"'"'" >> /novo/postgresql.auto.conf &&
  chown -R postgres:postgres /novo && chmod 700 /novo'
docker run -d --name "$P-res" -e PGPASSWORD=ensaio -v "$P-novo:/var/lib/postgresql/data" -v "$P-wal:/wal" \
  postgres:16 >/dev/null
esperar "$P-res"
for _ in $(seq 1 60); do [ "$(sql "$P-res" "SELECT pg_is_in_recovery()")" = f ] && break; sleep 1; done
FIM=$(date +%s)
LINHAS="$(sql "$P-res" "SELECT string_agg(x, ',' ORDER BY x) FROM t")"
echo "linhas depois do restauro: $LINHAS (ponto pedido: $T)"
echo "tempo de recuperação: $((FIM - INICIO)) s"
[ "$LINHAS" = A ] || { echo "ENSAIO FALHOU: esperava só A" >&2; exit 1; }
echo "ENSAIO OK"
