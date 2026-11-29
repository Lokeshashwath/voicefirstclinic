# Roll back a release

1. Decide quickly: if a release breaks sign-in, approvals, translation or data integrity, roll back first and
   investigate after.
2. Application only (no migration in the release, or migrations are additive and the old code ignores the new
   columns, which is the policy): `./infra/scripts/deploy.sh <previous tag>` (`cat ../env/deployed_tag` shows the
   current one; the previous tag is in the change log). The script backs up and waits for readiness.
   The migrate step (`python -m app.cli.migrate`) sees that the database is at a revision the older release does
   not know, prints it and skips the upgrade, so the older code starts on the newer, additive schema.
3. If a migration must be reverted: **stop and get explicit owner approval.** `alembic downgrade` can lose data.
   Prefer restoring the pre-deploy backup into staging, comparing, and only then deciding (see
   [backup-restore.md](backup-restore.md)). Never run a destructive downgrade on production without approval.
4. Verify: readiness, smoke test (as in deploy.md), alerts quiet, EHR sync backlog draining
   (`cc_sync_jobs{status="pending"}` falling).
5. Record the rollback, the reason and follow-ups (incident report if users were affected).
