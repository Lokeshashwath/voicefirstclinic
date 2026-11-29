#!/usr/bin/env bash
# Restore a backup (DEPLOYMENT.md § 7). Default target: a staging stack (the monthly restore drill).
#   infra/scripts/restore.sh <backup-id> [--env-file ../env/.env.staging]
# Restoring PRODUCTION overwrites live data and needs BOTH the flag
#   --i-understand-this-overwrites-production
# AND typing the production domain when asked. Never run it without the incident lead's approval.
set -euo pipefail

BACKUP_ID="${1:?usage: restore.sh <backup-id e.g. 20261201T020000Z> [--env-file FILE] [--i-understand-this-overwrites-production]}"
shift
APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="$APP_DIR/../env/.env.staging"
ALLOW_PROD=0
while [ $# -gt 0 ]; do
  case "$1" in
    --env-file) ENV_FILE="$2"; shift 2 ;;
    --i-understand-this-overwrites-production) ALLOW_PROD=1; shift ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
done
AGE_IDENTITY="${AGE_IDENTITY:?set AGE_IDENTITY to the offline private key file (kept off the server)}"
OFFSITE="${OFFSITE_TARGET:-offsite/clinicalcopilot-backups}"
set -a; . "$ENV_FILE"; set +a

if [ "${APP_ENV:-}" = "production" ]; then
  if [ "$ALLOW_PROD" != "1" ]; then
    echo "Refusing: $ENV_FILE is PRODUCTION. Restore into staging, or pass --i-understand-this-overwrites-production." >&2
    exit 3
  fi
  read -r -p "Type the production domain to confirm overwriting it: " answer
  [ "$answer" = "${APP_BASE_URL#https://}" ] || { echo "Not confirmed." >&2; exit 3; }
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
COMPOSE=(docker compose -f "$APP_DIR/infra/compose/docker-compose.prod.yml" --env-file "$ENV_FILE")

echo "download and verify"
for tier in daily weekly monthly; do
  if mc stat "$OFFSITE/$tier/backup-$BACKUP_ID.tar.age" >/dev/null 2>&1; then
    mc cp "$OFFSITE/$tier/backup-$BACKUP_ID.tar.age" "$OFFSITE/$tier/backup-$BACKUP_ID.sha256" "$WORK/"
    break
  fi
done
( cd "$WORK" && sha256sum -c "backup-$BACKUP_ID.sha256" )
age -d -i "$AGE_IDENTITY" "$WORK/backup-$BACKUP_ID.tar.age" | tar -C "$WORK" -xf -

echo "restore the database into a fresh database, then switch"
"${COMPOSE[@]}" stop api worker beat
"${COMPOSE[@]}" exec -T postgres psql -U "$POSTGRES_OWNER_USER" -d postgres -c "DROP DATABASE IF EXISTS restore_tmp" -c "CREATE DATABASE restore_tmp"
"${COMPOSE[@]}" exec -T postgres pg_restore -U "$POSTGRES_OWNER_USER" -d restore_tmp --no-owner --role="$POSTGRES_OWNER_USER" < "$WORK/db.dump"
echo "check row counts against the backup"
if [ -f "$WORK/counts.txt" ]; then
  "${COMPOSE[@]}" exec -T postgres psql -U "$POSTGRES_OWNER_USER" -d restore_tmp -At -F ' ' -v ON_ERROR_STOP=1 \
    -f - < "$APP_DIR/infra/scripts/row-counts.sql" > "$WORK/counts.restored.txt"
  if ! diff -u "$WORK/counts.txt" "$WORK/counts.restored.txt"; then
    echo "Row counts differ from the backup (above). The live database was NOT switched; investigate." >&2
    "${COMPOSE[@]}" up -d api worker beat
    exit 4
  fi
  echo "row counts match the backup:"; cat "$WORK/counts.txt"
else
  echo "this backup has no counts.txt (made before row counts were recorded): compare by hand"
fi

# Refuse new connections before terminating the old ones, so nothing reconnects between the two steps.
"${COMPOSE[@]}" exec -T postgres psql -U "$POSTGRES_OWNER_USER" -d postgres -v ON_ERROR_STOP=1 \
  -c "ALTER DATABASE \"$POSTGRES_DB\" WITH ALLOW_CONNECTIONS false" \
  -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$POSTGRES_DB'" \
  -c "ALTER DATABASE \"$POSTGRES_DB\" RENAME TO \"${POSTGRES_DB}_before_restore_$(date -u +%Y%m%d%H%M)\"" \
  -c "ALTER DATABASE restore_tmp RENAME TO \"$POSTGRES_DB\""

echo "restore objects (MinIO stopped while its data directory is replaced)"
"${COMPOSE[@]}" stop minio
"${COMPOSE[@]}" run --rm -T --no-deps --entrypoint sh minio \
  -c 'rm -rf /data/* /data/.minio.sys && tar -C /data -xf -' < "$WORK/objects.tar"
"${COMPOSE[@]}" up -d minio

echo "start and check"
"${COMPOSE[@]}" up -d api worker beat
for _ in $(seq 1 60); do
  if "${COMPOSE[@]}" exec -T api python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/ready').status==200 else 1)" 2>/dev/null; then
    echo "restore of $BACKUP_ID complete and ready. The previous database is kept, renamed, until verified."
    exit 0
  fi
  sleep 5
done
echo "The API did not become ready after the restore. Investigate before using it." >&2
exit 1
