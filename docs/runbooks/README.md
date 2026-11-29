# Production runbooks

Every production change follows these. Nothing is deployed to production without the owner's explicit approval.

| Runbook | When |
|---|---|
| [deploy.md](deploy.md) | Releasing a version (after approval) |
| [rollback.md](rollback.md) | A release misbehaves |
| [backup-restore.md](backup-restore.md) | Daily backups, restores, the monthly drill ([restore-drills.md](restore-drills.md)) |
| [key-rotation.md](key-rotation.md) | Rotating JWT, encryption, vendor and partner keys |
| [incident-response.md](incident-response.md) | Alerts, outages, suspected breaches |
| [on-call.md](on-call.md) | Who responds, how fast, and how to hand over |
| [monitoring.md](monitoring.md) | What is measured and where alerts go |

Conventions: commands run on the VPS as the `deploy` user from `/srv/clinicalcopilot/app` unless stated.
Secrets live in `/srv/clinicalcopilot/env/` (mode 600, never in Git). Record every production action in the
incident or change log with time, person and reason.
