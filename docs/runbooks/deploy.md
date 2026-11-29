# Deploy a release

**Precondition: written approval from the owner for this release and time window.** Production deploys are never
automatic: the GitHub `production` environment needs a required reviewer and the repository variable
`PRODUCTION_DEPLOY_ENABLED=true` (see `.github/workflows/deploy.yml`).

## First-time setup (once)
1. Ubuntu 24.04 VPS in the agreed region (data residency decision), 8 vCPU / 16 GB to start (docs/load-test).
2. Hardening per DEPLOYMENT.md § 2: `deploy` user, SSH keys only, ufw (22, 80, 443), unattended-upgrades,
   fail2ban, Docker Engine + Compose plugin, time sync.
3. `/srv/clinicalcopilot/{app,env}`; clone the repository into `app`.
4. In `env/`: `.env.production` (from `.env.example`; strong random secrets; `APP_ENV=production`;
   real AI providers; `UPLOAD_SCANNER=clamav`), `jwt_ed25519_private.pem` / `_public.pem`, `metrics_token`,
   `alertmanager.yml` (from `infra/monitoring/alertmanager.example.yml`), `backup_recipient.txt` (age public key;
   the private key stays offline with two named custodians), and an empty `jwt_previous/` directory (old JWT
   public keys during a key rotation, see key-rotation.md).
5. Render `infra/nginx/nginx.prod.conf` with the domain; issue certificates (certbot); `mc alias set offsite …`.
   Nginx must be the internet-facing edge: it overwrites `X-Forwarded-For` with the connecting address, and the
   API trusts that header for rate limits and audit IPs. If a CDN or load balancer is ever put in front, set
   Nginx's `real_ip` module to trust only that provider's ranges first.
6. Cron: `0 2 * * * /srv/clinicalcopilot/app/infra/scripts/backup.sh >> /var/log/cc-backup.log 2>&1`.
7. Create the platform super admin: `docker compose … run --rm api python -m app.cli.create_super_admin
   --email <ops address> --name "<name>"`; they set a password and turn on two-factor authentication.

## Every release
1. CI is green on the release commit (tests, E2E, security scans, image scan). Changelog and phase report are
   approved. Tag `vX.Y.Z`.
2. Announce the window to customers if downtime is expected (migrations are additive by policy; normal releases
   have none).
3. Approve the GitHub deployment (or by hand: `./infra/scripts/deploy.sh vX.Y.Z`). The script pulls images,
   **backs up**, runs migrations, starts services and waits for `/api/v1/health/ready`.
4. Smoke test: sign in with the ops account, open the platform console; as a test organization, register a
   synthetic patient, run a text turn in the translator, generate and approve a note; check `/metrics` via
   Prometheus and that no alert fires.
5. Record the deployed tag, time, approver and result in the change log.

If the readiness check fails, the script stops: follow [rollback.md](rollback.md).
