#!/usr/bin/env bash
# Encrypted off-site backup (DEPLOYMENT.md § 7). Run daily from cron and before every deploy:
#   /srv/clinicalcopilot/app/infra/scripts/backup.sh
# Needs on the host: docker, age, the MinIO client (mc) and an S3-compatible off-site bucket configured as the
# mc alias "offsite". Secrets come from ../env/.env.production; nothing sensitive is printed.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${ENV_FILE:-$APP_DIR/../env/.env.production}"
AGE_RECIPIENT_FILE="${AGE_RECIPIENT_FILE:-$APP_DIR/../env/backup_recipient.txt}"   # public key only
WORK="${BACKUP_WORK_DIR:-/var/backups/clinicalcopilot}"
OFFSITE="${OFFSITE_TARGET:-offsite/clinicalcopilot-backups}"
TEXTFILE_DIR="${TEXTFILE_DIR:-/var/lib/node_exporter}"
COMPOSE=(docker compose -f "$APP_DIR/infra/compose/docker-compose.prod.yml" --env-file "$ENV_FILE")

set -a; . "$ENV_FILE"; set +a
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DIR="$WORK/$STAMP"
mkdir -p "$DIR" "$TEXTFILE_DIR"
chmod 700 "$WORK"
trap 'rm -rf "$DIR"' EXIT

echo "[$STAMP] database dump"
"${COMPOSE[@]}" exec -T postgres pg_dump -U "$POSTGRES_OWNER_USER" -d "$POSTGRES_DB" -Fc > "$DIR/db.dump"
# Row counts (numbers only): restore.sh compares the restored database against them.
"${COMPOSE[@]}" exec -T postgres psql -U "$POSTGRES_OWNER_USER" -d "$POSTGRES_DB" -At -F ' ' -v ON_ERROR_STOP=1 \
  -f - < "$APP_DIR/infra/scripts/row-counts.sql" > "$DIR/counts.txt"

echo "[$STAMP] object storage (already app-encrypted; objects are write-once)"
"${COMPOSE[@]}" exec -T minio sh -c 'tar -C /data -cf - .' > "$DIR/objects.tar"

echo "[$STAMP] encrypt with age (off-host key)"
tar -C "$DIR" -cf - db.dump objects.tar counts.txt | age -R "$AGE_RECIPIENT_FILE" > "$DIR/backup-$STAMP.tar.age"
( cd "$DIR" && sha256sum "backup-$STAMP.tar.age" > "backup-$STAMP.sha256" )

echo "[$STAMP] upload off-site"
mc cp "$DIR/backup-$STAMP.tar.age" "$DIR/backup-$STAMP.sha256" "$OFFSITE/daily/"
if [ "$(date -u +%u)" = "7" ]; then mc cp "$DIR/backup-$STAMP.tar.age" "$DIR/backup-$STAMP.sha256" "$OFFSITE/weekly/"; fi
if [ "$(date -u +%d)" = "01" ]; then mc cp "$DIR/backup-$STAMP.tar.age" "$DIR/backup-$STAMP.sha256" "$OFFSITE/monthly/"; fi

echo "[$STAMP] retention: 7 daily, 4 weekly, 12 monthly"
mc rm --recursive --force --older-than 7d "$OFFSITE/daily/" || true
mc rm --recursive --force --older-than 28d "$OFFSITE/weekly/" || true
mc rm --recursive --force --older-than 365d "$OFFSITE/monthly/" || true

# Prometheus textfile metric: the BackupMissing alert fires if this is older than 26 h.
echo "node_textfile_backup_last_success_timestamp_seconds $(date +%s)" > "$TEXTFILE_DIR/backup.prom.$$"
mv "$TEXTFILE_DIR/backup.prom.$$" "$TEXTFILE_DIR/backup.prom"
echo "[$STAMP] backup complete: backup-$STAMP"
