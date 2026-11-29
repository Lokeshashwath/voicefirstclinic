# Backups and restores

## What is backed up
`infra/scripts/backup.sh` (daily 02:00 UTC and before every deploy): a `pg_dump -Fc` of the database and a
tar of object storage (objects are already encrypted by the application), encrypted with `age` to an off-host
public key, checksummed, uploaded to off-site S3-compatible storage. It also records row counts of the main
clinical tables (`infra/scripts/row-counts.sql`; numbers only) inside the archive. Retention: 7 daily, 4 weekly, 12 monthly.
Success writes a Prometheus metric; the `BackupMissing` alert fires after 26 hours without one.

Redis is not backed up: it holds only queues and caches (durable state is in PostgreSQL by design).

## Restore
- The target stack must have been deployed (migrated) at least once: `pg_dump` does not carry database roles, and the
  grants in the dump need the application and platform roles to exist.
- **Default: restore into staging** (`infra/scripts/restore.sh <backup-id> --env-file ../env/.env.staging`).
- **Production restore** only during an incident, with the incident lead's and owner's approval: the script
  needs `--i-understand-this-overwrites-production` and the domain typed at the prompt. It restores into a fresh
  database and compares its row counts with the backup's; on a mismatch it stops **before** switching, so the
  live database is untouched. Otherwise it closes connections to the old database, keeps it renamed, restores
  objects with MinIO stopped, and checks readiness.
- The age private key is kept offline by two named custodians; `AGE_IDENTITY` points to it only for the restore.

## Monthly restore drill
1. Pick the latest daily backup. Restore into staging.
2. Check: the script's row-count comparison passed and readiness is green; open three random approved PDFs
   (this proves objects and wrapped keys restored together); sign in with a test account.
3. Time the restore (target: under 2 hours for the recovery time objective; recovery point objective 24 hours).
4. Record the result in [restore-drills.md](restore-drills.md). A failed drill is an incident.
