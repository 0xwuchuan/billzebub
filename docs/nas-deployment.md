# NAS deployment and recovery

This is the production statement-and-Apple-Wallet release path. It uses only host-local Docker ports and Tailscale Serve; the API, PostgreSQL, artifacts, statement inbox, backups, and secrets are never public internet services.

## What is deployed

`compose.nas.yaml` builds one immutable application image and runs:

- `postgres`, without a published host port;
- `api`, published only at `127.0.0.1:8000` and serving the built SPA on the same origin;
- `worker`, which owns statement-inbox polling; and
- a profile-gated `migrate` maintenance container. It is never started during ordinary service startup.

The app services run as UID/GID `10001`, have read-only root filesystems, no Linux capabilities, bounded tmpfs space, health checks, memory limits, and locally rotated Docker logs. PostgreSQL retains its required writable data directory but has no exposed port. PostgreSQL stays on the internal Compose network. The worker also joins a dedicated `egress` network so it can call TypeSafe Jev at `https://api.typesafe.ai`; it still publishes no ports. The API joins a dedicated proxy network solely so Docker can publish its loopback-only host port. Put `TYPESAFE_API_KEY_FILE=/run/secrets/typesafe-api-key` (or `TYPESAFE_API_KEY`) in the host `runtime.env` and a mode-`0600` key file in the mounted secrets directory; see [`docs/jev-categorizer.md`](jev-categorizer.md). Daily Jev catch-up is the worker's own `0 21 * * *` Asia/Singapore schedule (`BILLZEBUB_JEV_CATCHUP_HOUR` / `BILLZEBUB_JEV_CATCHUP_TIMEZONE`), not a forge cron.

## Host preparation

Because this repository has no initial Git commit, run `scripts/nas/publish-source.sh` from the Mac checkout first. It archives only Git-visible, non-ignored source files into a temporary NAS directory and swaps the application directory only after validation; `.tmp`, artifacts, fixtures, databases, captures, and secrets cannot be transferred by it.

Then run `scripts/nas/cutover-wizard.sh` from the NAS checkout to walk through the guarded owner actions, or run `scripts/nas/bootstrap.sh` as root once when following the commands manually. It creates private runtime directories, an initial PostgreSQL password, a private database-URL file, and the non-secret runtime configuration. It requires these environment values before it will act:

- `BILLZEBUB_TAILSCALE_ALLOWED_LOGINS`: a JSON allowlist containing the owner Tailnet login;
- `BILLZEBUB_APPLE_WALLET_TIMEZONE`: the owner's IANA timezone.

The bootstrap script generates secrets locally, prints neither their values nor their filenames, and refuses to replace an existing runtime configuration or database secret. The application reads its database URL only from the mounted private file in NAS mode.

The statement inbox host path is `/volume1/billzebub-inbox` (a Synology Shared Folder; DSM share names are effectively case-folded) and is owned by the worker UID. Grant the NAS account that drops statements only the narrow write access needed for that folder; do not widen artifact or secret access. The container mount target remains `/var/lib/billzebub/inbox`. After a PDF is captured into the Source Artifact store and Extraction is enqueued, the worker leaves the original file in `/volume1/billzebub-inbox/<slug>/` so File Station still shows it. A captured file with the same name, size, and modification time is not imported again; the owner may delete inbox PDFs manually. Statement-password and Apple-card-label files must be regular mode-`0600` files readable by UID `10001` inside the mounted secret directory.

## First deployment and upgrades

After host preparation, run `scripts/nas/deploy-initial.sh` from the checkout. It builds the image, starts PostgreSQL, runs the explicit migration container, starts API then worker, and waits for `/health/ready` before declaring done. When Compose supports `up --wait`, each `up -d` also waits for that service's healthcheck.

For every later release, run `scripts/nas/upgrade.sh` instead. It:

1. rebuilds the application image while the existing API and worker keep serving;
2. creates and verifies a private logical PostgreSQL backup without stopping PostgreSQL;
3. leaves the running PostgreSQL container in place (`up --no-recreate`) and waits until it is healthy;
4. applies migrations explicitly against that live database;
5. recreates API, waits until `/health/ready` succeeds, then recreates worker;
6. declares the upgrade done only after a final host readiness probe succeeds, and prints the API recreate window in seconds.

PostgreSQL is never stopped. The upgrade script does not change Tailscale Serve (`--replace-probe` is only the initial cutover in `enable-tailscale-serve.sh`). Ordinary `docker compose up` must not be used as a substitute for the upgrade script because it intentionally does not migrate.

After this UOB adapter upgrade, strip leftover statement `Ref No.` suffixes from current Counterparties in the maintenance container. Claims stay immutable.

```bash
billzebub uob strip-ref-no --dry-run
billzebub uob strip-ref-no --execute
```

### Serve availability during upgrade

Docker Compose on Synology recreates a service by stopping the old container before starting the new one. The API publishes a single loopback port (`127.0.0.1:8000`) that Tailscale Serve targets, so two API containers cannot share that binding. Compose therefore cannot keep the old API serving until the new container is healthy.

The operator-visible interruption is only that API recreate: typically a few seconds of refused connections while the new process binds the port. Image build, backup, and migrate no longer take the API down. Worker recreate does not affect Serve. The printed recreate window is time from API `up` until `/health/ready` succeeds; when Compose `up --wait` is available it can include Docker's healthcheck cadence and is an upper bound on the Serve gap. A brief blip of a few seconds is expected and acceptable on this single Serve target.

## Tailscale and owner browser access

Once a local readiness check succeeds, run:

```bash
scripts/nas/enable-tailscale-serve.sh --replace-probe
```

This deliberately replaces the temporary probe's Serve configuration with the production API. Run it only after the production endpoint has been tested locally. Uvicorn trusts forwarded scheme headers only in NAS mode, where Compose publishes the API solely on host loopback and Tailscale Serve is the proxy.

## Apple Wallet cutover

Do not stop the probe yet. For an interactive one-card setup that keeps the statement identifier and Wallet label on the NAS, run `scripts/nas/setup-apple-wallet-card.sh` from the NAS checkout. It creates the Financial Account and alias, reveals a one-time scoped Shortcut token for direct pasting, optionally imports retained probe captures, and guides the real-event and recovery checks.

1. Create Financial Account card aliases from private mode-`0600` label files with the `billzebub account apple-wallet-alias` command in the maintenance container.
2. Issue a fresh `integration` token scoped only to `shortcut:claims:create`; copy it directly into the Shortcut Authorization header and do not retain it in a shell history or Git file.
3. Update the Shortcut endpoint URL to `/api/v1/ingestions/apple-wallet`. Existing `probe-2` Wallet bodies stay valid; new Wallet and PayLah Shortcuts should send `realtime-1` JSON with an explicit `source`.
4. Import retained probe bodies through the maintenance container. It has a read-only mount of only the probe `captures` directory and joins its dedicated read-only group; it never receives the probe bearer token.
5. Make one normal Apple Pay purchase, verify the new endpoint creates one provisional Claim, then wait for the next card statement and verify reconciliation.
6. Only after successful production capture and backfill, stop and remove the throwaway probe. Its old raw bodies must already be retained in the Billzebub Source Artifact store.

The production endpoint records exact bodies, maps Wallet instruments only through local aliases, routes PayLah events to the single active `paylah` Financial Account, uses the mapped Financial Account's currency for dollar-prefixed source text, and applies the configured owner timezone to the local Shortcut timestamp. Card-label comparison folds typographic apostrophes to ASCII and trims whitespace so Shortcut vs stored-secret punctuation does not create a false `unmapped_card`. Unknown Wallet instruments and a missing or ambiguous PayLah account remain blocking review conditions and create no Claim. Invalid Shortcut JSON opens an Attention Review. `source` values `apple-pay`, `apple_pay`, and `Apple Pay` normalize to `apple_wallet`.

After this parser upgrade, reprocess only the failed `apple_wallet_shortcut` Extractions you name. In the maintenance container, pass tonight’s two `unsupported_source` Extraction ids (or their Source Artifact ids):

```bash
billzebub apple-wallet reprocess --extraction-id <extraction-id> --extraction-id <extraction-id>
```

Do not bulk-reprocess the historical `invalid_payload_*` pile. After deploy, hard-delete that Shortcut/probe junk with a dry-run first:

```bash
billzebub imports purge-failed --dry-run
billzebub imports purge-failed --execute
```

The default filter is failed `apple_wallet_shortcut` / `paylah_shortcut` Extractions whose `failure_code` is `unmapped_card`, `invalid_json`, `invalid_amount`, `invalid_occurrence_time`, `invalid_card_label`, or starts with `invalid_payload_` / `unsupported_`. It never deletes accepted Extractions or any Extraction with Claims. Pass `--all-failed` only when you intend to include other failed Extractions under the same fail-closed rules. The command re-reads stored artifact bytes through ingest, is idempotent, and does not print payload bytes.

## Backup and restore

Schedule `scripts/nas/backup.sh` once daily with Synology Task Scheduler. It reads the host-managed PostgreSQL password secret, supplies it as `PGPASSWORD` to `pg_dump` inside the PostgreSQL container, verifies the custom-format dump with `pg_restore --list`, stores it privately, and retains 30 days. It refuses to run if that secret is missing, not a regular file, or empty, and never prints the password or backup filename. Do not back up the live PostgreSQL data directory as the restore strategy.

Run `scripts/nas/restore-drill.sh` after the first backup and periodically thereafter. It restores the newest dump into an isolated, network-disabled disposable PostgreSQL container and verifies the Alembic history without printing private database contents.

Configure Synology Hyper Backup to back up the private artifact store, logical backup directory, and secret directory. Its destination and encryption configuration are owner-controlled and outside this repository.

### Card payment Web Push

Generate VAPID keys once on the host using `vapid --gen` (from py-vapid),
from a private directory outside the repository with `umask 077`. Keep the
private PEM file mode `0600` and mount it read-only under `/run/secrets` in the
worker. Configure these variables for the API and worker:

- `BILLZEBUB_VAPID_PUBLIC_KEY`: the generated URL-safe public application key.
- `BILLZEBUB_VAPID_PRIVATE_KEY_FILE`: the private PEM path under `/run/secrets`.
- `BILLZEBUB_VAPID_CONTACT`: a `mailto:` contact for the VAPID claim.

No private key value belongs in compose environment variables or logs. Missing
key configuration disables push. `BILLZEBUB_REMINDER_HOUR` defaults to 9 in
Asia/Singapore. The worker needs HTTPS egress to the push service. The static
build serves `public/sw.js` at `/sw.js`; browser registration is added separately.

The payment metadata adapters are `citi-credit-8`, `dbs-credit-3`, and
`uob-credit-4` (with the existing Monopoly version prefix). Citi also stores
optional amount past due on the Extraction; UOB scopes payment facts to each
card in a combined statement. Payment labels are read from `pdftotext` layout
lines by column: a label may follow unrelated text on its line, and its value
may be beside it or under it in the same column.

A Citi card whose statement prints no statement date (7045) first takes it from its
payment due date and is marked derived. When another Citi card's statement from the
same cycle (6421) is already an accepted Extraction, shares the due date and lists
the card in its payment slip, the worker takes the real statement date, period and
minimum from it and records `sibling_link` in the Extraction's validation report.
Otherwise the derived date stays and one warning says so. Each distinct adapter
warning is logged once per extraction.

Check the adapters against real PDFs before any `--apply`. The probe is read-only
(no database, inbox or artifact writes) and prints, per card, which fields were
found plus dates and amounts, never rows, descriptions or card numbers:

```
python -m billzebub.statement_probe [--account <last4>] [--sibling FILE.pdf ...] \
    [--password-env NAME] FILE.pdf ...
```

`--account` is only for Citi statements that print no card number. `--sibling` names
another card's statement from the same cycle; the probe reads it only to fill a derived
statement date, and each card line reports `statement_date_source`.

Preview the latest statement per card with `billzebub statements reextract-latest
--all`, or use `--account <id>` for one card. Add `--apply` to use the existing
re-extraction path. Already accepted statements retain the existing reprocess
review requirement; excluded failures retain their audit/reconciliation flow.
The default dry-run only reads and prints the selected artifact and versions.
