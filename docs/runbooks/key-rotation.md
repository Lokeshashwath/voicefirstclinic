# Key rotation

Rotate on schedule (yearly), when a person with access leaves, and immediately on suspected exposure.
Never paste keys into chat, tickets or logs.

## JWT signing key (Ed25519)
1. Generate a new key pair on the server; keep the old public key file.
2. Copy the old public key to `env/jwt_previous/` (mounted read-only at `/run/jwt_previous`), replace
   `env/jwt_ed25519_private.pem` / `_public.pem` with the new pair, and set
   `JWT_PREVIOUS_PUBLIC_KEY_FILES=/run/jwt_previous/<file>` in `.env.production`. Restart `api`, `worker`, `beat`. Tokens signed before the rotation still verify
   (matched by `kid`), new tokens use the new key.
3. After the access-token lifetime (15 minutes) plus a margin, remove the old public key from
   `JWT_PREVIOUS_PUBLIC_KEY_FILES` and restart. Refresh tokens are opaque and unaffected.
4. On suspected compromise, skip step 2's grace period: every session must sign in again.

## Encryption master key (AES-256-GCM, field and envelope encryption)
1. Generate 32 random bytes (base64). Choose the next key id (current + 1).
2. Set `ENCRYPTION_MASTER_KEY=<new>`, `ENCRYPTION_KEY_ID=<new id>`,
   `ENCRYPTION_PREVIOUS_KEYS=<old id>:<old key>`; restart services. New data uses the new key; old data still
   reads.
3. `docker compose … run --rm api python -m app.cli.rotate_encryption_key --dry-run`, then without `--dry-run`.
   It re-encrypts encrypted columns and re-wraps object data keys (objects are not rewritten), in batches,
   resumable. It must end with "remaining under old keys: 0".
4. Take a backup, then remove the old key from `ENCRYPTION_PREVIOUS_KEYS` and restart. Keep the old key in
   offline escrow until every backup made before step 3 has expired (12 months), so old backups stay restorable.
5. The blind-index key (`BLIND_INDEX_KEY`) is not rotated this way; rotating it needs a re-hash job (not built).

## Vendor and partner credentials
- AI vendors (Sarvam, Anthropic): create the new key in the vendor console, update `.env.production`, restart
  `api` and `worker`, then revoke the old key in the console.
- EHR connections: an organization administrator updates the credentials on the connection page and runs the
  connection test.
- Partner API clients: Administration → API access → New secret (the old secret stops working at once).
- Webhook signing secrets: update on both sides in a short coordinated window; inbound signatures older than
  5 minutes are refused anyway.
