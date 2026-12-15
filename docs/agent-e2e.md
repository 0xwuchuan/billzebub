# Agent end-to-end checks

Personal API tokens (`bzp_v1_…`) let forge and muse exercise the deployed app as
an allowlisted owner. Existing Tailscale header authentication is unchanged;
existing `bzb_v1_…` integration tokens still serve only their original APIs.

Rafiki mints tokens on the NAS. The Compose service is `api`, running as UID
10001. Its secrets mount (`/run/secrets`) is read-only. Use a private subdirectory
of its existing writable data mount, outside the repository:

```sh
# On the NAS, once:
sudo install -d -m 700 -o 10001 -g 10001 /volume1/docker/billzebub/artifacts/api-tokens

docker compose -f compose.nas.yaml exec api python -m billzebub.tokens create \
  --user OWNER_TAILSCALE_LOGIN --name agent-e2e --scopes read,write \
  --expires-days 7 --out /var/lib/billzebub/artifacts/api-tokens/agent-e2e.token
```

To mint straight into a file on the box without the token touching `artifacts/`
on the NAS, use `--out -`. Stdout then carries only the raw token plus a newline;
metadata (id, prefix, expiry) goes to stderr. The command refuses with exit 2 if
stdout is a terminal. Run compose with `exec -T` so no TTY is allocated and the
stream is not altered:

```sh
ssh RAFKI_SSH_TARGET 'cd /path/to/billzebub && umask 077 && docker compose -f compose.nas.yaml exec -T api \
  python -m billzebub.tokens create --user OWNER_TAILSCALE_LOGIN --name agent-e2e \
  --scopes read,write --expires-days 14 --out -' > /private/path/agent-e2e.token
chmod 600 /private/path/agent-e2e.token
```

Check stderr for the token id; keep the saved file mode `0600`. Then list and
revoke as below:

```sh
docker compose -f compose.nas.yaml exec api python -m billzebub.tokens list
docker compose -f compose.nas.yaml exec api python -m billzebub.tokens list --all
docker compose -f compose.nas.yaml exec api python -m billzebub.tokens revoke TOKEN_UUID
```

The host file is `/volume1/docker/billzebub/artifacts/api-tokens/agent-e2e.token`,
mode `0600`; the command prints only metadata and its output path. `--force`
atomically replaces an existing file; it does not revoke the old token. Revoke
old tokens explicitly. Transfer only the individual token file through a private
channel to forge/muse and retain mode `0600`; never grant agents access to the
NAS artifact or secrets directories. Mint separate named tokens for independent
revocation. Add `ingest-trigger` only when account Reconciliation tests need it.

After deploying and applying migrations, forge/muse run:

```sh
export BILLZEBUB_URL=https://YOUR_TAILNET_APP
python3 scripts/e2e_smoke.py /private/path/agent-e2e.token
# Alternatively set BILLZEBUB_TOKEN_FILE instead of the positional path.
```

The stdlib script checks readiness, reads, a temporary Category create/read/delete
round trip, forbidden operations, raw-token cookie rejection, response keys, and
categorize latency. It reports ten-sample p50/p95 read latency and exits nonzero on
failure. The request pacer holds the run to 90 requests per minute, under the default
120 requests/minute bucket that browser sessions share; avoid simultaneous runs with
the same token.

The categorize check skips provisional Shortcut claims (listed with a posted amount of 0,
since they have no Transaction row yet), then picks one singly categorized expense with no open Review and
re-applies its current Category three times with the `X-Billzebub-Smoke: 1` header. The
server accepts that header only from a bearer API token, and only when the Category
would not change; it records each Correction with `source=smoke`, leaves merchant
memory exclusions alone and queues no memory refresh. Merchant memory ignores smoke
events. The check reports the round trip and the server time read from the
`Server-Timing: app;dur=…` response header, which excludes the network, and fails if
server p95 exceeds 300 ms. The Transaction's Category is never changed, so no restore
is needed and spending totals are untouched; the append-only history still gains three
tagged versions and Corrections.

Muse's review cards show less detail under token auth; that is expected.

For browser testing, use Playwright's `page.request` so the session cookie goes
into that page's browser context (disable request tracing/logging for sign-in):

```python
from pathlib import Path

plaintext = Path(token_file).read_text().strip()
response = await page.request.post(
    f"{base_url}/api/auth/token-session",
    headers={"Authorization": f"Bearer {plaintext}"},
)
assert response.status == 201
del plaintext
await page.goto(base_url)
```

The session is HttpOnly, SameSite=Strict, Secure over HTTPS, and lasts at most
30 minutes (shorter if the parent token expires). Browser mutations still need
same-origin JSON requests with `X-Billzebub-CSRF: bzb-spa`; the SPA supplies these.
DELETE `/api/auth/token-session` with those headers logs out. Parent revocation
immediately invalidates every session. Bearer mutations do not require CSRF headers.

`read` permits explicitly listed owner reads. `write` permits Category,
Transaction category, Review, merchant memory/group, recurring, payment-due,
account PATCH, and import dismissal changes. `ingest-trigger` permits only
POST `/api/v1/ingestions/financial-accounts/{account_id}/reconcile`.

Tokens can never manage credentials, create Financial Accounts or ingestion
aliases, register/remove notification devices, or send push tests. They cannot
retrieve statement PDFs, passwords, password references, or decrypted statement
text. Personal-token responses omit unstructured import diagnostics and Review
context, which can contain raw statement descriptions; financial metadata and
explicit Review actions remain available. Every owner route must be classified
in the tested policy tables; unlisted routes deny tokens by default.

Raw tokens are never cookie credentials. Only an opaque `bzb_token_session`
cookie authenticates a token session; an invalid one fails closed even alongside
valid Tailscale headers. Unrelated cookies do not authenticate anyone; an otherwise
valid Tailscale request retains its existing human identity path.

Under token auth (bearer or token-session), review cards show less detail:
review `context` and imports `validation_report` come back as `{}`. This is
expected; it keeps raw statement descriptions away from agents.
