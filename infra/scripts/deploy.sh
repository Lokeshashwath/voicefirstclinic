#!/usr/bin/env bash
# Deploy a release on the production VPS (runs as the deploy user; invoked by the approved deploy workflow
# or by hand following docs/runbooks/deploy.md). Always backs up before migrating.
#   ./infra/scripts/deploy.sh v1.0.0
set -euo pipefail

TAG="${1:?usage: deploy.sh <release tag>}"
[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Tag must look like v1.2.3" >&2; exit 2; }
APP_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${ENV_FILE:-$APP_DIR/../env/.env.production}"
COMPOSE=(docker compose -f "$APP_DIR/infra/compose/docker-compose.prod.yml" --env-file "$ENV_FILE")
PREVIOUS="$(cat "$APP_DIR/../env/deployed_tag" 2>/dev/null || echo none)"

cd "$APP_DIR"
git fetch --tags --quiet
git checkout --quiet "$TAG"
export IMAGE_TAG="$TAG"

echo "pull images for $TAG (previous: $PREVIOUS)"
"${COMPOSE[@]}" pull --quiet

echo "backup before migrating"
./infra/scripts/backup.sh

echo "migrate and start"
"${COMPOSE[@]}" up -d --remove-orphans

for _ in $(seq 1 60); do
  if "${COMPOSE[@]}" exec -T api python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/ready').status==200 else 1)" 2>/dev/null; then
    echo "$TAG" > "$APP_DIR/../env/deployed_tag"
    echo "deployed $TAG"
    exit 0
  fi
  sleep 5
done
echo "$TAG did not become ready. Roll back: ./infra/scripts/deploy.sh $PREVIOUS (see docs/runbooks/rollback.md)" >&2
exit 1
