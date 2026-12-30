# Telegram_Work_Bot production deployment

Deployment guide for independent installations of Telegram Work Bot. Select a reviewed release or immutable commit of this distribution before deployment. Real commissioning is required on each target server.
Baseline: dedicated Ubuntu Server **24.04 LTS**, amd64 or arm64, local SSD,
Docker Engine from Docker's official Ubuntu apt repository and Compose plugin **>=2.24.4**.
The override requires `!override`/`!reset`. Python **3.12**, Git, OpenSSL, curl and CA certificates
are needed on the host. No repository constraint requires a different supported OS.

## PRE-DEPLOYMENT

### Topology and boundaries

```text
Internet Telegram API <--- outbound HTTPS ---> bot (long polling)
                                           notification-worker (scheduler + sender)
Browser ---> TCP 443 Caddy ---> web:8001 (UI, /auth, Web's own /api routes)
                             api:8000 (internal API only)
bot / web / api / notification-worker ---> db:5432
bot / web / api ---> shared service layer, not an extra network service
all application services ---> app_runtime (imports, photos, rotating logs)
db ---> postgres_data; Caddy ---> caddy_data + caddy_config
```

Bot uses shared Python services directly; it does not require a public API endpoint.
Web mounts existing API routers on the same origin. Caddy therefore forwards **all**
browser requests to `web:8001`, including `/api` and `/auth`.
The separate API remains internal; approval operations have no Web screen.
Web trusts forwarded headers from the private Docker upstream so HTTPS redirects and
exported photo URLs retain the public scheme. Its port is never published; do not add
an alternate untrusted ingress to that Docker network. Caddy sets forwarded headers.
No Telegram webhook or inbound bot port is required. One bot and one notification worker;
process-local Telegram FSM state is lost on restart. Do not scale bot replicas.

| Service / port | Exposure | Persistence / purpose |
| --- | --- | --- |
| Caddy 80/443 TCP | Public; 80 ACME + HTTPS redirect, 443 browser HTTPS | Certificate/account state in named volumes |
| SSH 22 TCP | Restrict to owner's administrator source IP/VPN policy | Host administration |
| PostgreSQL 5432 | Docker network only; no host binding | `twb-production_postgres_data` |
| API 8000, Web 8001 | Docker network only; no host bindings | Shared application state |
| Bot 8081 | Docker network only, health endpoint | Polling process, not delivery proof |
| Caddy admin 2019 | Container loopback only | Config health check |
| Worker | No port; `notifications` profile required | Queue in PostgreSQL |

Docker default bridge supplies internal service discovery and permits required egress.
Do not mark the network `internal: true`: bot/worker need Telegram and Caddy needs ACME.
Allow outbound DNS, HTTPS 443, time synchronization and Ubuntu/Docker package updates.
No database, health, API or Web plaintext port is forwarded through the router.

### Owner inputs and capacity

Before actual deployment, owner supplies final host/IP, an owned domain with A/AAAA
pointing to the server, ACME contact, backup destination/retention/off-host copy policy,
real BOT_TOKEN and test recipient, and SSH access policy. Domain/DNS/router changes
are **OWNER INPUT REQUIRED** and are not performed by this package.
Remove stale AAAA records unless IPv6 reachability/firewall is deliberately configured.
Start with 4 CPU threads, 8 GB RAM and 100 GB local SSD as a planning estimate, then
size by imports/photos and retained backup size. This is not a measured capacity guarantee.
Reserve at least 20% free disk and space for **two full backup sets plus a restore**,
images and PostgreSQL growth. Photos have a configured 20 MiB per-upload ceiling;
there is no global runtime quota. Do not delete historical photos/imports or DB rows
to free space. Expand storage or move validated backups under the agreed policy.

### Hardening and permissions

- Use a named sudo administrator, SSH keys, `PermitRootLogin no` and
  `PasswordAuthentication no`. Verify a second key session before applying SSH changes.
- Enable `unattended-upgrades` for Ubuntu security updates. Plan kernel/Docker reboots;
  validate health after reboot. Keep time synchronization enabled.
- UFW default deny inbound; permit SSH only from the chosen administrator CIDR and
  TCP 80/443. Apply equivalent IPv6 rules if IPv6 is used. Docker-published ports can
  bypass UFW; validate the actual external exposure and use Docker's supported
  forwarding firewall controls where needed. Production override publishes only 80/443.
- Docker is root-equivalent. Use `sudo docker`; do not grant general users the docker
  group or publish the Docker API. Docker daemon/data-root remains on the local SSD,
  outside OneDrive/iCloud/NFS and synchronized directories. Keep socket root-owned.
- Checkout `/opt/telegram-work-bot`: root-owned, readable, no secrets/runtime data.
  `/etc/telegram-work-bot`: root:root **0700**; `production.env`: root:root **0600**.
  `/srv/telegram-work-bot/backups`: root:root **0700**, sets **0700**, files **0600**.
- App image runs `app` (non-root), read-only root filesystem, `/tmp` tmpfs, no capabilities,
  `no-new-privileges`. Query `id app` in the selected image; do not assume numeric IDs
  across future images. Runtime root/directories owned `app:app`, mode **0700**;
  normal files may be 0644 inside these protected directories. Never chmod 777.
- PostgreSQL runs its image's `postgres` identity, data directory mode 0700.
  Named volume initialization supplies ownership; do not recursively chown DB files
  from the host. Initial POSTGRES_USER is the image-created database superuser;
  there is no built-in separate migration/application-role contract in this product.
  Protect credentials and internal boundary; introducing least-privilege DB roles
  requires separately tested grants for migrations/triggers/bootstrap, not guesswork.
- Caddy image runs root to bind low ports, with only NET_BIND_SERVICE and read-only root.
  Its data volume includes sensitive ACME keys; access only through root/Docker.
  Caddy certificate state is regenerated if lost; protect it in a separate host backup
  if retaining keys/account identity is required. Do not include it in source control.

### Secrets and settings

Copy [production.env.example](../ops/production.env.example) to the external secret file.
Never commit populated files, paste tokens into chat or print `docker compose config` /
`docker inspect` output from production. `production.py check` validates effective config
without printing values. Compose/container environment is visible to root/Docker operators.
No new secret store/provider is introduced.
The operations helper requires the explicit reserved project `twb-production` or a
`twb-restore-*` / generated proof/review project; it rejects generic dev/QA project names.
Never reuse these reserved names/volumes for another environment.

Mandatory: APP_IMAGE_TAG (full accepted **package commit**), POSTGRES_DB/POSTGRES_USER
(lowercase letters/digits/underscore, beginning with a letter), POSTGRES_PASSWORD
(`openssl rand -hex 32`, save directly into protected file), BOT_ENABLED=true,
BOT_TOKEN, PUBLIC_DOMAIN, ACME_EMAIL. Replace every placeholder locally on the server.
Do not use URL-special characters in the DB password: base Compose constructs DATABASE_URL.
`ENVIRONMENT=production` and `SESSION_COOKIE_SECURE=true` are fixed by the override.
There is no application signing-key variable: session/CSRF secrets are generated opaque
values, stored only as hashes; administrator password is provided interactively.

Optional variables and exact defaults are in the template: log level/rotation,
cookie name/TTL/touch interval, login rate limits/password minimum, fact-import limits,
photo limits and allowed work-report backdate window. Keep existing product defaults unless
the owner approves a business setting change. Container paths are fixed to
`/var/lib/telegram-work-bot/{imports,photos,logs}`; do not set host paths in that namespace.
No separate mandatory DATABASE_URL, API_PORT, WEB_PORT or BOT_HEALTH_PORT is needed.

Optional access requests (v0.1.2): leave `ACCESS_REQUESTS_ENABLED=false` until HTTPS,
Telegram polling and the notification worker are operational. To enable, set
`ACCESS_REQUESTS_ENABLED=true`, `ACCESS_PUBLIC_URL=https://<your-public-domain>`
(exact HTTPS origin, no path or trailing slash) and
`ACCESS_BOT_USERNAME=<your-bot-username>` (without @). The origin must match the
public browser URL; use your own token, bot name and domain. No public SMTP, IMAP
or Telegram webhook port is needed. Review the [access-request operating guide](ACCESS_REQUESTS_PILOT.md)
and [v0.1.2 update guide](RELEASE_V0.1.2.md) before enabling new-user intake.

Local disposable proof deliberately uses BOT_ENABLED=false and a synthetic token;
that configuration is not suitable for commissioned production.

## DEPLOYMENT

**Commands below are for a later authorized server execution, not executed here.**
Run as the administrator with sudo; commands with secret files run as root.

1. Install/update Ubuntu 24.04 LTS. Configure SSH/firewall/time/security updates as above.
   Install Docker Engine and Compose plugin following Docker's official Ubuntu apt
   installation instructions (<https://docs.docker.com/engine/install/ubuntu/>).
   Record installed Engine/Compose versions; `sudo systemctl enable --now docker`.
   Install `python3.12 git openssl curl ca-certificates unattended-upgrades`.
   Check local storage with `sudo docker info --format '{{.DockerRootDir}}'` and
   `findmnt`; it must not use synchronized/network storage. Do not reuse another app's DB.
2. Clone the public distribution and select the reviewed commit for your installation:

   ```bash
   sudo git clone https://github.com/alexnagor-eng/Telegram-Work-Bot.git /opt/telegram-work-bot
   cd /opt/telegram-work-bot
   # Replace with the full SHA of the reviewed public commit before continuing.
   PACKAGE_SHA=REPLACE_WITH_REVIEWED_PUBLIC_COMMIT_SHA
   sudo git switch --detach "$PACKAGE_SHA"
   test "$(sudo git rev-parse HEAD)" = "$PACKAGE_SHA"
   checkout_status=$(sudo git status --porcelain) || exit 1
   test -z "$checkout_status"
   ```

   Stop on any failed command. Do not deploy an unreviewed moving branch.
3. Create external directories and secret file, then edit locally without logging values:

   ```bash
   sudo install -d -m 0700 /etc/telegram-work-bot /srv/telegram-work-bot/backups
   sudo install -m 0600 ops/production.env.example /etc/telegram-work-bot/production.env
   sudoedit /etc/telegram-work-bot/production.env
   # Set APP_IMAGE_TAG=$PACKAGE_SHA, BOT_ENABLED=true, domain/contact and real secrets.
   ```

   Define a shell function for all subsequent commands (project name never changes):

   ```bash
   dc() { sudo docker compose --project-name twb-production \
     --env-file /etc/telegram-work-bot/production.env \
     -f /opt/telegram-work-bot/docker-compose.yml \
     -f /opt/telegram-work-bot/docker-compose.production.yml \
     --profile notifications --profile maintenance "$@"; }
   sudo python3.12 scripts/production.py --env-file /etc/telegram-work-bot/production.env \
     --project twb-production check
   ```

4. `dc pull db caddy`; `dc build api`. All app services use the same SHA-tagged image.
   Record image ID/digest without its environment. Archive the previous image for rollback;
   do not prune it. `dc run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile`.
5. `dc up -d --wait db`. A first start initializes PostgreSQL with the external credentials
   and local named volume. Changing POSTGRES_PASSWORD later does **not** rotate the existing
   role; rotate explicitly via protected DB administration and coordinated env/container
   recreation. Check `dc exec -T db sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`.
6. Initialize app volume ownership before any writers:

   ```bash
   dc run --rm --no-deps --user root --cap-add CHOWN --cap-add FOWNER --cap-add DAC_OVERRIDE --entrypoint sh migrate -c \
     'mkdir -p /var/lib/telegram-work-bot/logs /var/lib/telegram-work-bot/photos /var/lib/telegram-work-bot/imports && chown -R app:app /var/lib/telegram-work-bot && chmod 700 /var/lib/telegram-work-bot /var/lib/telegram-work-bot/logs /var/lib/telegram-work-bot/photos /var/lib/telegram-work-bot/imports'
   ```

7. **Migration backup prerequisite:** for an existing installation take the paired backup
   below **before** changing schema/image, with the old checkout/env available. Keep writers
   stopped for the entire subsequent migration and cutover. For the very first empty DB,
   explicitly record “new installation; no prior user data”; take the first backup after
   migration/bootstrap. An absent backup on an existing DB is a stop condition.
8. Controlled migration, never automatic on container restart:

   ```bash
   dc stop api web bot notification-worker
   dc run --rm migrate alembic heads
   dc run --rm migrate alembic upgrade head
   dc run --rm migrate alembic current
   dc run --rm migrate alembic check
   ```

   Expected single head/current **`0026_access_requests`**, check no pending schema changes.
   Capture exit codes and protected logs. On failure keep writers stopped and follow rollback.
   Application startup does not run migrations: production override removes that dependency
   and places migrate in the maintenance profile. Reboots must not rerun migration blindly.
9. `dc up -d --wait api web bot`; bootstrap first administrator once:

   ```bash
   dc exec api python -m telegram_work_bot.security.bootstrap_admin \
     --email admin@example.com --full-name "System Administrator"
   ```

   Password is entered twice interactively, never argv/env. Command refuses if an active
   SYSTEM_ADMIN already exists. Replace administrator identity with owner-provided values.
10. `dc up -d notification-worker`; `dc up -d --wait caddy` after DNS/firewall reachability.
    `dc ps --all` must show healthy db/api/web/bot/Caddy and running worker.
    No host HTTP application bindings exist. Check readiness inside containers:

    ```bash
    dc exec -T api python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/health/ready').status)"
    dc exec -T web python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8001/health/ready').status)"
    dc exec -T bot python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8081/health/ready').status)"
    # Substitute the owned domain; expect valid public TLS and 200 /login.
    curl --fail https://YOUR_DOMAIN/login --output /dev/null
    ```

11. Take first paired backup, restore into an isolated project, finish commissioning,
    and record exact package SHA/image IDs/revision/operator/date. Do not declare owner
    acceptance before OA-22 and all server-dependent checks pass.

## BACKUP

The helper stops **running or restarting** api/web/bot/worker, waits up to 60 seconds
for shutdown, dumps PostgreSQL with `pg_dump -Fc`, archives the entire runtime volume,
then resumes the same services. It never starts previously stopped writers; paused writers
are rejected. Maintenance archive/ownership containers temporarily receive only CHOWN,
FOWNER and DAC_OVERRIDE; ordinary app services retain cap_drop=ALL.
Schedule a maintenance window: Telegram conversations in memory will be interrupted.
No external/manual DB writers may run during backup/migration/restore. Caddy may serve
502 while Web is stopped. PostgreSQL custom dump is transactionally consistent; writers
are quiesced to pair DB references with file bytes. This assumes the single instance
and no writers outside this Compose project. Operations take an exclusive project lock;
do not concurrently run other Compose/Docker/migration actions outside that helper.

```bash
sudo python3.12 /opt/telegram-work-bot/scripts/production.py \
  --env-file /etc/telegram-work-bot/production.env --project twb-production \
  backup /srv/telegram-work-bot/backups/SET_NAME
```

SET_NAME must be new (e.g. UTC timestamp). Successful set contains database.dump,
runtime.tar.gz, manifest.json (SHA-256, revision, image tag); no INCOMPLETE marker.
Failure leaves INCOMPLETE; do not use it. Check service health after success **and failure**;
if automatic resumption fails, recover with `dc start api web bot notification-worker`
only for services known to have been running. Do not reuse an incomplete destination.
Checksums detect accidental corruption, not malicious replacement: treat backups as
trusted sensitive artifacts, protect copies/encryption/access, and keep encryption keys
outside the source and independently recoverable. Dumps contain personal data/session hashes.

Recommendation: daily backup outside peak hours, 7 daily + 4 weekly + 3 monthly sets,
adjust to measured disk usage/RPO. Do not silently delete unverified backups. Automate with
a root-owned systemd timer or cron using the exact helper and unique UTC directory name;
alert on nonzero exit, INCOMPLETE marker or newest successful set older than 26 hours.
Keep at least one validated off-host copy to the **owner-selected destination**;
an on-host copy alone cannot survive SSD/server loss. No cloud vendor is selected.
Initial RPO is up to 24 hours, RTO must be measured by the owner's restore drill.
Back up the protected environment/access material separately under the owner's key policy;
application backup deliberately excludes secrets and Caddy ACME keys.

## RESTORE

Use only trusted backup sets. **Never restore over a running/nonempty user DB**.
Provision a **new Compose project** with a separate external env file (new DB credentials,
same accepted image, BOT_ENABLED=false, synthetic local token), fresh named volumes,
and no Caddy or worker. Project name changes all default named-volume names.
Do not copy explicit external/shared volume names into a restore override.

```bash
# Define dr exactly like dc, but with --project-name twb-restore-YYYYMMDD
# and a separate protected --env-file. No public services will be started.
dr up -d --wait db
# Do NOT run migrate before restore: destination database must have no app tables.
sudo python3.12 scripts/production.py --env-file /etc/telegram-work-bot/restore.env \
  --project twb-restore-YYYYMMDD restore /srv/telegram-work-bot/backups/SET_NAME \
  --confirm-empty-target
dr run --rm migrate alembic current
dr run --rm migrate alembic heads
dr run --rm migrate alembic check
dr up -d --wait api web bot
```

Helper verifies SHA-256 and archive paths/types before writes, requires all writers stopped,
rejects nonempty app DB/runtime, runs atomic `pg_restore --single-transaction --exit-on-error
--no-owner --no-acl`, extracts files and assigns ownership to app. No hooks/migrations run.
Expected revision equals backup manifest. For a rollback backup from a previous schema,
use that previous application's image/checkout; do not automatically upgrade it.
DB and runtime restore are **not one atomic operation**: if either fails, keep all writers
stopped, mark target unusable and retry with a new disposable project/volumes. Preserve
original volumes and backup; do not attempt a partial production cutover.

Validate known DB objects/counts, one owner-approved report/import/photo byte hash,
Web login and service health. Record source backup hash, destination project, image,
revision, result and duration. Run a drill before commissioning and monthly thereafter.
Clean only the drill project's own disposable volumes after recording proof:
`dr down --volumes`. Never apply that command to `twb-production`.
For a real disaster cutover, deliberately select the verified restored project and its
volumes, stop the old instance, provision real secrets, enable bot/worker/proxy and
commission. Changing a project name does not magically attach old volume contents.

When the optional OCR worker is attached, stop it explicitly with the same project and both Compose files before using the operations helper to create a paired backup. The helper manages the base production services. Keep OCR stopped until the backup completes and restore validation passes. The OCR originals and revisions are part of PostgreSQL.

### Local recovery rehearsal

Use an isolated Compose project and synthetic credentials. Verify current/heads/check,
API/Web/disabled-bot health, database and runtime persistence, paired backup and
restore to empty volumes using the procedures above. Validate a known row and file
hash before cutover. The public ZIP contains the runtime and operations helper.

## COMMISSIONING

Record operator, date/time and evidence for each row. Current status is **NOT VERIFIED**
for real-server scenarios until the installer verifies them.

| Status | Responsible | Deadline | Risk | Check / evidence |
| --- | --- | --- | --- | --- |
| NOT VERIFIED | Deployment operator | Before cutover | Wrong candidate | Reviewed public package SHA and image IDs |
| NOT VERIFIED | Deployment operator | Before cutover | Schema mismatch | current/heads 0026_access_requests; Alembic check PASS |
| NOT VERIFIED | Deployment operator | Before cutover | Exposure / TLS failure | Valid domain certificate/renewal config, redirect, only intended ports reachable externally |
| NOT VERIFIED | Owner + operator | Before cutover | Access failure | Bootstrap admin, HTTPS login, secure cookie, CSRF protected action, representative Web/report/photo checks |
| NOT VERIFIED | Deployment operator | Before cutover | Lost persistence | Controlled app restart and host reboot; known DB record/photo preserved; all services return |
| NOT VERIFIED | Deployment operator | Before cutover | Unrecoverable data | First paired backup + independent restore drill; off-host copy and keys recoverable |
| NOT VERIFIED | Deployment operator | Before cutover | Worker stopped | Notifications profile active; worker running, queue advancing, no unresolved terminal failures |
| NOT VERIFIED | Owner + operator | Before cutover | Bot disconnected | Real BOT_ENABLED=true/token, test user Telegram ID bound, user opened bot; command/reply succeeds |
| **NOT VERIFIED (OA-22)** | Owner + operator | Real commissioning | Delivery failure | Verify workflow recipient delivery and a prepared daily/weekly schedule; check actual recipient messages and Web notification statuses/preferences |
| NOT VERIFIED | Deployment operator | Before cutover | Unnoticed outage | Monitoring checks, backup freshness alert, disk thresholds, restart recovery, operational responsibility assigned |

OA-22 requires real token/network/recipient/worker and eligible current scopes. Choose
the actual 09:00–10:00 **Europe/Moscow** digest window (weekly Monday); the scheduler
does not catch up a missed window. Quiet hours 22:00–08:00 suppress creation of new
scheduled jobs, not sending already queued jobs. Do not alter product scheduling logic.
Verify actual delivery before signing off on the installation.

## ROLLBACK

Application rollback and database recovery are separate decisions.

1. Failed startup without schema change: stop affected writers, inspect restricted logs,
   retain volumes, select the previous reviewed package checkout/image tag and its protected
   env configuration. Verify old code is compatible with **current schema**; rebuild/pin
   image if necessary, then `dc up -d --wait api web bot`, start worker/proxy and validate.
   Old image must be retained; Git checkout alone does not replace containers or DB state.
2. Failed migration: stop all writers. Record actual `alembic current`, migration exit/logs
   and DB state. PostgreSQL DDL is generally transactional, but do not assume every future
   migration is fully atomic. If current schema is proven unchanged and compatible, revert
   application as above. Otherwise restore **paired pre-migration backup** to fresh volumes,
   validate with previous image and switch intentionally after authorization for data cutover.
3. **0015 limitation:** downgrade raises `Cannot downgrade while Excel import history exists`
   if **any** fact_import_batches row exists, including CANCELLED/FAILED. Never delete batch
   history to force downgrade. Do not run destructive downgrade on shared/production data.
   Use validated backup/recovery or an authorized forward migration. Later revisions 0016–0025 add Materials history; restore a paired backup for rollback across the update.
4. Failed restore or corrupt backup: preserve old volumes, do not start the partial target,
   select another validated set and a new empty target. Recovery from an older backup loses
   later writes; owner must approve that data-loss window before real recovery.

## OPERATIONS

All app/db/Caddy services restart `unless-stopped` after a normal Docker/host restart;
Docker systemd enablement is required. Manually stopped services remain stopped; migrate
is one-shot and has restart=no. Docker health checks mark unhealthy but **do not restart**
containers. Dependencies control initial Compose startup, not runtime recovery.

| Event | Expected behavior / action |
| --- | --- |
| Host reboot / Docker restart | Named volumes survive; services previously running restart. Validate db, api/web/bot health, worker queue and HTTPS; migrations do not run automatically |
| Temporary DB outage | api/web readiness 503; return on DB recovery (local proof covers this). Requests may fail during outage; worker may exit and restart, retaining queued state |
| Bot/API restart | Durable DB/file history retained; bot dialogue FSM reset. Ask user to restart interrupted command; verify polling and Web health |
| Bot polling task fails | Bot may remain alive but health=503; operator investigates then `dc restart bot`. HTTP readiness does not prove Telegram connectivity/DB access |
| Worker exits | Restart policy restarts it; observe restart count/queue age. No dedicated worker health endpoint/heartbeat |
| Migration / startup failure | Keep writers stopped if schema uncertain; no retry-until-green schema mutation. Diagnose and use rollback procedure |

Minimum operator checks (root/sudo restricted, daily and after alerts):

- `dc ps --all`, container health/restart count (`docker inspect --format` only selected
  state fields; never full environment output), `dc logs --tail 100 SERVICE` locally.
- API/Web readiness includes DB SELECT; bot health only polling-task state. Check actual
  bot response after restart. Watch unhealthy >2 minutes and recurring restarts (>3/10 min).
- Worker must be running; Web «Уведомления» shows queue/status/errors. Investigate aged PENDING,
  expired CLAIMED lease (60s), FAILED_TERMINAL and repeated attempts. Transient sends have
  30/60/120/240s delay and fifth failure terminal. Retry only via authorized UI/API, never SQL.
  Claim crash after Telegram send can duplicate a notification; exactly-once external delivery
  is not guaranteed. A stopped process with no log error can still leave a stalled queue.
- `df -h`, `df -i`, `sudo docker system df`; warning 80%, urgent 90% disk/inode use or less
  than one backup+restore reserve. Do not prune active/rollback images or delete data volumes.
- Successful backup <=26h old, no INCOMPLETE marker, protected off-host copy current,
  latest restore drill PASS. Alerts require an owner-selected destination/channel; none is
  configured or sent by this package. Initially a named operator reviews locally each day.
- TLS expiry/renewal, Ubuntu updates/reboot requirement, external port check and access review.

### Logs and rotation

Docker stdout/stderr: `json-file`, **10 MiB × 5** per production container. App rotating files:
LOG_MAX_BYTES=10 MiB, LOG_BACKUP_COUNT=5, so up to roughly **60 MiB per configured service**
including current file. Runtime paths logs/api.log, web.log, bot.log, migrate.log,
notification-worker.log; migrations may primarily emit Alembic stdout instead of file.
The production worker command initializes existing redacting/rotating logging and logs
uncaught exceptions through it before exit; no product source or scheduler behavior changes.
Caddy does not enable access logs; operational/certificate logs use bounded Docker output.
PostgreSQL image logs to Docker stdout/stderr. Rotation is size-based, not a guaranteed
number of days; retention duration depends on traffic. Keep ERROR/WARNING evidence under
restricted access, do not enable debug or request/body logging in production routinely.

Existing redactor covers known bot/DB secrets, credential assignments, PostgreSQL URLs,
Telegram token patterns and formatted logging tracebacks. It does not sanitize arbitrary
print statements, third-party handlers installed later, shell output, Docker inspect/config,
or all personal data. Restrict log access, never share raw production logs and verify any
incident excerpt before exporting. No real-secret redaction test is requested/performed.

References: [base Compose](../docker-compose.yml),
[production override](../docker-compose.production.yml), [Caddyfile](../ops/Caddyfile),
[operations helper](../scripts/production.py),
[0015 downgrade guard](../alembic/versions/0015_excel_fact_import.py).
