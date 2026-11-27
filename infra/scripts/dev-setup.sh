#!/usr/bin/env bash
# One-time local setup: creates .env from .env.example with freshly generated secrets.
# Never commit .env. Safe to re-run: it refuses to overwrite an existing .env.
set -euo pipefail
cd "$(dirname "$0")/../.."

if [[ -f .env ]]; then
  echo ".env already exists; leaving it unchanged." >&2
  exit 0
fi

PY=$(command -v python3 || command -v python)
gen_key() { "$PY" -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"; }
gen_secret() { "$PY" -c "import secrets;print(secrets.token_urlsafe(48))"; }

cp .env.example .env
sed -i.bak \
  -e "s|^SECRET_KEY=.*|SECRET_KEY=$(gen_secret)|" \
  -e "s|^ENCRYPTION_MASTER_KEY=.*|ENCRYPTION_MASTER_KEY=$(gen_key)|" \
  -e "s|^BLIND_INDEX_KEY=.*|BLIND_INDEX_KEY=$(gen_key)|" \
  .env
rm -f .env.bak
echo "Created .env with generated development secrets."
echo "Back up ENCRYPTION_MASTER_KEY safely: data encrypted with it cannot be recovered without it."
