# Decisions Log — RxVision

> Append-only ADR-style log of non-obvious decisions and their rationale.
> Newest at top. Date format: YYYY-MM-DD.

---

## 2026-09-24 — RxVision Connect

**D-035 · Το «ανοιχτό υπόλοιπο» είναι ΠΑΡΑΓΩΓΟ, όχι αποθηκευμένος μετρητής.**
`ConnectRepository.balances()` το υπολογίζει κάθε φορά από κινήσεις − επιστροφές − τακτοποιήσεις.
*Why:* ένας μετρητής που ξεσυγχρονίζεται παράγει **διαφωνία μεταξύ δύο φαρμακείων** — το
χειρότερο δυνατό σφάλμα σε κύκλωμα εμπιστοσύνης. Ίδια αρχή με τον watermark του συγχρονισμού:
η αλήθεια βγαίνει από τα δεδομένα, όχι από μετρητή.

**D-034 · Η κράτηση γεννιέται στην ΑΠΟΔΟΧΗ και λήγει μόνη της· το απόθεμα αλλάζει στην ΠΑΡΑΔΟΣΗ.**
Τρεις διακριτές στιγμές: εμφάνιση (τίποτα) → αποδοχή (κράτηση, beat κάθε 5΄) → «Παρέδωσα»
(απόθεμα + ledger και στα δύο φαρμακεία).
*Why:* αν δέσμευε η εμφάνιση, ένα αίτημα που δεν προχώρησε θα κρατούσε κλειδωμένο ξένο ράφι. Αν
το απόθεμα άλλαζε στην αποδοχή, μια συμφωνία που δεν υλοποιήθηκε θα άφηνε δύο λάθος αποθέματα.

**D-033 · Άγνωστο απόθεμα → `None`, ΟΧΙ μηδέν — και τότε απαντά άνθρωπος.**
`connect_availability.available_qty()` επιστρέφει `None` όταν το είδος δεν παρακολουθείται.
*Why:* **13 από τα 41.127 είδη** έχουν καταχωρημένο απόθεμα (μέτρηση 24/09/2026). Αν το άγνωστο
γινόταν μηδέν, το κύκλωμα θα έλεγε «κανείς δεν μπορεί να καλύψει» σε 15/15 φαρμακεία από την
πρώτη μέρα και θα έμοιαζε χαλασμένο. Απόφαση ιδιοκτήτη: ό,τι ξέρουμε απαντά αυτόματα, τα
υπόλοιπα ρωτούν τον φαρμακοποιό.

**D-032 · Οι κρατήσεις είναι ΚΑΘΟΛΙΚΕΣ, τα ποσοστά ανά δίκτυο.**
Το καθολικό όριο υπερισχύει πάντα του ποσοστού ομάδας· οι ενεργές κρατήσεις αφαιρούνται
ανεξαρτήτως δικτύου.
*Why:* αλλιώς δύο δίκτυα θα υπόσχονταν το ίδιο τεμάχιο (σενάριο 13 της προδιαγραφής) και το
φαρμακείο θα δεσμευόταν δύο φορές για κάτι που έχει μία.

**D-031 · Το Connect έχει ΔΙΚΕΣ ΤΟΥ ομάδες, αλλά ΚΟΙΝΟ μηχανισμό εισόδου.**
Απόφαση ιδιοκτήτη: ξεχωριστές ομάδες από τη συνομιλία. Για να μην υπάρξουν δύο αποκλίνοντες
μηχανισμοί, η εύρεση με ΑΦΜ και ο φρουρός συμμετοχής βγήκαν σε `services/pharmacy_directory.py`
και τους χρησιμοποιούν **και τα δύο** κυκλώματα.
*Why:* δύο αντίγραφα του «βρες φαρμακείο με ΑΦΜ» σημαίνουν ότι κάποιο φαρμακείο θα βρίσκεται
στο ένα κύκλωμα και «δεν θα υπάρχει» στο άλλο, χωρίς εξήγηση.

**D-030 · Το Connect χρησιμοποιεί `portal:manage`, ΟΧΙ νέο δικαίωμα `connect:*`.**
*Why:* τα δικαιώματα των ρόλων ζουν στη ΒΑΣΗ κάθε φαρμακείου και δεν ενημερώνονται αναδρομικά.
Νέο κλειδί θα άφηνε όλους πλην του ιδιοκτήτη έξω από πληρωμένο κύκλωμα — ακριβώς το λάθος που
μπλόκαρε 14 στα 15 φαρμακεία στη δοκιμή δυνατότητας.

---

## 2026-09-23 — πρόσθετα, συνομιλία φαρμακείων, σημειώσεις έκδοσης

**D-029 · Το `catalog_seed` εξαιρείται της 14ήμερης δοκιμής — αντ' αυτού «δείγμα».**
`addon_service.NO_TRIAL = {"catalog_seed"}`· ο πελάτης φορτώνει 10 προϊόντα ανά κατηγορία και
τα αφαιρεί καθαρά (μόνο όσα δεν πείραξε).
*Why:* η δοκιμή σε κύκλωμα που **παραδίδει δεδομένα** δεν αντιστρέφεται — μετά τις 14 ημέρες ο
πελάτης κρατά ολόκληρο τον κατάλογο. Το δείγμα δείχνει ποιότητα χωρίς να παραδίδει την αξία.

**D-028 · Η συνομιλία φαρμακείων ζει στις Ρυθμίσεις· καθημερινό σημείο εισόδου = το Topbar.**
Το κύκλωμα βγήκε από το κύριο μενού· τα αδιάβαστα φαίνονται σε εικονίδιο δίπλα στις ειδοποιήσεις.
*Why:* οι ομάδες και οι προσκλήσεις ρυθμίζονται μία φορά — δεν δικαιολογούν θέση στο μενού που
κοιτάς κάθε μέρα. Τα μηνύματα, όμως, θέλουν ορατότητα παντού, όχι μόνο σε μία σελίδα.

**D-027 · Η συνομιλία είναι δωρεάν core module, αλλά η πρόσκληση απαιτεί ΕΝΕΡΓΗ συνδρομή.**
Το module μπαίνει στα `_CORE_MODULES`· το `_subscription_block()` απορρίπτει πρόσκληση προς ΑΦΜ
χωρίς ενεργή συνδρομή — **η δοκιμαστική δεν αρκεί**, εκτός αν παραχωρηθεί ρητά.
*Why:* η αξία του δικτύου είναι ο λόγος να παραμείνεις συνδρομητής. Αν η δοκιμή έδινε πλήρη
πρόσβαση στο δίκτυο, το δίκτυο θα γινόταν ο φτηνός τρόπος να το χρησιμοποιείς χωρίς να πληρώνεις.

**D-026 · Η σειρά των εκδόσεων αποθηκεύεται ως συμπληρωμένη συμβολοσειρά (`vsort`), όχι πίνακας.**
`_vsort("1.48.2") → "001.048.002"`.
*Why:* η **MongoDB δεν συγκρίνει πίνακες στοιχείο-προς-στοιχείο** όπως η Python — χρησιμοποιεί το
μέγιστο στοιχείο. Έτσι η 1.37.189 έβγαινε πριν από την 1.48.2 και το χρονολόγιο ήταν ανάκατο.

**D-025 · «Ενεργό χωρίς πληρωμή» = απουσία γραμμής τιμολογίου `addon:<id>` — ΟΧΙ απουσία κάρτας.**
`addon_payment_amnesty.py`.
*Why:* το πρώτο κριτήριο («δεν έχει κάρτα») θα ανακαλούσε πρόσθετο πελάτη που **είχε πληρώσει**
με άλλο τρόπο (ΜΠΙΝΙΚΟΣ: `viva_transaction_id` + εξοφλημένο τιμολόγιο 970 €). Η πληρωμή
αποδεικνύεται από το παραστατικό, όχι από τον τρόπο πληρωμής.

**D-024 · Η ενεργοποίηση χρεώσιμου προσθέτου χρεώνει ΑΜΕΣΩΣ, αναλογικά — αλλιώς δεν ανοίγει.**
`billable_gate.py` (ένα σημείο απόφασης για `addons`/`eshop`/`messaging_topup`) +
`_prorated_addon()`/`activation_quote()` στο `addon_service`.
*Why:* η προηγούμενη συμπεριφορά έβαζε το κόστος μόνο στην **ανανέωση**, οπότε ετήσιος πελάτης
που άνοιγε πρόσθετο στη μέση της περιόδου το είχε δωρεάν ως τη λήξη (μετρημένη τρύπα ~86,58 €).
Τα seats και η αλλαγή πλάνου χρέωναν ήδη αναλογικά — τα πρόσθετα ήταν η εξαίρεση, όχι ο κανόνας.

---

## 2026-06-08 — T-06: wholesale price resolution (profitability correctness)

**D-023 · Resolve item wholesale cost by priority (source → masterdata → estimate), never 0.**
`IngestionEngine._effective_wholesale`: use the source feed's wholesale if present; else a
*real* (non-estimated) price from product masterdata; else estimate from retail via
`WHOLESALE_FALLBACK_MARGIN_PCT` (default 25%), flagged `wholesale_source="estimated"`.
`_resolve_items` no longer overwrites a known masterdata wholesale with 0.
*Why:* live ΗΔΥΚΑ doesn't return wholesale, so the old hardcoded `wholesale_price=0` made
`gross_profit == amount_claimed` (100% margin) — every profitability/margin number wrong for
real GR tenants. A real price source (masterdata import / PharmacyOne) is ideal but absent;
estimating from retail with a flagged, configurable margin makes analytics *approximately
right and transparent* instead of *definitely wrong*, and the masterdata path means prices
converge to real values as they become known. Estimation can be disabled (pct=0). ΓΕΣΥ and
synthetic data already carry real wholesale, so they're unaffected. Validated by py_compile +
isolated logic test + a new unit test (`test_effective_wholesale_resolution_priority`); full
pytest runs in CI (no backend deps locally). Follow-up: a real price-list/PharmacyOne feed.

---

## 2026-06-08 — Responsive section applied + TypeScript gate enabled

**D-022 · Responsive Phase A/B/C implemented; `tsc` made clean; type gate turned on.**
Applied the responsive/UX plan on `quick-wins` (QueryState on all 9 analytics pages,
charts/touch/grids, dead-UI removal, friendly errors, not-found/error pages). Then fixed
the 3 long-standing type errors and set `next.config.js typescript.ignoreBuildErrors:false`.
*Why:* the config comment itself said to remove the ignore "once typecheck is clean" — it now
is (`tsc --noEmit` = 0, `next build` exit 0 with the gate on), so future type regressions now
fail the build (real safety). ESLint stays skipped (`ignoreDuringBuilds:true`) until a separate
lint pass (T-16). Modal migration (T-14) and Phase D (T-15) were deliberately deferred — they
want a visual/browser review, which this environment can't do. *Caveat:* all validation was
static (tsc + build); a device/emulator + axe/Lighthouse pass is still the final gate.
Autonomous overnight loop did not run — work was done supervised in the morning instead.

---

## 2026-06-07 — Full audit + responsive/UX reports

**D-020 · Comprehensive audit delivered as documentation only; responsive/UX done statically.**
Produced the full report set (architecture/tech-stack/tech-debt/security/responsive/ui-ux/
fixes-plan/quick-wins) + `docs/audit-summary.md` (scores, top-20) + `docs/execution-roadmap.md`
+ memory files (`changelog-ai.md`, `handoff.md`). Two parallel read-only subagents did the
frontend responsive and UI/UX passes.
*Why / caveat:* no browser or Docker in the authoring env, so the responsive audit is a
**static code-level analysis** (Tailwind/layout/breakpoints), not visual rendering at the 13
target widths — explicitly flagged in every report; a live emulator/device + axe/Lighthouse
pass is the required final gate. Scores are point-in-time and the Security score is provisional
until the implemented fixes run live (`pytest` + `docker compose up`). Chose to keep the
existing earlier reports and *annotate via* `audit-summary.md`/`changelog-ai.md` rather than
rewrite them, so history is preserved. Headline scores: overall 64, architecture 78, security
68*, code-quality 60, maintainability 62, scalability 55, responsive 62, UX 64 (a11y 45).

---

## 2026-06-07 — T-01: Vault mandatory in production

**D-019 · No in-memory secret fallback in production; fail-fast at boot.**
`VaultService._degrade` seeds the in-memory dev store ONLY when `not is_production`; in
prod it just logs. New `assert_ready()` (called in `main.lifespan`, alongside
`assert_production_secrets`) raises if prod has no authenticated Vault client.
*Why:* closes C2 — previously a misconfigured prod booted "successfully" on an in-memory
store seeded from env defaults, silently defeating secrets management and losing tenant
ΗΔΥΚΑ/ΓΕΣΥ credentials. Fail-fast at boot is the correct posture for a secrets backend.
Dev keeps the graceful fallback so local work needs no Vault. Chose a boot-time
`assert_ready()` over raising in the module-singleton constructor so importing the module
never crashes (tests, tooling) — only actually *starting* prod does.
*Scope note:* per-tenant peppers already read from Vault when present; provisioning a
*random* per-tenant pepper at tenant creation (instead of deriving from the global one) is
deferred to **T-09** because it touches anonymization/data-continuity and wants a test.

---

## 2026-06-07 — T-05: rate limiting + MFA verification

**D-018 · Redis fixed-window rate limiting (self-built) + real TOTP MFA.**
Rate limiting: a small `app/core/ratelimit.py` using the existing Redis (`redis.asyncio`),
applied as a FastAPI dependency to tenant login, platform login, forgot-password,
reset-password (per-IP, X-Forwarded-For aware). MFA: `pyotp` TOTP verified in
`auth_service.login` when `mfa_enabled`; a correct password but missing/invalid code
returns `{"mfa_required": True}` → router raises 401 `mfa_required`.
*Why (rate limiting):* built our own over adding `slowapi` — zero new infra, uses the
Redis we already run so limits hold across the prod `--workers 2` (in-memory wouldn't).
**Fail-open** on Redis errors: a Redis outage must not lock everyone out of login
(availability > perfect throttling for an auth gate). Per-IP fixed-window is the MVP
baseline; per-account limiting is a possible later refinement.
*Why (MFA):* closes the M6 hole where `mfa_code` was accepted and ignored. Used `pyotp`
(standard TOTP) rather than hand-rolling HOTP/TOTP. Returning a distinct `mfa_required`
after a correct password is standard 2FA UX (the small enumeration signal is acceptable
once the password is already proven). Enrollment (secret generation/QR/recovery codes) is
deliberately **out of scope** → tracked as T-08; no user is `mfa_enabled` yet, so nothing
breaks today, but the verification path is now correct and enforced.

---

## 2026-06-07 — T-04: tenant/platform JWT domain separation

**D-017 · Separate signing key + audience per identity class.**
Platform-admin tokens are now signed with a dedicated `JWT_PLATFORM_SECRET` and carry
`aud=rxvision/platform`; tenant tokens keep `JWT_SECRET` and carry `aud=rxvision/tenant`.
Added `decode_platform_token` (verifies the platform key + audience); `get_platform_admin`
and `PlatformAuthService.refresh` use it. `decode_token` now verifies the tenant audience.
*Why:* closes H1 — with one shared key a platform token could be replayed as a tenant
context (and vice versa). Two independent factors (key AND audience) give defense in depth:
a cross-class token now fails at the signature layer. Chose HS256 + separate secrets over
asymmetric RS256 to stay minimal/consistent with the existing setup (revisit if keys ever
need to be distributed to verifiers that shouldn't sign). The prod-secrets gate (D-014)
now also rejects a default/blank `JWT_PLATFORM_SECRET`, and the sentinel check became a
substring match (the platform default contains `change-me-dev-only`).
*Deploy impact:* tokens issued before this change lack `aud` and will be rejected →
all users and platform admins must log in again once after deploy. Acceptable one-time cost.

---

## 2026-06-07 — AI Tech Lead persistent working environment

**D-016 · Repo-native AI operating system in `docs/ai/` + `scripts/ai/`.**
Built a persistent environment so future sessions resume losslessly and work survives
SSH disconnects: three-layer model — living state (`project-state`/`todo`/`decisions`/
`journal`), operating manual (`RESUME`/`HANDOFF`/`TMUX`/`LONG-RUNNING-TASKS`/
`CONVENTIONS`), and tools (`rxvision-tmux.sh`/`session-start.sh`/`run-task.sh`).
*Why:* the repo must be the single source of truth — no context may live only in a chat
window. Chose plain Markdown + small shell scripts over any tooling/daemon so it is
greppable, diff-able, and dependency-free. tmux (everything, incl. the Claude CLI, runs
inside it) gives disconnect survival with zero infrastructure. Alternatives rejected:
external task tracker (state leaves the repo); the harness's in-session Task tools
(ephemeral, don't persist across sessions); a DB-backed system (overkill, fragile).
Run logs go to a self-ignoring `docs/ai/runs/` so no existing file needed modifying.

---

## 2026-06-07 — Mongo/Redis auth + Vault TLS (completes #7/#8; supersedes D-005/D-006)

**D-011 · Mongo auth via auto-generated keyfile in a named volume.**
`mongod --auth --keyFile`; the keyfile is generated with `openssl rand` inside the
container entrypoint (as root) into the `mongo_keyfile` volume, then chmod 400 +
chowned to mongodb. Root user from `MONGO_INITDB_ROOT_*`; `mongo-init` authenticates
to run `rs.initiate`. Creds embedded in `MONGODB_URI` (`authSource=admin`).
*Why:* a host-mounted keyfile hits ownership/permission errors (mongod refuses a
keyfile not owned by its user); generating in-container side-steps that and keeps no
secret in the repo. Alternatives rejected: committing a static keyfile (secret in
git); host file mount (perm pain). Supersedes **D-006** (localhost-bind-only stopgap).

**D-012 · Redis auth via `requirepass`; healthcheck uses `-a`.**
Password in `REDIS_PASSWORD`, embedded in `REDIS_URL`/`CELERY_*`.
*Why:* simplest real auth for Redis; healthcheck must authenticate or it reports
unhealthy.

**D-013 · Vault TLS with a self-signed cert generated on the host.**
`gen-vault-tls.sh` writes `infra/docker/vault/tls/{vault.crt,vault.key}` (gitignored,
SANs: vault/localhost/127.0.0.1); mounted into Vault; only `vault.crt` mounted into
api/worker/beat; hvac verifies via `VAULT_CACERT`; unseal scripts use https + CACERT;
systemd `ExecStartPre` + Makefile `up` generate it.
*Why:* host generation reuses the repo's existing "secrets-on-host, scripts-manage"
pattern (cf. `secrets/vault-init.json`) and avoids depending on openssl/bash being
present in the Vault alpine image. We verify with the CA (not `-tls-skip-verify`) so
MITM on the Docker network is actually prevented. Supersedes **D-005** (TLS deferred).
*Note:* this is the INTERNAL Vault cert only — unrelated to public site TLS (see D-015).

**D-015 · Public TLS: Let's Encrypt via Cloudflare DNS-01.**
DNS for `rxvision.gr` is managed by Cloudflare; the user wants a Let's Encrypt cert,
**not** a Cloudflare-issued cert. Chosen method: DNS-01 through the Cloudflare API
(the existing `infra/compose.tls.yml` custom Caddy build + `enable-public-tls.sh`).
*Why:* DNS-01 issues a real Let's Encrypt cert and uses the Cloudflare API only to
write a temporary TXT record — so the cert is NOT "from Cloudflare," satisfying the
requirement. Works behind the Cloudflare proxy (orange cloud) and needs no open 80/443.
*(Corrects an earlier misread that flagged this path as wrong.)*
*Secret handling:* the `CF_API_TOKEN` (scope Zone→DNS→Edit) lives ONLY in the
server's `.env`. It must never be pasted in chat or committed. The current
`enable-public-tls.sh` takes the token as a CLI arg (leaks to shell history /
process list) — flagged for hardening (todo T-07).

**D-014 · Prod-secrets gate extended to DB connection URIs.**
`assert_production_secrets` now also fails if `MONGODB_URI`/`REDIS_URL` contain the
`change-me-dev-only` sentinel while `ENV` is prod/staging.
*Why:* the dev DB passwords embed the sentinel, so this catches "shipped the dev
.env to prod" for databases too, not just JWT/pepper.

---

## 2026-06-07 — Quick-wins implementation scoping

**D-008 · Reset tokens hashed + atomic single-use.**
Store only `sha256(token)` (`reset_token_hash`), never the raw token; consume via
a single `find_one_and_update` gated on `status=="active"` and unexpired.
*Why:* plaintext tokens leaked via DB/backup were usable; lookup-then-update was a
double-use race. SHA-256 (not Argon2) is sufficient because the token is 256-bit random.

**D-007 · Reject `padmin` tokens in tenant context.**
`get_current_context` now refuses platform tokens and missing `tid`.
*Why:* both identities share one signing key; without this, a platform token could
be replayed as a tenant context. Symmetric to the existing `get_platform_admin`
check that rejects tenant tokens.

**D-006 · Mongo/Redis/Portainer bound to `127.0.0.1`, NOT full auth.**
For quick-wins #7/#8 we bound ports to localhost instead of enabling credential auth.
*Why:* Mongo replica-set auth needs a keyfile + credentials threaded through
`MONGODB_URI`/`REDIS_URL` (a coordinated `.env` change that breaks existing local
setups). Localhost binding closes LAN/public exposure with zero risk. Full auth is
tracked in `docs/todo.md` (T-02).

**D-005 · Vault TLS deferred, not half-applied.**
Left `tls_disable=1` in `vault.hcl`; only firewalled Portainer.
*Why:* setting `tls_disable=0` without provisioned certs **fails Vault boot** and
requires updating the unseal scripts (https + skip-verify) and `api_addr`. Not a
config-only quick win — bundle with prod-TLS work (T-03).

**D-004 · Page-size capped in two layers.**
Hard `MAX_PAGE_SIZE=500` clamp inside `BaseRepository.find` (defense-in-depth) plus
`Query(ge=, le=)` validation on endpoints.
*Why:* endpoint validation gives clean 422s; the repo clamp protects any future
caller that bypasses the endpoint constraint.

**D-003 · CI gates: ruff+pytest blocking, the rest advisory.**
mypy, frontend `tsc`, and `next lint` run with `continue-on-error`.
*Why:* the codebase has never had a clean type pass and ships with
`ignoreBuildErrors`. A hard type gate on day one would block every PR. Make it
visible first, drive to zero, then flip to blocking + remove the ignores.

---

## Pre-existing architectural decisions (reconstructed from code/docs)

**D-002 · Tenant isolation by construction.**
All tenant DB access goes through `BaseRepository`, which injects `tenant_id` into
every filter/insert and prepends it to every aggregation.
*Why:* isolation enforced by the type, not by developer discipline. Caveat:
`IngestionEngine`, `ingestion.py`, and `admin.py` bypass this with raw
`shared_db()` + manual filters — correct today but a latent leak (see todo T-06).

**D-001 · Money as integer cents; PII pseudonymized pre-write.**
Currency is integer cents end-to-end; raw national IDs (AMKA) are HMAC-SHA256
pseudonymized before any persistence and never stored raw.
*Why:* avoids float rounding in financial analytics; GDPR data-minimization for
special-category health data. Weakness: default global pepper makes pseudonyms
reversible — addressed by quick-win #1 fail-fast (T-01 for full Vault rollout).

**D-0xx · Η ποσότητα που δόθηκε είναι δεδομένο, όχι σημαία (v1.55.0).**
Νέο `prescription_items.executed_qty` (πάντα ακέραιο). Το `is_executed` σημαίνει πλέον ρητά
«πλήρως εκτελεσμένη». *Why:* η ΗΔΥΚΑ δίνει «Υπόλοιπο» ανά γραμμή — μια συσκευασία 2 τεμαχίων με
το 1 δοσμένο ΔΕΝ είναι ανεκτέλεστη. Η σύμπτυξη σε ναι/όχι χρέωνε ολόκληρη τη γραμμή ως χαμένη
(232.885 € ψεύτικης απώλειας σε 17.093 γραμμές) και έκρυβε το φάρμακο από τους ελέγχους
αλληλεπίδρασης. Απορρίφθηκε η επανα-άντληση: το `details.outstanding` υπήρχε ήδη στη βάση.

**D-0xx · «Ανακτήσιμο» = ΛΟΓΟΣ + ΡΟΛΟΪ, σε ένα σημείο (v1.56.0).**
`services/recoverable.py` (`mongo_filter`/`reason`/`RECOVERABLE_CASE`), κατώφλι = ΑΡΧΗ ΗΜΕΡΑΣ.
*Why:* η περίπτωση εκτέλεσης μόνη της δεν αρκεί — 25.217 από 26.778 «ανακτήσιμες» είχαν ήδη
λήξει. Ρητά ΔΕΝ εφαρμόζεται σε ιστορικές μετρήσεις: «χάθηκε» (γεγονός) ≠ «ανακτήσιμο» (πράξη
σήμερα).

**D-0xx · Τα μηνύματα υπακούν στη νομοθεσία, όχι στην κοινή λογική (v1.57.x).**
Το υπόλοιπο ΜΙΑΣ εκτέλεσης κλειδώνει στο φαρμακείο που την ξεκίνησε· οι επόμενες εκτελέσεις
είναι ελεύθερες. *Why:* ο Σύμβουλος έλεγε ότι τα ανεκτέλεστα «θα καταλήξουν σε άλλο φαρμακείο»
— ψευδές. Ο κανόνας μπήκε και στο SYSTEM prompt του Copilot, γιατί χωρίς αυτόν το μοντέλο
παράγει μόνο του τη λάθος (κοινώς λογική) παραδοχή.

**D-0xx · Το μέλος ομάδας είναι ΨΕΥΔΩΝΥΜΟ, όχι εγγραφή ασθενή (v1.58.0).**
`patient_groups.members[].pseudo_id` = HMAC(ΑΜΚΑ, pepper). *Why:* είναι ντετερμινιστικό, οπότε
δέχεται ΑΜΚΑ ατόμου χωρίς δεδομένα και το μέλος συνδέεται μόνο του με την πρώτη συνταγή — το
κλειδί για δομή που μπαίνει με 40 τροφίμους. Το ακατέργαστο ΑΜΚΑ δεν αποθηκεύεται ποτέ.
⚠ `patients_anonymized._id` (ObjectId) ≠ `pseudo_id`: οι εκτελέσεις δείχνουν στο πρώτο.

**D-0xx · Οι χρεώσεις δομής ΠΑΡΑΓΟΝΤΑΙ, δεν αποθηκεύονται (v1.59.0).**
Χρέωση = Σ `patient_share` των εκτελέσεων των μελών, τη στιγμή που ρωτάμε. Αποθηκεύονται μόνο
εισπράξεις και χειροκίνητες χρεώσεις. *Why:* γραμμές ανά εκτέλεση θα ήθελαν συγχρονισμό, και
κάθε επανα-άντληση θα άφηνε διπλή ή ξεπερασμένη γραμμή. Ρητά ΚΑΜΙΑ κατανομή πληρωμής σε
συνταγές (ούτε FIFO) — δεν ξέρουμε τι πλήρωσε τι, και δεν το κατασκευάζουμε.

**D-0xx · Η δομή χρωστά ΜΟΝΟ τη συμμετοχή (v1.59.0).**
Ό,τι καλύπτει το ταμείο τρέχει αμετάβλητο στην Αποζημίωση και δεν εμφανίζεται στην οθόνη της
δομής. *Why:* διευκρίνιση ιδιοκτήτη — η δομή είναι πελάτης σαν κάθε άλλον· η μόνη διαφορά είναι
ότι δεν κόβεται απόδειξη εκείνη τη στιγμή.

**D-0xx · Η πύλη ακολουθεί ΣΥΓΚΑΤΑΘΕΣΗ, όχι συγγένεια (v1.60.0).**
`services/portal_access.py`: γονική μέριμνα (αυτόματη, παύει στα 18 μόνη της) · εξουσιοδότηση
(ρητή, ανακλητή) · ο εαυτός. Ενήλικο μέλος ΔΕΝ βλέπει άλλο ενήλικο επειδή «είναι οικογένεια».
*Why:* θα ήταν γνωστοποίηση δεδομένων υγείας. Η ηλικία υπολογίζεται σε κάθε ανάγνωση από το
ΑΜΚΑ (`utils/amka.py`)· αστοχία → ενήλικος (fail closed).

**D-0xx · ΜΙΑ μηχανή λιστών για δύο κυκλώματα (v1.62.0).**
`services/group_lists.py`. *Why:* τα ίδια ερωτήματα απαντούν στο «τι πήρε ο μπαμπάς» και στο
«τι να έχω έτοιμο για 40 τροφίμους». Δύο αντίγραφα θα απέκλιναν — και οι κανόνες δεν είναι
προφανείς (ανακτήσιμα ≠ ανεκτέλεστα, υπόλοιπο τεμαχίων ≠ ποσότητα, next_open_date ≠ αφαίρεση
θέσεων αλυσίδας).

> Template for new entries:
> **D-NNN · <decision>.** <what changed>. *Why:* <rationale / alternatives rejected>.

## 2026-09-27 — Θέσεις ≠ Χρήστες (διευκρίνιση ιδιοκτήτη)

**Απόφαση:** οι *χρήστες* είναι ο κατάλογος του προσωπικού· οι *θέσεις* είναι πόσοι μπορούν να
είναι συνδεδεμένοι **ταυτόχρονα**. Ένα φαρμακείο με 15 άτομα σε βάρδιες και 3 θέσεις είναι
φυσιολογικό. **Δοκιμή = πάντα 1 θέση**· με συνδρομή, οι θέσεις του πακέτου.

**Γιατί:** αναφορά QA είχε παρουσιάσει το «χρήστες > θέσεις» ως βουβή παγίδα. Δεν είναι — είναι
το μοντέλο. Το εύρημα και η προτεινόμενη ειδοποίηση αποσύρθηκαν.

**Συνέπεια:** να μη δημιουργηθεί ποτέ ειδοποίηση «έχεις περισσότερους χρήστες από θέσεις». Το
πραγματικό κενό είναι το μήνυμα του ορίου, που σε δοκιμή προτείνει αναβάθμιση θέσεων — αδύνατη.

## 2026-09-27 — Το εγχειρίδιο ζει στο repo αλλά διαβάζεται στην εφαρμογή

**Απόφαση:** μία πηγή αλήθειας = `docs/USER_MANUAL.md`. Ο `deploy.sh` το αντιγράφει σε
`frontend/public/user-manual.md` **πριν** το build· η σελίδα `/manual` το εμφανίζει.

**Γιατί:** ο πελάτης δεν είχε κανέναν τρόπο να δει το εγχειρίδιο. Αντίγραφο στο frontend θα
απέκλινε· τοποθέτηση μόνο στο frontend θα έσπαγε τη ροή συγγραφής.

**Συνέπεια:** αλλαγή στο εγχειρίδιο **χωρίς deploy** δεν φτάνει στον πελάτη.

## 2026-09-27 — Η βοήθεια «?» εξηγεί ΜΗΧΑΝΙΣΜΟ, όχι οθόνη

**Απόφαση:** κάθε εγγραφή `lib/help.ts` έχει `logic` («Πώς δουλεύει» — τι συμβαίνει από πίσω,
με ποιον κανόνα, τι ΔΕΝ κάνει μόνο του) και `how[]` («Πώς το κάνεις» — αριθμημένα βήματα).
Το παλιό «Τι βλέπεις εδώ» υποβαθμίστηκε σε προαιρετικό γλωσσάρι.

**Γιατί:** ρητή παρατήρηση ιδιοκτήτη σε πραγματικό πάνελ: *«πόσο από αυτό θα ξέρει κάποιος τι
πρέπει να κάνει»*. Η περιγραφή οθόνης δεν διδάσκει δουλειά.

**Συνέπεια:** κάθε νέα σελίδα χρειάζεται `logic` + `how`, αλλιώς η βοήθειά της είναι ημιτελής.


## ADR-2026-09-27-c · Πιστότητα & PharmaCat μέσα στο Partner API (ο κύκλος συνεργασίας)

**Απόφαση.** Το Partner API εκθέτει το **πρόγραμμα επιβράβευσης** και το **PharmaCat** στα
εμπορικά προγράμματα φαρμακείου, και δέχεται **καλάθια πωλήσεων** που πιστώνουν πόντους αυτόματα.

**Γιατί.** Τα εμπορικά προγράμματα δεν έχουν πρόγραμμα επιβράβευσης, και δεν έχουν την εικόνα της
αγωγής του ασθενή από την ΗΔΥΚΑ. Έχουμε και τα δύο. Άρα υπάρχει ανταλλαγή στην οποία **κερδίζουν
και οι δύο πλευρές χωρίς σύγκρουση**:

- Δεν πατάμε στα πόδια τους: κανένα τιμολόγιο, κανένα παραστατικό, καμία τιμολόγηση.
- Τους δίνουμε κάρτα πιστότητας στο ταμείο τους και κλινικό έλεγχο που **δεν μπορούν** να κάνουν
  μόνοι τους (συνταγές από **άλλα** φαρμακεία).
- Παίρνουμε τις ελεύθερες πωλήσεις — το μισό φαρμακείο που η ΗΔΥΚΑ δεν δείχνει.

Ο κύκλος: καλάθι → πόντοι → επιστροφή πελάτη → περισσότερα καλάθια → πληρέστερη εικόνα → καλύτερος
έλεγχος. Η αντικατάσταση γίνεται δύσκολη από **συσσωρευμένη αξία**, όχι από κλείδωμα.

**Πέντε αποφάσεις που κρατούν:**

1. **Καμία συγκεκριμένη σύσταση προϊόντος.** Επιστρέφουμε **κατηγορίες** ΜΗ.ΣΥ.ΦΑ. Η κλινική
   κρίση μένει σε μας, η εμπορική απόφαση (ποιο προϊόν, ποια τιμή, ποιο απόθεμα) σε αυτούς. Αν
   προτείναμε μάρκα, θα μπαίναμε ανάμεσα στον συνεργάτη και την τιμολόγησή του — και θα δίναμε
   συμβουλή χωρίς να ξέρουμε το ράφι του.
2. **Πόντοι μόνο σε μη-συνταγογραφούμενα.** Τα rx έχουν κρατική διατίμηση· επιβράβευση πάνω τους
   είναι έκπτωση σε ρυθμιζόμενη τιμή. Ίδιος κανόνας με την έκπτωση καλαθιού στην πύλη.
3. **`pos_earn_enabled` κλειστό εξ ορισμού.** Οι πόντοι κοστίζουν πραγματικά €. Κανείς εκτός του
   φαρμακοποιού δεν τους ανοίγει, και το πεδίο δείχνει την επίπτωση **σε ευρώ** πριν σωθεί.
4. **Ιδεμποτεντία σε κάθε κίνηση αξίας** (`dedup_key`). Χωρίς αυτό, ένα timeout στο ταμείο ξοδεύει
   δύο φορές το πορτοφόλι του πελάτη ή χαρίζει δύο φορές πόντους. Δεν είναι κομψότητα — είναι
   λάθος που πληρώνει κάποιος.
5. **Το ταυτοποιητικό στοιχείο ταξιδεύει ΜΙΑ φορά.** Γέφυρα `partner_customers`: μετά τη σύνδεση
   χρησιμοποιείται ο **δικός τους** κωδικός. Κανένα δικό μας id δεν φεύγει ποτέ. Κοινό τηλέφωνο
   (οικογένεια) → **άρνηση σύνδεσης**, γιατί λάθος ταίριασμα δεν βάζει μόνο πόντους σε άλλον —
   βάζει **αγωγή** άλλου.

**Σύνορο πληρωμένου προσθέτου.** Ο έλεγχος πάνω στην **αγωγή** είναι το `drug_interactions`, όχι
το PharmaCat — ίδιο σύνορο με το εσωτερικό API. Το API δεν επιτρέπεται να χαρίζει από την πίσω
πόρτα ό,τι πουλάμε από την μπροστινή· υπάρχει αυτόματος έλεγχος που το επιβάλλει.

**Τι απορρίψαμε.** Endpoint αναζήτησης μελών με ονόματα: το εμπορικό έχει ήδη το όνομα του πελάτη
του, άρα θα εξέθετε λίστες ονομάτων χωρίς κανένα αντάλλαγμα. Η σύνδεση με ΑΜΚΑ/κινητό καλύπτει
την ανάγκη με μικρότερη επιφάνεια.

**⚠ Προς επιβεβαίωση από τον ιδιοκτήτη.** Η αντιστοίχιση πελάτη γίνεται με **ΑΜΚΑ ή κινητό**, πίσω
από το ευαίσθητο `patients:read` (με ρητή αποδοχή GDPR) και καταγραφή. Είναι απόφαση GDPR που
υλοποιήθηκε με τη συντηρητικότερη εκδοχή· αν ο ιδιοκτήτης θέλει **μόνο** ΑΜΚΑ, ή χειροκίνητη
αντιστοίχιση από τον φαρμακοποιό, αλλάζει σε μία συνάρτηση (`partner_customers.resolve`).

## ADR-2026-09-28-a · Κερδοφορία: ένας ορισμός, το σύνολο της εκτέλεσης μοιράζεται

**Πρόβλημα (μετρημένο).** Ίδιος μήνας, ίδια σελίδα: κεφαλίδα 4.145€, «ανά σκεύασμα» 5.578€, «ανά
κατηγορία» 7.496€. Τρεις πηγές τιμής (σύνολο εκτέλεσης · λιανική γραμμής × τεμάχια *συνταγής* ·
*μέγιστη ιστορική* λιανική προϊόντος) για το ίδιο μέγεθος.

**Απόφαση.** Το σύνολο κάθε εκτέλεσης (ΗΔΥΚΑ) είναι η μόνη αλήθεια. Κάθε ανάλυση το **μοιράζει**·
καμία δεν έχει ανεξάρτητα ποσά. Έσοδο γραμμής ∝ λιανική×δοσμένα, κόστος ∝ χονδρική×δοσμένα
(ξεχωριστοί επιμερισμοί, ώστε κάθε σκεύασμα να κρατά το δικό του περιθώριο).

**Εναλλακτική που απορρίφθηκε:** ανεξάρτητα ποσά ανά γραμμή «όσο πιο ακριβή γίνεται». Δίνει
καλύτερο νούμερο για *ένα* σκεύασμα, αλλά τα μέρη δεν βγάζουν ποτέ το σύνολο — και ο
φαρμακοποιός που βλέπει δύο κέρδη για τον ίδιο μήνα δεν εμπιστεύεται κανένα.

**«Οφειλόμενα» μόνο με δεδομένα πληρωμής.** Χωρίς καταγεγραμμένη είσπραξη δεν ξέρουμε τι
χρωστιέται — και δεν το ισχυριζόμαστε. Μήνες πριν από την πρώτη καταγραφή = άγνωστοι. Ο
σύμβουλος δεν βγάζει κάρτα «καθυστερημένες απαιτήσεις» όταν δεν υπάρχει καταγραφή.

**Κείμενα στα Rx:** κανένα «διαπραγματεύσου/ανέβασε τιμή» ([[greek-drug-pricing-diatimisi]]).
Μοχλοί: γενόσημα, εκπτώσεις/πιστωτικά φαρμακαποθήκης, απόθεμα. Ο παλιός βοηθός έλεγε ότι το
περιθώριο «προκύπτει από τη διαπραγμάτευση της χονδρικής» — διορθώθηκε.

**Ανοιχτό προς τον ιδιοκτήτη:** το `stats_exclusion.py` λέει ότι η εξαίρεση **ΔΕΝ** αγγίζει την
αποζημίωση («συμφωνούμε με τα δικά τους νούμερα»), αλλά το `reimbursement._period_group_claims`
**φιλτράρει** τις εξαιρεμένες. Ένα από τα δύο είναι λάθος — δεν το άλλαξα, είναι απόφαση
επιχειρησιακή.

## ADR-2026-09-29-a · Κερδοφορία: χάρτης προσοχής (πιέζει / βοηθά / αδιάφορο)

**Πλαίσιο.** Ο ιδιοκτήτης ζήτησε KPIs που δείχνουν ποιες ενότητες πιέζουν, βοηθούν ή είναι
αδιάφορες, ώστε ο φαρμακοποιός να ξέρει πού να κοιτάξει.

**Απόφαση.**
- **Επίδραση (€)** = κέρδος ενότητας − έσοδα × μέσο περιθώριο **της ίδιας διάστασης**. Αθροίζει στο
  μηδέν ανά διάσταση. Στο ταμείο ο μέσος όρος είναι μετά τις περικοπές (αλλιώς όλα «βοηθούν»).
- **Κανόνες:** κάτω από 2% εσόδων ΚΑΙ κέρδους → αδιάφορο (ακόμη και με ζημιά)· ζημιά → πιέζει·
  περιθώριο ≤ 90% του μέσου → πιέζει· ≥ 110% → βοηθά· αλλιώς αδιάφορο. Τα όρια είναι στο
  `repositories/profitability.py` (`MIN_SHARE_PCT`, `BAND`) και εξηγούνται στην οθόνη + εγχειρίδιο.
- **Διαστάσεις:** θεραπευτική κατηγορία, είδος σκευάσματος (ΦΥΚ > νοσοκομειακά > ναρκωτικά > γαληνικά >
  αντιβιοτικά > κοινά, από τον κατάλογο ΗΔΥΚΑ), **κλιμάκιο τιμής**, ταμείο. Μετρημένο: οι θεραπευτικές
  κατηγορίες διαφέρουν μόνο 22–27% (διατίμηση)· οι πραγματικές αποκλίσεις είναι στα ακριβά (100–300€:
  18%, >300€: 10–14%) και στα ΦΥΚ (18,8%). Γι' αυτό η οθόνη ανοίγει στο κλιμάκιο τιμής.
- **ΟΧΙ ιατρός / ICD** στον χάρτη: το «ποιος γιατρός σε βοηθά» μοιάζει με καθοδήγηση συνταγογράφησης.
- **Σύγκριση = ίδια περίοδος πέρσι (364 ημ.)**, όπως οι κάρτες της σελίδας — όχι «προηγούμενο
  τρίμηνο», που θα έβγαζε εποχικές ψεύτικες πτώσεις.
- Καμία συμβουλή «ανέβασε τιμή / διαπραγματεύσου» ([[greek-drug-pricing-diatimisi]]).

## ADR-2026-09-29-b · «Εξοφλήθηκε» χωρίς ποσό ≠ περικοπή 100%

**Πλαίσιο.** Στην κατασκευή του χάρτη βρέθηκαν 45 μήνες-ταμεία (34 Μπίνικος, 11 δοκιμαστικός)
σημειωμένοι «εξοφλημένοι» με **μηδέν** καταγεγραμμένη είσπραξη. Ο κανόνας «μετά την εξόφληση η
διαφορά = περικοπή» τους έκανε περικοπή 100% — π.χ. 84.771€ ΕΟΠΥΥ για τον 03/2026 ενός φαρμακείου,
και έτσι φούσκωνε η κάρτα «Περικοπές ταμείων» και έκανε το καθαρό κέρδος αρνητικό.

**Απόφαση.** `receivables()` (η ΜΙΑ πηγή): εξοφλημένος ΚΑΙ πληρωμές = 0 → `status: settled_unrecorded`,
`cut = 0`, `open = 0` (ποσό άγνωστο). Η οθόνη «Υπόλοιπα» γράφει «χωρίς ποσό» με εξήγηση. Ισχύει
αυτόματα σε κεφαλίδα κερδοφορίας, χάρτη, Σύμβουλο.

## ADR-2026-09-29-c · Μεταφορά εκτέλεσης μεταξύ φαρμακείων: ρωτάμε πρώτα τον κάτοχο

**Πλαίσιο.** ~20.000 μεταφορές «πινγκ-πονγκ» σε 11 ζεύγη φαρμακείων με κοινούς ασθενείς, σε εκρήξεις
(31/08, 22–23/09, 27/09). Ζωντανός έλεγχος: σε κανονική ημέρα τα feeds δύο φαρμακείων δεν έχουν καμία
κοινή εγγραφή· η εγγραφή ΗΔΥΚΑ και το CDA δεν αναφέρουν εκτελούν φαρμακείο. Άρα η ΗΔΥΚΑ, σε μεμονωμένες
ημέρες, αγνοεί το `pharmacyId` — και η παλιά αρχή «ό,τι μας φέρνει το feed είναι δικό μας» μετέφερε
εκτελέσεις από το σωστό φαρμακείο.

**Απόφαση.** `services/ingestion/ownership.py`: πριν από μεταφορά ρωτάμε το feed του ΚΑΤΟΧΟΥ για την
ημέρα της εκτέλεσης. Την έχει → μένει εκεί (`cross_tenant_skip`, alert `foreign_execution_ignored`).
Δεν την έχει ή ο κάτοχος δεν έχει σύνδεση → μεταφορά (πραγματική διαρροή). Δεν μπορούμε να ρωτήσουμε →
μένει εκεί. Ποτέ διαπιστευτήρια φαρμακείου σε `auth_paused`.

## ADR-2026-09-29-d · Προβλέψεις: η επόμενη επανάληψη κλείνει την προηγούμενη

Η πρόβλεψη της θέσης 1/3 έμενε «αναμένεται» για πάντα όταν εκτελούνταν η 2/3 → ο Σύμβουλος έβγαζε
«σταμάτησε να έρχεται» πελάτες που έρχονταν κανονικά (326/379 σε ένα φαρμακείο). Νέα κατάσταση
`fulfilled` (και `source_cancelled` για ακυρωμένη πηγή) — όλοι οι καταναλωτές διαβάζουν μόνο `pending`.
Ο καθημερινός συγχρονισμός δεν ξαναγράφει `status`. Backfill 29/09: 144.824 κλεισμένες (σημαία
`fulfilled_backfill`). Επιπλέον ο Σύμβουλος ελέγχει πραγματική εκτέλεση πριν προτείνει.

## ADR-2026-09-29-e · Συμμόρφωση ανά θέση αλυσίδας · Διατροφή από ενεργή αγωγή + μετρήσεις

- Συμμόρφωση: μονάδα = θέση (1/3, 2/3…) με την πραγματική περίοδο (30/28/60)· `valid_from` = αρχή ΟΛΗΣ
  της αλυσίδας (επαληθευμένο). Φίλτρα `regular_only` (6+ μήνες/έτος) και `lost_days`. Κολέλης «Άριστη»
  49→429, Μπίνικος 51→673. Ίδιος υπολογισμός σε Ανάκληση/ανακτήσιμο/πιστότητα.
- Διατροφή: ενεργή αγωγή = ορισμός του `medication_schedule`· μετρήσεις ≤12 μηνών· ΜΙΑ πρόταση με ρητές
  συγκρούσεις (κάλιο/ΜΕΑ-ARB, βαρφαρίνη/πράσινα). Αίτημα ιδιοκτήτη 29/09.

## ADR-2026-09-30-a · Εισαγωγή επαφών: ΑΜΚΑ πρώτα, όνομα μόνο μοναδικό, ποτέ πάνω σε ανθρώπινη επιβεβαίωση
**Πλαίσιο:** ο φαρμακοποιός έχει τα τηλέφωνα στο εμπορικό του πρόγραμμα· κάθε πρόγραμμα βγάζει άλλη διάταξη.
411 συνωνυμίες σε 8.223 ασθενείς ενός φαρμακείου.
**Απόφαση:** αντιστοίχιση στηλών από τον χρήστη (επικεφαλίδες μόνο ως πρόταση). Ταίριασμα: ΑΜΚΑ· χωρίς ΑΜΚΑ,
ονοματεπώνυμο (ανεξ. σειράς/τόνων) ΜΟΝΟ αν μοναδικό· ΑΜΚΑ που δεν βρέθηκε ΔΕΝ πέφτει σε όνομα. Συγχώνευση: κενό
γεμίζει· διαφορετικό ΠΟΤΕ πάνω σε `contact_verified`/πηγή pharmacist|patient· πάνω σε idyka/pharmacy_system μόνο με
`overwrite`. Νέα πηγή `pharmacy_system` (ανεπιβεβαίωτη). Ποτέ συγκατάθεση, ποτέ verified, ποτέ όνομα, θανόντες εκτός.
Είδος τηλεφώνου από πρόθεμα (69/2), όχι από στήλη. Έλεγχος (dry_run) και εφαρμογή = ίδια συνάρτηση.
**Γιατί:** λάθος τηλέφωνο σε λάθος άνθρωπο (δεδομένα υγείας, SMS) κοστίζει πολύ περισσότερο από μια γραμμή εκτός.

## ADR-2026-10-01-a · Παράθυρα επανάληψης: ένας ορισμός από το «ισχύς ΑΠΟ»
**Πλαίσιο:** αναφορά πελάτη — η επόμενη επανάληψη μετριόταν από την ημ/νία εκτέλεσης· ο Σύμβουλος έλεγε
«λήγει» με το «ΕΩΣ» της θέσης που είχε ήδη εκτελεστεί.
**Απόφαση:** `services/repeat_windows.py` = μόνη πηγή. Θέση k ανοίγει ΑΠΟ+(k−1)×βήμα· εκτελέσιμη από −10·
προειδοποίηση λήξης στο +30 (ποτέ αργά)· χαμένη μόνο μετά το +44 (ποτέ πρόωρα). Όλοι οι καταναλωτές
(ingestion, chain_positions, Σύμβουλος, Εικόνα Πελάτη, Copilot) τη χρησιμοποιούν.
**Γιατί:** μετρημένο σε 113.000 εκτελέσεις· το ακριβές «ΕΩΣ» μιας ανεκτέλεστης θέσης δεν το ξέρουμε, άρα
ασύμμετρη ασφάλεια: προειδοποίηση νωρίς, «χάθηκε» μόνο όταν είναι βέβαιο.

## ADR-2026-10-01-b · Οπτικός έλεγχος δοσολογίας: ένας κανόνας, 1 τεμάχιο = ποτέ
**Πλαίσιο:** έλεγχος πελάτη: κολλύρια/σπρέι με 1 τεμάχιο έπαιρναν ένδειξη· φάση σημαδευόταν για είδος άλλης φάσης·
το μήνυμα δεν έλεγε σκεύασμα. 4 αποκλίνουσες υλοποιήσεις.
**Απόφαση:** `prescription_checks.needs_visual_dose_check(cat, name, qty_αυτής_της_εκτέλεσης)`: ≤1 τεμάχιο → όχι
(για κάθε μορφή — ανατρέπει b049d25/09-07)· αυτόματες μορφές ΗΔΥΚΑ → όχι· αλλιώς ναι, αμπούλες και με «E».
Μηνύματα ονομαστικά ανά σκεύασμα.
**Γιατί:** ρητή οδηγία φαρμακοποιού-πελάτη· το ελάχιστο (1) δεν είναι υπερδοσολογία.

## ADR-2026-10-01-c · Ποσά γραμμής συνταγής = ΗΔΥΚΑ, με γραμμή-γέφυρα
**Απόφαση:** ασθενής γραμμής = συμμετοχή + διαφορά ΗΔΥΚΑ (αναλογικά στα τεμάχια της φάσης σε τμηματική)· ταμείο =
αξία γραμμής − ασθενής· ό,τι περισσεύει έως τα σύνολα της ΗΔΥΚΑ εμφανίζεται ως «1 € ανά συνταγή» ή
«στρογγυλοποίηση ΗΔΥΚΑ». Ποτέ υπολογισμός από ποσοστό καταλόγου όταν υπάρχει τιμή ΗΔΥΚΑ.

## ADR-2026-10-01-d · `qty_here`: τεμάχια της εγγραφής, όχι της συνταγής
**Απόφαση:** κάθε άθροισμα τεμαχίων/αξίας πάνω σε εγγραφές εκτέλεσης χρησιμοποιεί `qty_here`
(`services/dispensed.py`, αποθηκευμένο ανά γραμμή)· ό,τι αφορά ΟΛΗ τη συνταγή (υπόλοιπο, επόμενη επανάληψη,
συνταγογραφημένα) υπολογίζεται ΜΙΑ φορά ανά συνταγή (`one_record_per_rx` / ομαδοποίηση κατά `rx_root`).
**Γιατί:** κάθε `barcode:N` της ΗΔΥΚΑ κουβαλά όλα τα είδη με την τελική κατάσταση· μετρημένο +5,6% φούσκωμα.

## ADR-2026-10-01-e · Νυχτερινός αυτοέλεγχος: ελέγχει, δεν διορθώνει
**Απόφαση:** κάθε βράδυ τρέχουν σχέσεις που ΠΡΕΠΕΙ να ισχύουν (services/integrity_checks.py)· αποτελέσματα στο
`integrity_runs`, email μόνο για νέο εύρημα. ΠΟΤΕ αυτόματη διόρθωση από τον έλεγχο.
**Γιατί:** όλα τα λάθη 28/09–01/10 τα βρήκε πελάτης ή εμείς τυχαία· κάθε ένα θα είχε πιαστεί από μία τέτοια
σχέση. Η διόρθωση δεδομένων είναι απόφαση ανθρώπου. Κάθε νέα «ένας ορισμός» διόρθωση → πρόσθεσε και τον
αντίστοιχο έλεγχο εδώ.

## ADR-2026-11-17 · Κύπρος: ίδια πλατφόρμα/υποδομή, νέο domain συνταγών πάνω στο XML ΓεΣΥ
**Πλαίσιο:** το πραγματικό XML εκτέλεσης ΓεΣΥ (`<Dispensing>`, Type 01 φάρμακα / 02 αναλώσιμα) ΔΕΝ έχει ICD-10,
δραστική/ATC, χονδρική, ειδικότητα γιατρού, περιοχή ασθενή· το κλείσιμο είναι ανά ΓΡΑΜΜΗ (instance k/n). Η παλιά
μέτρηση «36/43 repositories ακέραια» είχε γίνει πάνω σε μαντεμένο σχήμα και είναι άκυρη (33/45 αγγίζουν πεδία που
λείπουν). Η απόφαση της 24/09 για «χωριστή στοίβα» αντικαθίσταται με απόφαση του ιδιοκτήτη.
**Απόφαση:** ΙΔΙΟΙ servers, ΙΔΙΟ domain, ΟΛΗ η υποδομή (deploy, autoscale, backups, έλεγχοι, Vault, Cloudflare).
Η χώρα του φαρμακείου (`tenants.country`, προεπιλογή "GR") διαλέγει μενού και οθόνες. Το κυπριακό domain
συνταγών γράφεται από την αρχή: `services/cy/*`, `repositories/cy.py` (συλλογές `cy_*`), `routers/cy.py`.
Κοινά κυκλώματα της πλατφόρμας μπαίνουν στο κυπριακό μενού ένα-ένα, όταν επιβεβαιωθεί ότι δουλεύουν.
**Φραγμοί για την Ελλάδα:** κάθε κυπριακό endpoint περνά από `require_cy` (χώρα CY ΚΑΙ διακόπτης
`platform_settings/cy`) → αλλιώς 404· ο κυπριακός κώδικας δεν αναφέρει ελληνικές συλλογές (τεστ)· η ταυτότητα
δικαιούχου ΔΕΝ αποθηκεύεται (μόνο HMAC με pepper φαρμακείου)· σειριακά EMVS δεν κρατιούνται (μόνο λήξη/παρτίδα)·
αρχείο άλλου παρόχου ΓεΣΥ απορρίπτεται. Πραγματικά XML δεν μπαίνουν ποτέ στον κώδικα — μόνο συνθετικά.
**Γιατί:** η καρδιά (μοντέλο συνταγής, κλείσιμο, ολοκλήρωση, αποζημίωση) διαφέρει ριζικά· η πλατφόρμα όχι.
Δύο κώδικες = κάθε διόρθωση ασφαλείας/πληρωμών δύο φορές.

## ADR-2026-11-18-a · Κύπρος: κοινά κυκλώματα με κυπριακή ΠΗΓΗ, όχι αντίγραφα
**Απόφαση:** καμπάνιες, προτιμήσεις ειδοποιήσεων, διαγραφή από μηνύματα και πιστότητα μένουν ΕΝΑΣ κώδικας.
Η Κύπρος δίνει μόνο την πηγή: κοινό από `services/cy/contacts` με `patient_ref = "cy:<pseudo>"` (το αναγνωρίζουν
`notify_prefs`, `unsubscribe`, `campaign_engine`), πόντοι πιστότητας από `cy_dispensings` και συνέπεια από
`chains.adherence`. Στοιχεία επικοινωνίας στο `cy_patients.contact`, ποτέ στα ελληνικά `patient_contacts`.
Ο σύνδεσμος λογαριασμού πύλης ↔ πελάτη γίνεται μέσω της «καρτέλας πύλης» (`cy_shell`), όχι ΑΜΚΑ.
**Γιατί:** χρέωση πορτοφολιού, ιδιοπάθεια αποστολής, συγκατάθεση και όριο μηνυμάτων είναι κανόνες που
δεν πρέπει να υπάρχουν δύο φορές. Οι Προχορηγήσεις αντίθετα γράφτηκαν ξεχωριστά (`cy_loans`): η ελληνική
εκδοχή στηρίζεται σε κουπόνια ΕΟΦ και κατάλογο ΗΔΥΚΑ· κρατήθηκαν οι κανόνες (πελάτης από λίστα, ΠΟΤΕ
αυτόματη ξεχρέωση).

## ADR-2026-11-18-b · Κανόνες αλυσίδων ΓεΣΥ ρυθμίζονται, δεν είναι σταθερές
**Απόφαση:** 28/30/14/7 ημέρες ζουν στο `platform_settings/cy.rules` (adminpanel, με όρια) και διαβάζονται
σε κάθε υπολογισμό· οι σταθερές του `chains.py` είναι μόνο προεπιλογές.
**Γιατί:** είναι υποθέσεις μέχρι τον πιλότο· η διόρθωσή τους δεν πρέπει να περιμένει έκδοση.

## ADR-2026-11-18-c · Σημειώσεις έκδοσης ανά χώρα
**Απόφαση:** κάθε σημείωση έχει `country` (GR | CY | ALL)· χωρίς πεδίο = ελληνική (όλες οι παλιές).
**Γιατί:** ο Κύπριος φαρμακοποιός έβλεπε ελληνικές σημειώσεις με ΗΔΥΚΑ, και το αντίστροφο θα συνέβαινε.


## ADR-2026-11-25-a · Ο αποκλεισμός AI browsers γίνεται στην εφαρμογή, όχι μόνο στον Caddy
**Απόφαση:** ο κανόνας user agent εφαρμόζεται (α) στον middleware του Next για κάθε σελίδα και (β) στον εξωτερικό
ASGI middleware του API, ΠΡΙΝ από τον έλεγχο token, fail closed. Τα εργαλεία script (`curl/`, `python-requests`)
μπλοκάρονται μόνο όταν κουβαλούν token χρήστη.
**Γιατί:** κανόνας ιδιοκτήτη «το Claude Desktop δεν παίρνει ούτε ένα δεδομένο». Ένα γενικό μπλοκ `curl/` στον proxy θα
έκοβε webhooks (Viva/Revolut/Apifon), SoftOne, ICS και τον έλεγχο υγείας του load balancer (`/healthz` με curl).

## ADR-2026-11-25-b · Όρια ρυθμού ξεκινούν σε «μέτρηση»
**Απόφαση:** τα όρια της οδηγίας (25/λεπτό, 300/ώρα, 4 λίστες, 15 λεπτομέρειες, 3 εξαγωγές/ημέρα) ζουν στο
`platform_settings/access_policy` με διακόπτη observe/enforce· προεπιλογή observe.
**Γιατί:** κριτήριο 6 της οδηγίας (κανονικός χρήστης δεν βλέπει ποτέ 429) — μία φόρτωση Dashboard κάνει πολλά
αιτήματα μαζί· τα όρια επιβάλλονται μόνο όταν η μέτρηση δείξει ότι κανένας κανονικός χρήστης δεν επηρεάζεται.
Το clamp `limit` 50 αναβλήθηκε: 7+ οθόνες ζητούν 150–5.000 και θα έδειχναν σιωπηλά μισά δεδομένα.

## ADR-2026-11-25-c · ΗΔΥΚΑ: μία αναζήτηση ανά μήνα
**Απόφαση:** το `iter_executions` παραλείπει ημέρες που κάλυψε ήδη πλήρης πολυήμερη απάντηση (όλος ο μήνας).
**Γιατί:** μετρημένο — `executionDate=Χ` επιστρέφει όλο τον μήνα· το βήμα-ανά-ημέρα έκανε ~30 ίδια αιτήματα
χωρίς heartbeat → ο watchdog σκότωνε τα backfills. Με σημασιολογία «μίας ημέρας» η συμπεριφορά μένει ίδια.

## ADR-2026-12-10-a · SoftOne ERP φαρμακείου = κύρια πηγή ειδών/τιμών/αποθέματος
**Απόφαση (ιδιοκτήτης):** για όσα είδη έρχονται από το SoftOne ERP ενός ελληνικού φαρμακείου (`erp_mtrl`), όνομα,
λιανική, χονδρική, ΦΠΑ, απόθεμα (= διαθέσιμο), ενεργό και barcodes τα ορίζει ΜΟΝΟ το ERP (`softone_erp.ERP_OWNED`).
Το κλείδωμα ζει σε ΕΝΑ σημείο: `PharmacyCatalogRepository` (upsert/apply_stock/set_flags/delete) + `catalog_sync`.
Δωρεάν, την ενεργοποιεί ο admin· όλη η ρύθμιση (σύνδεση ERP, εταιρεία/υποκατάστημα/αποθήκη) στο adminpanel.
**Γιατί:** δύο πηγές για την ίδια τιμή/απόθεμα = δύο αλήθειες· το ERP είναι το εμπορικό σύστημα του φαρμακείου.
Φωτογραφίες/περιγραφές/e-shop/εκπτώσεις δεν υπάρχουν στο ERP → μένουν του φαρμακοποιού.

## ADR-2026-12-10-b · Εμπορικό πρόγραμμα ανά φαρμακείο — ΟΛΑ μέσω Partner API
**Απόφαση (ιδιοκτήτης):** κάθε ελληνικό φαρμακείο έχει ΕΝΑ εμπορικό πρόγραμμα (SoftOne/PharmacyOne, Ιλύδα, CSA, …),
που το ορίζει ο admin. **Όλα συνδέονται μέσω του Partner API**· το SoftOne έχει επιπλέον την άμεση γέφυρα
(ADR-2026-12-10-a). Ό,τι προστίθεται στη γέφυρα SoftOne παίρνει την ίδια δυνατότητα στο API.
- Κατάλογος στη βάση (`commercial_systems`): νέο πρόγραμμα = εγγραφή, όχι κώδικας. Η γέφυρα επιτρέπεται ΜΟΝΟ στο `softone`.
- Ο φαρμακοποιός εκδίδει από τις Ρυθμίσεις κλειδί με τα δικαιώματα του προγράμματος (ποτέ `patients:read`).
- Ιδιοκτησία είδους: `erp_mtrl` (γέφυρα) ή `erp_source` (πρόγραμμα API) → ΙΔΙΟ κλείδωμα `ERP_OWNED`
  (`pharmacy_catalog.is_erp`). Το `/v1/stock/movements` απορρίπτει `erp_managed` σε είδη άλλου ιδιοκτήτη.
- Πωλήσεις: ΕΝΑ σημείο εγγραφής (`services/pos_sales.upsert`) για API και `get_sales`· διόρθωση = αντικατάσταση,
  ακύρωση = `cancelled`. Partner API 1.3.0 (`POST /v1/items`, αλλαγές `sales`/`stock/movements`).
- «Ελεύθερες πωλήσεις»: ορατές σε όποιον έχει πρόγραμμα· δωρεάν όπου `free_sales="free"` (SoftOne/PharmacyOne),
  οι άλλοι «charged» — η χρέωση ενεργοποιείται όταν υπάρξει ο μηχανισμός (σήμερα μόνο σημαία).
**Γιατί:** ένα σημείο ένταξης για κάθε εταιρεία λογισμικού· όχι ειδικός κώδικας ανά πρόγραμμα· ένας κανόνας
κυριότητας ώστε δύο πηγές να μη «παλεύουν» για την ίδια τιμή/απόθεμα.
**Ιστορικό SoftOne πωλήσεων:** ανά μήνα με πρόοδο (`sales_backfill_next`), 3 μήνες/κύκλο, από 1/1 του
προηγούμενου έτους· νυχτερινός έλεγχος 7 ημερών για φυσικές διαγραφές.

## ADR-2026-12-10-c · Γέφυρα SoftOne: ο admin αναθέτει, ο φαρμακοποιός ρυθμίζει
**Απόφαση (ιδιοκτήτης):** στο adminpanel καταχωρούνται ΜΟΝΟ τα στοιχεία της εγκατάστασης (όνομα, domain, χρήστης,
κωδικός, appId, REFID) και η ανάθεση στο φαρμακείο. Εταιρεία/υποκατάστημα, **αποθήκες (πολλές)**, τι συγχρονίζεται
(είδη/απόθεμα/πωλήσεις) και τρόπος αποθέματος (διαθέσιμο/φυσικό) τα επιλέγει ο φαρμακοποιός από τις Ρυθμίσεις.
**Γιατί:** ένα φαρμακείο μπορεί να έχει πολλούς αποθηκευτικούς χώρους· μόνο εκείνο ξέρει τι θέλει να βλέπει.
**Πώς:** απόθεμα = άθροισμα αποθηκών (`erp_wh`)· κλειστό απόθεμα ⇒ `erp_stock_free` (κλείδωμα ανά πεδίο —
`pharmacy_catalog.stock_owned/erp_owned_fields`)· είσοδος χωρίς εταιρεία = `login`→`authenticate`.



## ADR-2026-12-10-d — Ελεύθερες πωλήσεις: ίδιο παράθυρο με τις συνταγές ΗΔΥΚΑ
**Απόφαση (ιδιοκτήτης, 10/12/2026):** οι πωλήσεις από εμπορικό πρόγραμμα (γέφυρα SoftOne ή Partner API)
καλύπτουν την ίδια περίοδο με τα δεδομένα ΗΔΥΚΑ του φαρμακείου. Μία πηγή: `data_retention.tenant_cutoff`
(μέσω `pos_sales.window_start`). Το ιστορικό SoftOne ξεκινά από εκεί (όχι πια 1/1 του προηγούμενου έτους)·
πώληση πριν από αυτό δεν αποθηκεύεται (`out_of_window` / API 1.3.1 `before_data_window`)· το `purge_old`
σβήνει μαζί με τις συνταγές και τις πωλήσεις που βγήκαν από το παράθυρο (με τον ίδιο φύλακα ασφαλείας).
**Γιατί:** αλλιώς το 2024 είχε συνταγές χωρίς πωλήσεις και με τα χρόνια οι πωλήσεις θα μάκραιναν πέρα από
τις συνταγές — κάθε σύγκριση συνταγών/πάγκου θα ήταν ασύμμετρη.


## ADR-2026-12-10-e — Μία πηγή αλήθειας για τον κατάλογο φαρμακείου με εμπορικό πρόγραμμα
**Απόφαση (ιδιοκτήτης, 10/12/2026):** όταν ενεργοποιείται η διασύνδεση με εμπορικό πρόγραμμα, τιμές και
αποθέματα έρχονται ΜΟΝΟ από αυτό — «να μην παίρνουμε από το ένα και έρχεται το άλλο και τα διορθώνει».
Profarm, νυχτερινός κατάλογος και τιμές ΗΔΥΚΑ μένουν μόνο για φωτογραφίες/περιγραφές/κατηγορίες· νέα
είδη μόνο από το πρόγραμμα· είδη που δεν υπάρχουν στο ERP απενεργοποιούνται αναστρέψιμα (`erp_retired`,
επιλογή «α» του ιδιοκτήτη αντί για διαγραφή). Διαφορά τιμής ERP↔ΗΔΥΚΑ = ένδειξη, όχι διόρθωση.
**Γιατί:** πριν, η Profarm έγραφε λιανική/χονδρική/ΦΠΑ/τύπο/barcodes και η ΗΔΥΚΑ τιμές συνταγογραφούμενων
χωρίς έλεγχο κυριότητας — οι τιμές θα «πηγαινοέρχονταν» ανάμεσα στις πηγές. Ένας έλεγχος
(`commercial_systems.owns_catalog` + `pharmacy_catalog.is_erp`), εφαρμοσμένος σε κάθε σημείο εγγραφής.


## ADR-2026-12-10-f — «Χαμηλό απόθεμα» = μόνο με σημείο αναπαραγγελίας · «Λήγοντα» = μόνο με ημερομηνία
**Απόφαση (ιδιοκτήτης, 10/12/2026):** χαμηλό απόθεμα σημαίνει απόθεμα ≤ `min_stock`, και μόνο όταν `min_stock > 0`.
Ο ίδιος κανόνας ισχύει σε κουτί, φίλτρο λίστας, σήμανση γραμμής και focus «reorder» του Συμβούλου. Τα λήγοντα
μετρούν μόνο είδη με πραγματική ημερομηνία λήξης.
**Γιατί:** με κατάλογο ERP 44.807 ειδών χωρίς min/λήξεις, τα κουτιά έδειχναν 55.217 «χαμηλά» (=εξαντλημένα) και
58.347 «λήγοντα» (στο aggregation το απόν πεδίο ταξινομείται κάτω από κάθε ημερομηνία) — παραπλανητικά.
**Ανοιχτό:** το SoftOne δεν στέλνει min/max → πρόταση για αυτόματο σημείο αναπαραγγελίας από την ταχύτητα
πωλήσεων (ΗΔΥΚΑ + ελεύθερες πωλήσεις), σε αναμονή απόφασης.
