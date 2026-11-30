# Deployment Guide (Ubuntu VPS, Docker Compose)

> **Production deployment requires explicit approval.** The GitHub Actions `deploy`
> job targets the `production` environment, which requires a named reviewer's approval.
> Claude Code never deploys to production on its own initiative.

## 1. Topology

```
Internet ──443──► Nginx (TLS, HSTS, rate limits, WS upgrade, static caching)
                    ├── /            → web:3000      (Next.js standalone server)
                    ├── /api/        → api:8000      (gunicorn + uvicorn workers)
                    └── /api/v1/ws/  → api:8000      (WebSocket upgrade, long timeouts)
Private docker network "internal":
  api · worker (celery: ai,pdf,sync,maintenance) · beat · postgres:5432 · redis:6379 · minio:9000
  (none of these publish ports to the host except nginx 80/443)
```

| Service | Image | Notes |
|---|---|---|
| nginx | `nginx:1.27-alpine` | certs from certbot (webroot) |
| web | `infra/docker/web.Dockerfile` | multi-stage, `output: "standalone"`, non-root |
| api | `infra/docker/api.Dockerfile` | python:3.12-slim, uv, non-root (PDFs use pure-Python fpdf2 + uharfbuzz; no system libraries) |
| migrate | same as api | one-shot `alembic upgrade head`. api and worker `depends_on: migrate: condition: service_completed_successfully` |
| worker / beat | same as api | `celery -A app.workers.celery_app worker -Q ai,pdf,sync,maintenance` / `beat` |
| postgres | `postgres:16` | volume on an encrypted disk. Tuned `shared_buffers`. |
| redis | `redis:7-alpine` | `requirepass`, AOF on |
| minio | `minio/minio` | private bucket, versioning on, lifecycle rule for TTS audio |
| mailpit | dev only | |
| hapi-fhir | dev/test only (`docker-compose.test-ehr.yml`) | Workflow E testing |

## 2. Server preparation (Ubuntu 24.04 LTS)

`infra/scripts/bootstrap-vps.sh` (review before running) does the following:
1. Creates a non-root `deploy` user with SSH key auth. Disables password login and root SSH.
2. `ufw`: allow 22 (or a custom SSH port), 80, 443. Deny everything else.
3. Installs `fail2ban`, `unattended-upgrades`, Docker Engine + Compose plugin.
4. Creates `/srv/clinicalcopilot/{env,data,backups,certs}` on the encrypted volume (LUKS set up by the operator).
5. Sets the timezone to UTC (the app renders local time per org).

## 3. Configuration

- Copy `.env.example` → `/srv/clinicalcopilot/env/.env.production` (mode `600`, owned by `deploy`).
- Required for production (startup validation fails without them): `APP_ENV=production`,
  `SECRET_KEY`, `JWT_PRIVATE_KEY_FILE`, `ENCRYPTION_MASTER_KEY`, `BLIND_INDEX_KEY`,
  `DATABASE_URL`, `REDIS_URL`, `S3_*`, `SMTP_*`, `ALLOWED_ORIGINS=https://<domain>`,
  real AI provider credentials for every enabled capability, `AI_ALLOW_MOCK=false`.

### `.env.example` (key groups, created in Phase 1)

```dotenv
APP_ENV=development
APP_BASE_URL=http://localhost:3000
API_BASE_URL=http://localhost:8000
SECRET_KEY=change-me
JWT_PRIVATE_KEY_FILE=./secrets/jwt_private.pem
JWT_PUBLIC_KEY_FILE=./secrets/jwt_public.pem
ENCRYPTION_MASTER_KEY=            # 32-byte base64; generate with: python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"
BLIND_INDEX_KEY=
DATABASE_URL=postgresql+asyncpg://app_user:app_pw@postgres:5432/clinicalcopilot
DATABASE_OWNER_URL=postgresql+psycopg://app_owner:owner_pw@postgres:5432/clinicalcopilot
REDIS_URL=redis://:redis_pw@redis:6379/0
S3_ENDPOINT=http://minio:9000
S3_BUCKET=clinical-copilot
S3_ACCESS_KEY=
S3_SECRET_KEY=
SMTP_HOST=mailpit
SMTP_PORT=1025
SMTP_FROM=no-reply@example.local
ALLOWED_ORIGINS=http://localhost:3000
SUPPORTED_LANGUAGES=en,kn,hi
# AI providers: see AI_PROVIDERS.md
AI_ALLOW_MOCK=true
AI_ASR_PROVIDER=mock
AI_LANGID_PROVIDER=mock
AI_MT_PROVIDER=mock
AI_TTS_PROVIDER=mock
AI_LLM_PROVIDER=mock
AI_LLM_MODEL=claude-opus-5-5
ANTHROPIC_API_KEY=
GOOGLE_APPLICATION_CREDENTIALS=
AZURE_SPEECH_KEY=
AZURE_SPEECH_REGION=
SARVAM_API_KEY=
# Drug knowledge: licensed source only
DRUG_KNOWLEDGE_PROVIDER=none
```

## 4. TLS

- Certbot (webroot) issues and renews Let's Encrypt certificates. A renewal hook reloads Nginx.
- `nginx.prod.conf`: TLS 1.2/1.3, HSTS (`max-age=63072000; includeSubDomains`), OCSP stapling, security headers, `client_max_body_size 25m`, WS `proxy_read_timeout 3600s`, `limit_req` zones for `/api/v1/auth/`.

## 5. Deploy procedure (after approval)

```bash
# on the VPS as deploy
cd /srv/clinicalcopilot/app
git fetch --tags && git checkout vX.Y.Z
docker compose -f infra/compose/docker-compose.prod.yml --env-file ../env/.env.production pull
./infra/scripts/backup.sh                 # always back up before migrating
docker compose -f infra/compose/docker-compose.prod.yml --env-file ../env/.env.production up -d
docker compose ... ps                     # all healthy?
curl -fsS https://<domain>/api/v1/health/ready
```

Rollback: check out the previous tag and `up -d`. If a migration must be reverted,
`alembic downgrade <rev>` runs **only with explicit approval**, after confirming the
downgrade doesn't lose data. Otherwise restore from the pre-deploy backup.

## 6. Health checks and logging

- `GET /api/v1/health/live`: process up.
- `GET /api/v1/health/ready`: DB, Redis and object storage reachable; migrations at head; AI providers configured (not called).
- Docker `healthcheck` on every service. Nginx upstream checks.
- Logs are JSON to stdout, collected by the Docker `local` driver with rotation. Optional Loki/Grafana or another log stack later.
- Metrics: `/metrics` (Prometheus format), reachable only on the internal network.
- Alerts (Phase 6): disk > 80%, failed backups, sync jobs in `failed_permanent`, 5xx rate, AI provider error rate.

## 7. Backup and recovery

`infra/scripts/backup.sh` (cron daily at 02:00 UTC, plus before each deploy):
1. `pg_dump -Fc` of the database.
2. `mc mirror` of the MinIO bucket (objects are already app-encrypted).
3. Encrypt the archive with `age` to an off-host public key. Write a SHA-256 manifest.
4. Upload to off-site S3-compatible storage (separate provider or region).
5. Retention: 7 daily, 4 weekly, 12 monthly. Log the result and alert on failure.

`infra/scripts/restore.sh <backup-id>`:
1. **Refuses to run against production** unless `--i-understand-this-overwrites-production` is passed **and** confirmed interactively.
2. Downloads, verifies the checksum, decrypts.
3. Restores into a fresh database (`createdb` → `pg_restore`), then switches over.
4. Restores objects and runs the readiness check.

A **monthly restore drill** restores into a staging stack, and the result goes in `docs/runbooks/restore-drills.md`.

## 8. CI/CD (GitHub Actions)

`.github/workflows/ci.yml` (on PR and push):
- `api`: uv sync → ruff → mypy → pytest (Postgres + Redis services) → coverage
- `web`: pnpm install → lint → typecheck → vitest → build
- `e2e`: compose stack with mock AI → Playwright
- `security`: gitleaks, pip-audit, pnpm audit, bandit, Trivy (images)
- `images`: build and push to GHCR on `main` and tags

`.github/workflows/deploy.yml` (on tag `v*`, `workflow_dispatch`):
- `environment: production` with **required reviewers**
- SSH (deploy key in GitHub secrets) → run the deploy procedure above → smoke test → notify
- Staging deploy (optional `staging` environment) runs first, automatically

## 9. Key rotation

- JWT keys: add a new key with a new `kid`, publish both, switch signing, and retire the old key after the access-token lifetime.
- Encryption master key: add a new key ID, re-wrap data keys in a background job, retire the old key after re-wrap completes and is verified.
- Provider API keys: rotate in the vendor console, update `.env`, restart `api` and `worker`.

## 10. Shared VPS behind OpenLiteSpeed (clinic.wamigo.cloud demo)

A **synthetic-data demo** runs on a small Hostinger VPS (2 vCPU, 8 GB) that also hosts other sites behind
OpenLiteSpeed. It is not the production topology above and must not hold real patient data until the go-live
checklist is complete.

- **Compose:** `docker-compose.prod.yml` plus the overlay `docker-compose.shared-host.yml`. Still
  `APP_ENV=production` (no mock AI, consent required, ClamAV on). The overlay removes the Nginx and monitoring
  containers, publishes only `web` on `127.0.0.1:3110` and `api` on `127.0.0.1:8110`, sizes Postgres, the API (2
  workers) and Celery (1) for the box, and gives every container a hard memory cap (about 6.5 GB in total, about
  3 GB used in practice) so the other sites keep their memory. Docker's `daemon.json` sets `"ip": "127.0.0.1"`, so a
  port published without an address still stays off the internet (Docker bypasses ufw).
- **Edge:** `infra/litespeed/clinic.wamigo.cloud.vhconf.conf` is the LiteSpeed virtual host (TLS, HTTP to HTTPS,
  `/api/` and the `/api/v1/ws/` WebSocket to the API, the rest to the web app). It drops the client's
  `X-Forwarded-For` so only LiteSpeed's value reaches the API, which uses it for rate limits and audit IPs. The
  virtual host and its listener `map` lines are in `/usr/local/lsws/conf/httpd_config.conf` (backed up before each
  change). The certificate comes from certbot (webroot `/var/www/acme`, renewed by `certbot.timer`).
- **Images** are built on a workstation and copied over (`docker save | gzip | ssh … docker load`); there is no
  registry pull. MinIO's image is copied the same way, because MinIO no longer publishes community images.
- **Layout:** `/srv/clinicalcopilot/app/infra` (copied from the repo), `/srv/clinicalcopilot/env`
  (`.env.production`, JWT keys; mode 700).

```bash
cd /srv/clinicalcopilot/app
C="docker compose -f infra/compose/docker-compose.prod.yml -f infra/compose/docker-compose.shared-host.yml --env-file ../env/.env.production"
$C up -d            # start or update (set IMAGE_TAG in the env file to the loaded tag first)
$C ps; $C logs -f api
$C restart api worker   # after editing the env file (for example SMTP_PASSWORD)
```

**Shared demo accounts** (listed in the README) are made with `infra/scripts/seed_demo.py` through the normal sign-up and
invite flow, with no real mailbox. On the server: back up `.env.production`, set `SMTP_HOST=demo-mailpit`,
`SMTP_PORT=1025` and an empty `SMTP_USERNAME`, then start `axllent/mailpit` on the `clinicalcopilot_default`
network (published on `127.0.0.1:8036` only, with a throwaway self-signed cert in `MP_SMTP_TLS_CERT`/`_KEY`,
because the app always uses STARTTLS) and run `up -d api worker`. On the workstation:
`ssh -N -L 18110:127.0.0.1:8110 -L 18036:127.0.0.1:8036 assetflow-vps`, then
`DEMO_PASSWORD=… python infra/scripts/seed_demo.py --api http://127.0.0.1:18110 --mailpit http://127.0.0.1:18036`.
Afterwards restore the env file, remove the Mailpit container and run `up -d api worker` again.

Not set up on this box yet: off-site backups (`backup.sh` needs the `offsite` mc alias and an age recipient),
Prometheus alerts, and HSTS (add it once the subdomain is known to stay on HTTPS).
