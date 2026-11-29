# Monitoring and alerting

## What is collected
- **API** (`/metrics`, Prometheus format, internal network or `METRICS_TOKEN` only; Nginx blocks it publicly):
  `cc_http_requests_total` and `cc_http_request_duration_seconds` by method, path with ids replaced, status;
  `cc_sync_jobs{status}`; `cc_ai_calls_15m{capability,outcome}`; `cc_database_up`. No PHI in any label.
- **Host:** node-exporter (CPU, memory, disk, network) plus the backup timestamp written by `backup.sh`.
- **Logs:** JSON to stdout (Docker `local` driver, rotated), with `request_id` and `organization_id`; never names,
  phone numbers, transcripts or note content.
- **Audit:** the application's append-only audit log (who did what, ids only), viewable by organization
  administrators and kept per the retention policy.

## Alerts (infra/monitoring/alerts.yml)
| Alert | Severity | Runbook |
|---|---|---|
| ApiDown, DatabaseUnavailable, High5xxRate, AiProviderErrors, BackupMissing | page | incident-response.md / backup-restore.md |
| SlowApi, SyncJobsNeedAction, SyncBacklogGrowing, DiskAlmostFull | ticket | incident-response.md |

Routing: `infra/monitoring/alertmanager.example.yml` → `env/alertmanager.yml` on the server with the real
addresses. Test after every change: `amtool alert add test severity=ticket`.

## Dashboards
Prometheus at `127.0.0.1:9090` on the VPS (SSH tunnel). A Grafana dashboard can be added on the same network;
it must stay behind the VPN or SSH tunnel.
