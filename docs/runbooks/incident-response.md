# Incident response

Severity: **SEV1** clinical use blocked or data exposed; **SEV2** a major feature degraded (translation, scribe,
approvals, EHR sync); **SEV3** minor or single-organization. SEV1/2 page the on-call engineer
([on-call.md](on-call.md)).

## First 15 minutes
1. Acknowledge the alert. Open an incident note (time-stamped log of actions).
2. Assess impact: which organizations, which features, any risk to patient data or clinical safety.
3. Stabilize (rollback, pause a connection, switch an AI provider) before root-causing.
4. For SEV1, inform the owner immediately.

## Playbooks

### API down
`docker compose … ps` and `logs --since 15m api`. Restart `api` if crashed; if a release just went out,
[rollback.md](rollback.md). Check disk, memory and the database.

### Database
`cc_database_up == 0`: check the `postgres` container, disk space and connections (`max_connections`). Never
delete data to free space; extend the volume or rotate logs. Data corruption: stop writes, restore into staging
from the latest backup and compare before any production restore (approval required).

### Errors
High 5xx rate: logs by `request_id`; recent release? AI vendor outage? Errors never return stack traces to users.

### Slow
p95 above 2 s: CPU (`node_*`), database slow queries (`log_min_duration_statement`), AI vendor latency. Add
API workers if CPU-bound (docs/load-test).

### EHR sync
`SyncJobsNeedAction`: jobs failed permanently; the organization's Integrations → Sync jobs shows the fix hint
(usually unlinked patient or mapping). Backlog growing: a hospital system is down or credentials expired
(connection shows "Error"); jobs retry automatically and deliver exactly once when it recovers. Contact the
hospital's IT team; do not delete jobs.

### AI provider
Error rate above 10% for a capability: check the vendor status page. Configured fallbacks take over
automatically; if none, the UI shows the failure and clinicians continue manually (typing, writing notes).
Never switch production to mock providers (the app refuses to start that way).

### Disk
Above 80%: prune old Docker images (`docker image prune`), check log rotation and Prometheus retention. Never
delete database files or backups by hand.

## Suspected personal data breach
1. Contain (revoke keys or sessions, suspend an organization from the platform console, block an IP at Nginx).
2. Preserve evidence: audit logs (append-only), Nginx and application logs, timeline.
3. Inform the owner and the affected organizations (the data fiduciaries) without delay. Under the DPDP Act
   breaches must be notified to the Data Protection Board and affected persons; **confirm the current timelines
   and form with legal counsel** (the Rules set them) and do not delay containment for paperwork.
4. Root cause, fixes, and a written post-incident review within 5 working days.

## After every SEV1/SEV2
Post-incident review (blameless): timeline, impact, root cause, what worked, actions with owners and dates.
