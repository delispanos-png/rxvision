# RxVision — Operations (live server)

Live on Hetzner server `157.180.26.98`. Stack: Docker Compose (`docker-compose.prod.yml`).

## Current status
- **Domain:** `rxvision.gr` (Cloudflare). DNS records `app` + `adminpanel` → server (proxied).
- **Zone status:** `pending` until the registrar nameservers point to Cloudflare
  (`eric.ns.cloudflare.com`, `zelda.ns.cloudflare.com`). Until then the domains do not
  resolve publicly; the stack is fully up and reachable on the server.
- **TLS:** `CADDY_TLS=internal` (self-signed origin). Works behind Cloudflare in **Full**
  SSL mode. After NS cutover, switch to Let's Encrypt (see below).

## Demo login
- URL (after NS cutover): https://app.rxvision.gr
- Back-office: https://adminpanel.rxvision.gr
- Credentials are set via env (`SEED_DEMO_EMAIL`/`SEED_DEMO_PASSWORD`,
  `SEED_PADMIN_EMAIL`/`SEED_PADMIN_PASSWORD`) and printed by `seed.py`. **Change immediately.**

## Day-to-day (use the Makefile)
```bash
cd /opt/rxvision
make            # list targets
make ps         # status
make logs svc=api
make deploy     # rebuild + restart api & web after code changes
make seed       # (re)seed demo data
make smoke      # full-stack regression (login + every endpoint + web routes)
make test       # backend invariant tests
make backup     # one-off Mongo backup
make unseal     # unseal Vault after a restart
```

## Resilience (installed)
- **Auto-start on boot:** systemd `rxvision.service` runs `docker compose up -d` and then
  auto-unseals Vault (`infra/scripts/vault-autounseal.sh`). Containers also carry
  `restart: unless-stopped`. Enable/disable: `systemctl enable|disable rxvision`.
- **Vault auto-unseal:** on boot the unit unseals using `secrets/vault-init.json`. This
  trades some security for uptime (key sits on disk) — move to KMS auto-unseal for prod.
- **Nightly Mongo backup:** `/etc/cron.d/rxvision-backup` runs `infra/scripts/mongo-backup.sh`
  at 03:30 → gzip archives in `backups/` (last 14 kept). Restore:
  `docker exec -i rxvision-mongo-1 mongorestore --archive --gzip --drop < backups/<file>`.
- **Mongo file limit (08/12/2026):** every rs0 member runs with `nofile 64000` +
  `stop_grace_period 60s`. With the docker default (1024) mongod hit «Too many open files» →
  WT_PANIC → restart (52× on DB01). Stop mongod with `docker stop -t 60`.
- **Log retention:** docker json-file 20m×3 (`/etc/docker/daemon.json`), 04:00 trim of any
  `*-json.log` >50M (`/etc/cron.d/rxvision-log-trim`), journald 300M/30 days.

## Self-heal (Αυτοδιόρθωση) — `services/self_heal.py`
Celery beat `self-heal` every 5′ (fast lane, task `app.workers.self_heal.run`). Each step is
isolated; the result goes to `selfheal_state.last_run`, events to `selfheal_events`.
Admin page: `/admin/self-heal` (perm `cloud:read`; removing an index needs `cloud:ops`).

| Step | What it does |
|---|---|
| `check_members` | rs0 health, restart detection (uptime drop), replication lag >60s → alert |
| `check_connections` | connections >70% of the limit → alert |
| `ensure_profiler` | profiler level 1, slowms 200, `system.profile` 16MB (re-armed every run) |
| `collect_slow` | reads new profiler entries → daily stats per query *shape* (fields only, never values) |
| `auto_index` | creates an `auto_*` index for a frequent slow shape that no index covers |
| `verify_indexes` | after 24h marks each auto index effective/ineffective |
| `check_disks` | app node ≥80% → enqueue `prune` in `ops_commands` (6h cooldown); DB node → critical alert only |

**Auto-index brakes:** ≥20 runs/day, ≥10″ total, scanned/returned ≥500, ≤4 fields, tenant_id
first (ESR rule), 1 per collection/day, 3/day total, ≤30 indexes per collection, never on
`audit_logs`/selfheal collections. A shape that is slow *despite* an index → warning «needs code
change» (no auto action). Notifications: email to platform admins, SMS for critical, throttled
via `ops_alerts`. Auto indexes are recorded in `selfheal_indexes`; to keep one permanently, move
it into `core/db.py::INDEXES`.

## Re-seed demo data
```bash
docker compose -f docker-compose.prod.yml run --rm -e PYTHONPATH=/app api python scripts/seed.py
```

## Vault (IMPORTANT)
Single-node Vault starts **sealed** after any restart/reboot. Unseal:
```bash
bash infra/scripts/vault-unseal.sh
```
- Init keys & root token: `secrets/vault-init.json` (chmod 600, **never commit / back up securely**).
- The API degrades gracefully to env-based secrets while Vault is sealed, but tenant
  ΗΔΥΚΑ/ΓΕΣΥ credentials are only available once unsealed.
- **Production hardening:** move to auto-unseal (cloud KMS / Vault transit) so no on-disk
  unseal key is needed.

## Preview access (before DNS is live)
- App: **http://157.180.26.98/** · Adminpanel: **/admin** · login = the demo credentials printed by `seed.py`
- Self-service signup: **/register** (creates a tenant + 14-day trial; country GR→ΗΔΥΚΑ / CY→ΓΕΣΥ)
- Docker UI (Portainer): **http://157.180.26.98:9000**
- Plain HTTP preview block lives in `infra/docker/Caddyfile` — remove it once domains are live.

## Going fully live with public TLS (after NS cutover)
1. Point the `.gr` registrar nameservers to Cloudflare; wait for zone `active`.
2. In Cloudflare set SSL/TLS mode to **Full**.
3. One step (custom Caddy with caddy-dns/cloudflare is already verified to build):
   ```
   bash infra/scripts/enable-public-tls.sh <CLOUDFLARE_API_TOKEN>
   ```
   This sets `CADDY_TLS`/`CF_API_TOKEN` in `.env` and brings up Caddy with the DNS-01
   overlay (`infra/compose.tls.yml`).

## Security follow-ups (tracked)
- Rotate the Cloudflare API tokens shared in chat.
- Remove `typescript.ignoreBuildErrors` / `eslint.ignoreDuringBuilds` in `frontend/next.config.js`
  once `npm run typecheck` is clean.
- Change the demo owner password; disable the demo tenant before real onboarding.
- Add MFA enforcement, rate-limit middleware wiring, and backups (mongo dump cron).
