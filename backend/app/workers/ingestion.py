"""Ingestion tasks — automated ΗΔΥΚΑ sync (GR), wired to the shared engine.

Celery runs sync code, while the engine is async (Motor). Each task spins a fresh
event loop + Motor client (clients are loop-bound) and runs the engine on it.

Beat fans `dispatch_incremental_sync` out to every GR tenant with ΗΔΥΚΑ credentials
configured; each runs an incremental sync. Idempotent via natural key + content hash.
"""

from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, timedelta, timezone

import redis as _redis
from motor.motor_asyncio import AsyncIOMotorClient

from app.core.config import settings
from app.services.ingestion.engine import IngestionEngine
from app.services.ingestion.hdika import HdikaAdapter
from app.services.ingestion.hdika_client import HdikaAuthError
from app.services.vault_service import vault
from app.workers.celery_app import celery_app


async def _hdika_auth_paused(db, tenant_id: str) -> bool:
    """Re-check την παύση ΤΗ ΣΤΙΓΜΗ ΕΚΤΕΛΕΣΗΣ (όχι μόνο στο dispatch): αν ένα άλλο task μόλις μπήκε
    σε παύση λόγω λάθους κωδικού, τα υπόλοιπα δεν κάνουν ΚΑΜΙΑ κλήση στην ΗΔΥΚΑ → το πολύ ΜΙΑ
    αποτυχημένη σύνδεση συνολικά, ώστε να μη κλειδώσει ο λογαριασμός."""
    t = await db["tenants"].find_one({"_id": tenant_id}, {"ingestion_config.hdika.auth_paused": 1})
    return bool(((t or {}).get("ingestion_config", {}).get("hdika", {}) or {}).get("auth_paused"))


async def _pause_hdika_auth(db, tenant_id: str, message: str) -> dict:
    """ΗΔΥΚΑ credentials απορρίφθηκαν (λάθος/ληγμένος μηνιαίος κωδικός) ή lockout → ΠΑΥΣΗ αυτού του
    tenant: ο dispatcher τον εξαιρεί από ΚΑΘΕ επικοινωνία με την ΗΔΥΚΑ μέχρι να καταχωρηθεί νέος
    κωδικός (ώστε να μη κλειδωθεί ο λογαριασμός από επαναλαμβανόμενες αποτυχίες). Ειδοποιεί τον
    φαρμακοποιό μέσω του status στη σελίδα «Διασύνδεση ΗΔΥΚΑ»."""
    now = datetime.now(tz=timezone.utc)
    await db["tenants"].update_one({"_id": tenant_id}, {"$set": {
        "ingestion_config.hdika.auth_paused": True,
        "ingestion_config.hdika.auth_error_at": now,
        "ingestion_config.hdika.auth_error_msg": str(message)[:300]}})
    try:   # ίχνος στο sync-health (ΟΧΙ σαν επιτυχία) — ορατό και στο adminpanel
        await db["sync_jobs"].insert_one({
            "tenant_id": tenant_id, "source": "HDIKA", "type": "incremental",
            "status": "auth_error", "error": str(message)[:300],
            "stats": {"fetched": 0}, "started_at": now, "updated_at": now})
    except Exception:  # noqa: BLE001
        pass
    # ΟΧΙ SMS ανά φαρμακείο εδώ (θα ήταν spam σε κάθε λήξη μηνιαίου κωδικού). Ο owner ειδοποιείται
    # ΜΟΝΟ για ΣΥΣΤΗΜΙΚΟ πρόβλημα (κανένας sync >1ώρα) μέσω ops_health — δες [[infra-health-sms-alerts]].
    return {"tenant_id": tenant_id, "status": "auth_paused", "error": str(message)[:200]}


async def _admin_hdika_alert(db, tenant_id: str, headline: str) -> None:
    """Ειδοποίηση ιδιοκτήτη (SMS) για γεγονός ΗΔΥΚΑ ενός φαρμακείου. Best-effort."""
    try:
        t = await db["tenants"].find_one({"_id": tenant_id}, {"name": 1})
        from app.services.comms import admin_alert
        await admin_alert(f"{headline}\nΦαρμακείο: {(t or {}).get('name') or tenant_id}")
    except Exception:  # noqa: BLE001
        pass


# Μόνο φαρμακεία που γράφτηκαν μέσα σε αυτό το παράθυρο θεωρούνται «νέα» για την ειδοποίηση
# πρώτου συγχρονισμού. ΓΙΑΤΙ: το flag `first_sync_alerted` προστέθηκε αργότερα από τους πρώτους
# πελάτες, οπότε ΚΑΘΕ παλιό φαρμακείο έστελνε αναδρομικά ένα «ξεκίνησε ο συγχρονισμός» — ο
# ιδιοκτήτης έπαιρνε SMS για υπαρκτούς πελάτες. Με τον έλεγχο ηλικίας αυτό δεν μπορεί να επαναληφθεί
# ούτε αν χαθεί/μηδενιστεί ποτέ το flag.
_FIRST_SYNC_ALERT_MAX_AGE_DAYS = 30


async def _maybe_first_sync_alert(db, tenant_id: str, inserted: int) -> None:
    """Πρώτος επιτυχημένος συγχρονισμός ΗΔΥΚΑ ΝΕΟΥ φαρμακείου → ΜΙΑ ειδοποίηση. Idempotent (flag).

    Για παλιά φαρμακεία το flag μπαίνει ΣΙΩΠΗΛΑ (χωρίς SMS): ο ιδιοκτήτης θέλει ενημέρωση μόνο για
    νέα εγγραφή και για το αν ο ΠΡΩΤΟΣ της συγχρονισμός δούλεψε — όχι για συγχρονισμούς υπαρχόντων.
    """
    if not inserted:
        return
    try:
        r = await db["tenants"].update_one(
            {"_id": tenant_id, "ingestion_config.hdika.first_sync_alerted": {"$ne": True}},
            {"$set": {"ingestion_config.hdika.first_sync_alerted": True}})
        if r.modified_count:
            t = await db["tenants"].find_one({"_id": tenant_id}, {"created_at": 1})
            created = (t or {}).get("created_at")
            age_days = ((datetime.now(tz=timezone.utc) - created).days
                        if isinstance(created, datetime) else 10_000)
            if age_days > _FIRST_SYNC_ALERT_MAX_AGE_DAYS:
                return          # παλιό φαρμακείο → μόνο σφράγισμα του flag, ΚΑΝΕΝΑ SMS
            await _admin_hdika_alert(
                db, tenant_id,
                f"✅ ΝΕΟ ΦΑΡΜΑΚΕΙΟ — ο πρώτος συγχρονισμός ΗΔΥΚΑ πέτυχε ({inserted} εγγραφές)")
            # Νέος πελάτης: κανονικοποίησε ΤΩΡΑ τις περιοχές του (αλλιώς θα έβλεπε την ίδια περιοχή
            # σε δεκάδες παραλλαγές μέχρι τον εβδομαδιαίο βρόχο της Κυριακής).
            try:
                from app.workers.area_canonical import canonicalize_tenant_areas
                canonicalize_tenant_areas.delay(tenant_id)
            except Exception:  # noqa: BLE001 — ποτέ να μη ρίξει τον συγχρονισμό
                pass
    except Exception:  # noqa: BLE001
        pass


async def _record_hdika_config_error(db, tenant_id: str, message: str) -> dict:
    """Σφάλμα ρύθμισης ΗΔΥΚΑ που ΔΕΝ είναι λάθος κωδικός (π.χ. δεν βρέθηκε pharmacy_id λόγω GDPR guard).
    Καταγράφεται ΩΣ ΜΗΝΥΜΑ (ορατό στη «Διασύνδεση ΗΔΥΚΑ») ΧΩΡΙΣ πλήρη παύση — ώστε ο φαρμακοποιός να
    δει τι φταίει αντί να «κολλάει» σιωπηλά ο συγχρονισμός."""
    now = datetime.now(tz=timezone.utc)
    await db["tenants"].update_one({"_id": tenant_id}, {"$set": {
        "ingestion_config.hdika.config_error_at": now,
        "ingestion_config.hdika.config_error_msg": str(message)[:300]}})
    # ΟΧΙ SMS ανά φαρμακείο (anti-spam)· ο owner ειδοποιείται μόνο για ΣΥΣΤΗΜΙΚΟ πρόβλημα (ops_health).
    return {"tenant_id": tenant_id, "status": "config_error", "error": str(message)[:200]}


# ── Pool reuse: ΕΝΑ persistent event loop + ΕΝΑΣ Motor client ΑΝΑ worker process ──────────────
# Πριν: κάθε task έφτιαχνε νέο loop (asyncio.run) + νέο Motor pool → connection churn με πολλούς
# tenants. Τώρα: persistent loop ανά process· ο Motor client δένεται σε αυτό & επαναχρησιμοποιείται.
_LOOP = None
_MOTOR = None


def _run_async(coro):
    """Τρέξε coroutine σε persistent per-process loop (αντί asyncio.run που φτιάχνει/κλείνει loop)."""
    global _LOOP, _MOTOR
    if _LOOP is None or _LOOP.is_closed():
        _LOOP = asyncio.new_event_loop()
        asyncio.set_event_loop(_LOOP)
        _MOTOR = None        # ο Motor client δένεται στο loop — νέο loop ⇒ νέος client
    return _LOOP.run_until_complete(coro)


class _NoClose:
    """Proxy ώστε τα υπάρχοντα `client.close()` στα tasks να μη κλείνουν τον ΚΟΙΝΟ client."""
    def close(self):
        pass


def _fresh_db():
    """Επιστρέφει τον ΚΟΙΝΟ (persistent) Motor client + db. Ο client δένεται στο persistent loop
    την πρώτη φορά και επαναχρησιμοποιείται — όχι νέο pool ανά task."""
    global _MOTOR
    if _MOTOR is None:
        _MOTOR = AsyncIOMotorClient(settings.MONGODB_URI, tz_aware=True)
    return _NoClose(), _MOTOR[settings.MONGODB_DB]


def _sync_lock(key: str, ttl: int):
    """Best-effort per-tenant lock (Redis SET NX EX) so the 5-min beat never stacks two
    concurrent syncs for the SAME tenant. Returns (acquired: bool, release: callable). If Redis
    is unreachable we fail OPEN (allow the sync) — availability over the optimisation."""
    try:
        r = _redis.from_url(settings.REDIS_URL)
        got = bool(r.set(key, "1", nx=True, ex=ttl))
    except Exception:  # noqa: BLE001
        return True, (lambda: None)

    def _release():
        try:
            r.delete(key)
            r.close()
        except Exception:  # noqa: BLE001
            pass

    if not got:
        try:
            r.close()
        except Exception:  # noqa: BLE001
            pass
    return got, _release


# ΕΝΑΣ συγχρονισμός ανά φαρμακείο στην ουρά (02/11/2026). Πριν, το beat των 5′ έβαζε νέο ακόμη κι αν ο
# προηγούμενος περίμενε ακόμη → ~710 συγχρονισμοί/φαρμακείο/ημέρα αντί για 288, ουρά «sync» ως 3.300,
# και ο φύλακας των workers τη νόμιζε κολλημένη (ψεύτικα SMS «κόλλησε / επανήλθε»).
# Η σημαία ζει από τη στιγμή που μπαίνει στην ουρά ΜΕΧΡΙ να τελειώσει η εκτέλεση· TTL > time_limit
# ώστε ένας SIGKILL να μην κλειδώσει ποτέ το φαρμακείο για πάντα.
_QUEUED_KEY = "hdika:sync:queued:{}"
_QUEUED_TTL = 2400


def enqueue_incremental_sync(tenant_id: str) -> bool:
    """ΜΟΝΗ είσοδος για νέο incremental συγχρονισμό (beat, κουμπί, Copilot). False = υπάρχει ήδη
    ένας στην ουρά ή σε εξέλιξη → δεν μπαίνει δεύτερος. Χωρίς Redis → fail-open (όπως το lock)."""
    import uuid
    token = uuid.uuid4().hex
    try:
        r = _redis.from_url(settings.REDIS_URL)
        try:
            if r.exists(f"hdika:sync:lock:{tenant_id}"):
                return False                                     # τρέχει ήδη
            if not r.set(_QUEUED_KEY.format(tenant_id), token, nx=True, ex=_QUEUED_TTL):
                return False                                     # περιμένει ήδη στην ουρά
        finally:
            r.close()
    except Exception:  # noqa: BLE001
        token = None
    try:
        hdika_incremental_sync.apply_async((tenant_id,), kwargs={"queued_token": token})
    except Exception:
        _clear_queued(tenant_id, token)   # δεν μπήκε στην ουρά → η σημαία δεν κρατά το φαρμακείο 40′
        raise
    return True


def _clear_queued(tenant_id: str, token: str | None) -> None:
    """Σβήνει τη σημαία ΜΟΝΟ αν είναι η δική μας (παλιά εργασία χωρίς token δεν αγγίζει τη νέα)."""
    if not token:
        return
    try:
        r = _redis.from_url(settings.REDIS_URL)
        try:
            cur = r.get(_QUEUED_KEY.format(tenant_id))
            if cur is not None and (cur.decode() if isinstance(cur, bytes) else cur) == token:
                r.delete(_QUEUED_KEY.format(tenant_id))
        finally:
            r.close()
    except Exception:  # noqa: BLE001
        pass


def _history_floor(creds: dict):
    """«Άντληση ιστορικού από» (per-tenant ρύθμιση) — parsed ή None."""
    s = (creds or {}).get("history_from")
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


async def _watermark(db, tenant_id: str) -> datetime:
    from app.services.data_retention import tenant_cutoff
    last = await db["prescription_executions"].find_one(
        {"tenant_id": tenant_id, "source": "HDIKA"}, sort=[("executed_at", -1)])
    creds_floor = _history_floor(vault.get_secret(f"tenants/{tenant_id}/hdika") or {})
    # ΠΟΤΕ πιο πίσω από το retention cutoff του ΦΑΡΜΑΚΕΙΟΥ — αλλιώς η ΗΔΥΚΑ ξανακατεβάζει ό,τι καθαρίσαμε.
    rc = await tenant_cutoff(db, tenant_id)
    floor = max(creds_floor, rc) if creds_floor else rc
    if last and last.get("executed_at"):
        wm = last["executed_at"] - timedelta(days=1)
        return max(wm, floor)
    return floor                        # νέος tenant → ξεκινά από το retention cutoff


@celery_app.task(name="app.workers.ingestion.dispatch_incremental_sync")
def dispatch_incremental_sync() -> int:
    """Beat-scheduled. Enqueue an incremental sync per GR tenant with ΗΔΥΚΑ creds."""
    async def _run() -> list[str]:
        client, db = _fresh_db()
        try:
            from app.services.ingestion_gate import eligible_tenant_ids
            return await eligible_tenant_ids(db)
        finally:
            client.close()

    tenant_ids = _run_async(_run())
    return sum(1 for tid in tenant_ids if enqueue_incremental_sync(tid))


@celery_app.task(name="app.workers.ingestion.dispatch_cancellation_reconcile")
def dispatch_cancellation_reconcile() -> int:
    """Beat-scheduled (daily). Enqueue a cancelled-prescriptions reconciliation per GR tenant."""
    async def _run() -> list[str]:
        client, db = _fresh_db()
        try:
            from app.services.ingestion_gate import eligible_tenant_ids
            return await eligible_tenant_ids(db)
        finally:
            client.close()

    tenant_ids = _run_async(_run())
    for tid in tenant_ids:
        reconcile_cancellations_task.delay(tid)
    return len(tenant_ids)


@celery_app.task(name="app.workers.ingestion.reconcile_cancellations",
                 bind=True, max_retries=3, autoretry_for=(ConnectionError, TimeoutError),
                 retry_backoff=True, retry_backoff_max=1800, retry_jitter=True)
def reconcile_cancellations_task(self, tenant_id: str) -> dict:
    """Reconcile one tenant's cancelled prescriptions vs ΗΔΥΚΑ (real run, guarded)."""
    async def _run() -> dict:
        client, db = _fresh_db()
        try:
            if await _hdika_auth_paused(db, tenant_id):   # παύση λόγω λάθους κωδικού → skip
                return {"tenant_id": tenant_id, "status": "skipped", "note": "auth_paused"}
            from app.services.ingestion.cancellations import reconcile_tenant
            res = await reconcile_tenant(tenant_id, db=db, dry_run=False)
            # ΚΑΤΑΓΡΑΦΗ κάθε εκτέλεσης (02/11/2026): ως τότε δεν ήξερε κανείς αν/πότε έτρεξε — 28/10→02/11
            # έτρεχε έως 19 ώρες αργά πίσω από φουσκωμένη ουρά. Ο νυχτερινός αυτοέλεγχος το ελέγχει.
            await db["cancellation_runs"].insert_one({  # tenant-ok: εγγραφή με tenant_id
                "tenant_id": tenant_id, "at": datetime.now(tz=timezone.utc), "ok": bool(res.get("ok", True)),
                "reason": res.get("reason"), "days_ok": res.get("days_ok"),
                "cancelled": res.get("cancel"), "restored": res.get("restore")})
            return res
        except HdikaAuthError as e:   # λάθος/ληγμένος κωδικός → ΠΑΥΣΗ tenant (μη retry)
            return await _pause_hdika_auth(db, tenant_id, str(e))
        finally:
            client.close()
    return _run_async(_run())


async def _gr_hdika_tenant_ids(db) -> list[str]:
    """Τα φαρμακεία που δικαιούνται συγχρονισμό — ΕΝΑ σημείο απόφασης (ingestion_gate)."""
    from app.services.ingestion_gate import eligible_tenant_ids
    return await eligible_tenant_ids(db)


def _dispatch_deep(days: int) -> int:
    async def _run() -> list[str]:
        client, db = _fresh_db()
        try:
            return await _gr_hdika_tenant_ids(db)
        finally:
            client.close()
    ids = _run_async(_run())
    for tid in ids:
        deep_reconcile_task.delay(tid, days)
    return len(ids)


@celery_app.task(name="app.workers.ingestion.dispatch_deep_reconcile_daily")
def dispatch_deep_reconcile_daily() -> int:
    """Beat (daily): deep-reconcile a short window — re-download today's executions + cancel gone ones."""
    return _dispatch_deep(2)


@celery_app.task(name="app.workers.ingestion.dispatch_deep_reconcile_weekly")
def dispatch_deep_reconcile_weekly() -> int:
    """Beat (weekly): deep-reconcile 35 days back — catches late cancellations/re-executions."""
    return _dispatch_deep(35)


@celery_app.task(name="app.workers.ingestion.deep_reconcile",
                 bind=True, max_retries=2, autoretry_for=(ConnectionError, TimeoutError),
                 retry_backoff=True, retry_backoff_max=1800, retry_jitter=True)
def deep_reconcile_task(self, tenant_id: str, days: int) -> dict:
    """Re-download the window (correct changed lines/amounts) + cancel ones ΗΔΥΚΑ no longer returns."""
    async def _run() -> dict:
        client, db = _fresh_db()
        try:
            from app.services.ingestion.cancellations import deep_reconcile_tenant
            return await deep_reconcile_tenant(tenant_id, db=db, days=days, dry_run=False)
        finally:
            client.close()
    return _run_async(_run())


@celery_app.task(name="app.workers.ingestion.reconcile_gaps",
                 bind=True, max_retries=2, autoretry_for=(ConnectionError, TimeoutError),
                 retry_backoff=True, retry_backoff_max=1800, retry_jitter=True)
def reconcile_gaps_task(self, tenant_id: str, days: int = 40) -> dict:
    """Εντοπίζει εκτελέσεις που ΥΠΑΡΧΟΥΝ στην ΗΔΥΚΑ αλλά ΛΕΙΠΟΥΝ τοπικά (late registrations ή
    στιγμιαίες αποτυχίες fetch — το forward-only sync δεν ξαναγυρίζει πίσω) και πυροδοτεί στοχευμένο
    backfill για να τις ανακτήσει. Φθηνό detection (μόνο search, ΧΩΡΙΣ CDA) με multi-pass για την
    ασταθή pagination. Κρατά `attempted` ανά external_id → ΤΟ ΠΟΛΥ ένα backfill ανά λείπον (χωρίς
    ατέρμονα retries για μη-ανακτήσιμα, π.χ. εκτελέσεις που κόβονται στο validation)."""
    async def _run() -> dict:
        _, db = _fresh_db()
        if await _hdika_auth_paused(db, tenant_id):
            return {"tenant_id": tenant_id, "status": "skipped", "note": "auth_paused"}
        from app.api.v1.routers.ingestion import _effective_hdika_creds
        from app.services.ingestion.hdika_client import HdikaClient
        from app.services.ingestion.reconcile import find_missing
        creds = await _effective_hdika_creds(tenant_id)
        if not creds or not creds.get("api_key") or not creds.get("pharmacy_id"):
            return {"tenant_id": tenant_id, "status": "skipped", "note": "no_creds_or_pharmacy_id"}
        client = HdikaClient(dict(creds, throttle=0.05))
        try:
            end = datetime.now(tz=timezone.utc).date()
            res = await find_missing(db, client, tenant_id, end - timedelta(days=days), end)
        except HdikaAuthError as e:
            return await _pause_hdika_auth(db, tenant_id, str(e))
        finally:
            client.close()
        missing: dict = res["missing"]          # {external_id -> ημέρα}
        now = datetime.now(tz=timezone.utc)
        alerts = db["ingestion_alerts"]
        prev = await alerts.find_one({"kind": "reconcile_gap", "tenant_id": tenant_id}) or {}
        attempted = set(prev.get("attempted", []))
        # ΜΟΝΟ όσα δεν έχουμε ξαναδοκιμάσει → ένα backfill ανά λείπον (bounds retries)
        to_recover = {ext: d for ext, d in missing.items() if ext not in attempted}
        recovered_window = None
        if to_recover:
            mdays = sorted(set(to_recover.values()))
            since_iso = mdays[0]
            until_iso = (date.fromisoformat(mdays[-1]) + timedelta(days=1)).isoformat()
            hdika_backfill.apply_async((tenant_id, since_iso, until_iso),
                                       kwargs={"throttle": 0.05}, queue="backfill")
            recovered_window = [since_iso, until_iso]
        await alerts.update_one(
            {"kind": "reconcile_gap", "tenant_id": tenant_id},
            {"$set": {"kind": "reconcile_gap", "tenant_id": tenant_id,
                      "count": len(missing), "external_ids": sorted(missing)[:100],
                      "days": sorted(set(missing.values())),
                      "resolved": not missing, "updated_at": now,
                      "last_backfill_window": recovered_window,
                      "attempted": sorted(attempted | set(missing))[:1000]},
             "$setOnInsert": {"created_at": now}}, upsert=True)
        return {"tenant_id": tenant_id, "status": "ok", "hdika": res["hdika"],
                "ours": res["ours"], "missing": len(missing),
                "triggered_backfill": bool(to_recover), "window": recovered_window}
    return _run_async(_run())


@celery_app.task(name="app.workers.ingestion.deep_gap_scan",
                 bind=True, max_retries=2, autoretry_for=(ConnectionError, TimeoutError),
                 retry_backoff=True, retry_backoff_max=1800, retry_jitter=True)
def deep_gap_scan(self, tenant_id: str, max_days: int = 10) -> dict:
    """ΒΑΘΥΣ ΕΛΕΓΧΟΣ ΠΛΗΡΟΤΗΤΑΣ — εκτελέσεις που λείπουν ΑΝΕΞΑΡΤΗΤΑ ΗΛΙΚΙΑΣ.

    ΓΙΑΤΙ ΔΕΝ ΤΟ ΠΙΑΝΕΙ ΤΟ `reconcile_gaps`: εκείνο συγκρίνει ανά ΗΜΕΡΑ μέσα σε παράθυρο 40
    ημερών. Ό,τι λείπει από παλαιότερα δεν το ξανακοιτάζει ποτέ. Μετρημένο 24/09/2026: **363
    συνταγές / 521 εκτελέσεις** σε 10 από 13 φαρμακεία, κυρίως εκτός παραθύρου.

    Η ΗΔΥΚΑ ΜΑΣ ΤΟ ΛΕΕΙ ΗΔΗ: κάθε CDA κουβαλά `details.exec_count` = πόσες εκτελέσεις έχει ΑΥΤΗ
    η συνταγή. Το αποθηκεύαμε και δεν το διάβαζε κανείς. Όπου `exec_count` > όσες κρατάμε για το
    barcode, λείπει εκτέλεση — χωρίς να ρωτήσουμε καν την ΗΔΥΚΑ.

    ΔΕΝ ΓΡΑΦΕΙ ΝΕΑ ΛΟΓΙΚΗ ΑΝΤΛΗΣΗΣ: πυροδοτεί το ΙΔΙΟ `hdika_backfill` που χρησιμοποιεί ήδη το
    `reconcile_gaps`. Η άντληση είναι το πιο εύθραυστο κομμάτι — δεν της προσθέτουμε δεύτερο δρόμο.

    ΜΕ ΦΡΕΝΟ: το πολύ `max_days` ημέρες ανά τρέξιμο, και `attempted` ανά barcode ώστε ένα
    μη-ανακτήσιμο (π.χ. ακυρωμένο) να μη δοκιμάζεται αιώνια.
    """
    async def _run() -> dict:
        _, db = _fresh_db()
        if await _hdika_auth_paused(db, tenant_id):
            return {"tenant_id": tenant_id, "status": "skipped", "note": "auth_paused"}
        rows = await db["prescription_executions"].aggregate([
            {"$match": {"tenant_id": tenant_id, "source": "HDIKA",
                        "status": {"$ne": "cancelled"}, "details.exec_count": {"$gt": 0}}},
            {"$project": {"bc": {"$arrayElemAt": [{"$split": ["$external_id", ":"]}, 0]},
                          "ec": "$details.exec_count", "at": "$executed_at"}},
            {"$group": {"_id": "$bc", "ours": {"$sum": 1}, "hdika": {"$max": "$ec"},
                        "day": {"$min": "$at"}}},
            {"$match": {"$expr": {"$gt": ["$hdika", "$ours"]}}},
        ], allowDiskUse=True).to_list(length=None)

        alerts = db["ingestion_alerts"]
        prev = await alerts.find_one({"kind": "deep_gap", "tenant_id": tenant_id}) or {}
        attempted = set(prev.get("attempted", []))
        todo = [r for r in rows if r["_id"] not in attempted]

        # Μία ημέρα = ένα backfill window. Ομαδοποιούμε ώστε 40 λείποντα της ίδιας μέρας να
        # κοστίσουν ΕΝΑ πέρασμα, όχι σαράντα.
        days = sorted({r["day"].date().isoformat() for r in todo if r.get("day")})[:max_days]
        fired = []
        for d in days:
            until = (date.fromisoformat(d) + timedelta(days=1)).isoformat()
            hdika_backfill.apply_async((tenant_id, d, until), kwargs={"throttle": 0.05},
                                       queue="backfill")
            fired.append(d)
        done = {r["_id"] for r in todo if r.get("day") and r["day"].date().isoformat() in fired}
        now = datetime.now(tz=timezone.utc)
        await alerts.update_one(
            {"kind": "deep_gap", "tenant_id": tenant_id},
            {"$set": {"kind": "deep_gap", "tenant_id": tenant_id,
                      "gaps": len(rows), "remaining": max(0, len(todo) - len(done)),
                      "missing_executions": sum(int(r["hdika"] - r["ours"]) for r in rows),
                      "barcodes": sorted(r["_id"] for r in rows)[:100],
                      "resolved": not rows, "updated_at": now,
                      "last_windows": fired,
                      "attempted": sorted(attempted | done)[:5000]},
             "$setOnInsert": {"created_at": now}}, upsert=True)
        return {"tenant_id": tenant_id, "status": "ok", "gaps": len(rows),
                "missing_executions": sum(int(r["hdika"] - r["ours"]) for r in rows),
                "windows": fired}
    return _run_async(_run())


@celery_app.task(name="app.workers.ingestion.dispatch_deep_gap_scan")
def dispatch_deep_gap_scan() -> int:
    """Beat (εβδομαδιαίο): βαθύς έλεγχος πληρότητας σε κάθε GR/ΗΔΥΚΑ φαρμακείο.

    Εβδομαδιαίο και ΟΧΙ ημερήσιο: σαρώνει ΟΛΟ το ιστορικό και πυροδοτεί backfill — δεν έχει
    νόημα κάθε μέρα, και η ουρά `backfill` έχει άλλη δουλειά.
    """
    async def _run() -> list[str]:
        _, db = _fresh_db()
        return await _gr_hdika_tenant_ids(db)
    ids = _run_async(_run())
    for tid in ids:
        deep_gap_scan.apply_async(args=[tid], queue="backfill")
    return len(ids)


@celery_app.task(name="app.workers.ingestion.dispatch_reconcile_gaps")
def dispatch_reconcile_gaps() -> int:
    """Beat (daily): για κάθε GR/ΗΔΥΚΑ tenant, εντοπισμός & ανάκτηση εκτελέσεων που λείπουν τοπικά.
    Τρέχει στην ουρά backfill ώστε να μην κλέβει slots από τον incremental sync."""
    from app.services.ingestion.reconcile import RECONCILE_WINDOW_DAYS
    async def _run() -> list[str]:
        _, db = _fresh_db()
        return await _gr_hdika_tenant_ids(db)
    ids = _run_async(_run())
    for tid in ids:
        reconcile_gaps_task.apply_async(args=[tid, RECONCILE_WINDOW_DAYS], queue="backfill")
    return len(ids)


@celery_app.task(name="app.workers.ingestion.reconcile_cross_tenant_leaks",
                 bind=True, max_retries=2, autoretry_for=(ConnectionError, TimeoutError),
                 retry_backoff=True, retry_backoff_max=1800, retry_jitter=True)
def reconcile_cross_tenant_leaks_task(self, tenant_id: str, days: int = 120) -> dict:
    """GDPR φρουρός: ανιχνεύει ΔΙΑΡΡΟΕΣ — εκτελέσεις που ΑΝΗΚΟΥΝ σε ΑΥΤΟΝ τον tenant (το scoped ΗΔΥΚΑ
    feed του τις επιστρέφει) αλλά κάθονται σε ΑΛΛΟΝ tenant (κρατώντας raw ΑΜΚΑ ασθενή) — και τις
    ΜΕΤΑΦΕΡΕΙ στον σωστό. Αυθεντικός εντοπισμός = `find_missing` (feed vs βάση)· ΠΡΑΓΜΑΤΙΚΗ διαρροή =
    missing που ΥΠΑΡΧΕΙ σε άλλον tenant (τα υπόλοιπα missing = late registrations → reconcile_gaps).
    Η μεταφορά γίνεται με στοχευμένο backfill → ο `engine._release_cross_tenant_clash` σβήνει το
    αντίγραφο-διαρροή (backup + καθαρισμός ορφανού ασθενή/γιατρού) & γράφει στον σωστό με το δικό του
    pepper. Τρέχει daily ανά tenant — καμία διαρροή δεν μένει πάνω από μία μέρα."""
    async def _run() -> dict:
        _, db = _fresh_db()
        if await _hdika_auth_paused(db, tenant_id):
            return {"tenant_id": tenant_id, "status": "skipped", "note": "auth_paused"}
        from app.api.v1.routers.ingestion import _effective_hdika_creds
        from app.services.ingestion.hdika_client import HdikaClient
        from app.services.ingestion.reconcile import find_missing
        creds = await _effective_hdika_creds(tenant_id)
        if not creds or not creds.get("api_key") or not creds.get("pharmacy_id"):
            return {"tenant_id": tenant_id, "status": "skipped", "note": "no_creds_or_pharmacy_id"}
        client = HdikaClient(dict(creds, throttle=0.05))
        try:
            end = datetime.now(tz=timezone.utc).date()
            res = await find_missing(db, client, tenant_id, end - timedelta(days=days), end)
        except HdikaAuthError as e:
            return await _pause_hdika_auth(db, tenant_id, str(e))
        finally:
            client.close()
        # ΠΡΑΓΜΑΤΙΚΗ διαρροή = missing που υπάρχει ΤΩΡΑ σε ΑΛΛΟΝ tenant (όχι απλή late registration)
        leaks: dict = {}
        for ext, day in res["missing"].items():
            other = await db["prescription_executions"].find_one(
                {"source": "HDIKA", "external_id": ext, "tenant_id": {"$ne": tenant_id}},
                {"tenant_id": 1})
            if other:
                leaks[ext] = day
        now = datetime.now(tz=timezone.utc)
        window = None
        if leaks:
            mdays = sorted(set(leaks.values()))
            since_iso = mdays[0]
            until_iso = (date.fromisoformat(mdays[-1]) + timedelta(days=1)).isoformat()
            # στοχευμένο backfill στα leaked days → _persist κάνει AUTO-TRANSFER στον σωστό (εμάς)
            hdika_backfill.apply_async((tenant_id, since_iso, until_iso),
                                       kwargs={"throttle": 0.05}, queue="backfill")
            window = [since_iso, until_iso]
        await db["ingestion_alerts"].update_one(
            {"kind": "cross_tenant_leak_scan", "tenant_id": tenant_id},
            {"$set": {"kind": "cross_tenant_leak_scan", "tenant_id": tenant_id,
                      "leaks": len(leaks), "leak_ids": sorted(leaks)[:100],
                      "recovery_window": window, "hdika": res["hdika"], "ours": res["ours"],
                      "updated_at": now},
             "$setOnInsert": {"created_at": now}}, upsert=True)
        return {"tenant_id": tenant_id, "status": "ok", "leaks": len(leaks),
                "triggered_transfer": bool(leaks), "window": window}
    return _run_async(_run())


@celery_app.task(name="app.workers.ingestion.dispatch_cross_tenant_leaks")
def dispatch_cross_tenant_leaks() -> int:
    """Beat (daily): ανά GR/ΗΔΥΚΑ tenant, σάρωση για διαρροές cross-tenant & αυτόματη μεταφορά στον
    σωστό. Ουρά backfill ώστε να μην κλέβει slots από τον incremental sync."""
    async def _run() -> list[str]:
        _, db = _fresh_db()
        return await _gr_hdika_tenant_ids(db)
    ids = _run_async(_run())
    for tid in ids:
        reconcile_cross_tenant_leaks_task.apply_async(args=[tid, 120], queue="backfill")
    return len(ids)


@celery_app.task(name="app.workers.ingestion.dispatch_amount_audit")
def dispatch_amount_audit() -> int:
    """Beat-scheduled. Enqueue an amount-audit batch per GR tenant — verifies each execution's
    ποσά απέναντι στο ΕΝΤΥΠΟ (PDF) της ΗΔΥΚΑ (ground truth) & διορθώνει. Runs on the backfill queue
    so it never steals the incremental-sync slots; drains the historical backlog batch-by-batch and
    keeps up with new executions daily."""
    async def _run() -> list[str]:
        client, db = _fresh_db()
        try:
            return await _gr_hdika_tenant_ids(db)
        finally:
            client.close()
    ids = _run_async(_run())
    for tid in ids:
        amount_audit_task.apply_async(args=[tid, settings.AMOUNT_AUDIT_BATCH], queue="backfill")
    return len(ids)


@celery_app.task(name="app.workers.ingestion.amount_audit",
                 bind=True, max_retries=2, autoretry_for=(ConnectionError, TimeoutError),
                 retry_backoff=True, retry_backoff_max=1800, retry_jitter=True)
def amount_audit_task(self, tenant_id: str, limit: int = 150) -> dict:
    """Audit one tenant's next batch of un-audited executions vs the ΗΔΥΚΑ printout & correct."""
    async def _run() -> dict:
        client, db = _fresh_db()
        try:
            from app.services.ingestion.amount_audit import audit_amounts_against_printout
            return await audit_amounts_against_printout(tenant_id, db=db, limit=limit)
        finally:
            client.close()
    return _run_async(_run())


@celery_app.task(name="app.workers.ingestion.dispatch_influenza_sync")
def dispatch_influenza_sync() -> int:
    """Beat-scheduled (daily). Enqueue a flu-vaccination sync per GR tenant with ΗΔΥΚΑ creds."""
    async def _run() -> list[str]:
        client, db = _fresh_db()
        try:
            from app.services.ingestion_gate import eligible_tenant_ids
            return await eligible_tenant_ids(db)
        finally:
            client.close()
    tenant_ids = _run_async(_run())
    for tid in tenant_ids:
        influenza_sync_task.delay(tid)
    return len(tenant_ids)


@celery_app.task(name="app.workers.ingestion.influenza_sync",
                 bind=True, max_retries=3, autoretry_for=(ConnectionError, TimeoutError),
                 retry_backoff=True, retry_backoff_max=1800, retry_jitter=True)
def influenza_sync_task(self, tenant_id: str) -> dict:
    """Sync one tenant's seasonal-flu vaccinations from the ΗΔΥΚΑ Influenza Registry."""
    async def _run() -> dict:
        client, db = _fresh_db()
        try:
            from app.services.ingestion.influenza import sync_influenza
            return await sync_influenza(tenant_id, db=db, dry_run=False)
        finally:
            client.close()
    return _run_async(_run())


@celery_app.task(
    name="app.workers.ingestion.hdika_incremental_sync",
    bind=True, max_retries=5, autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True, retry_backoff_max=3600, retry_jitter=True,
    # Backstop: ένα incremental είναι πλέον λεπτά (parallel CDA). Αν ξεπεράσει 30′ κάτι πάει στραβά →
    # σκοτώνεται (το lock ελευθερώνεται στο finally) & ξανατρέχει στο επόμενο beat. Τα backfills ΔΕΝ
    # έχουν αυτό το όριο (τρέχουν στο δικό τους task/queue).
    soft_time_limit=1800, time_limit=2100,
)
def hdika_incremental_sync(self, tenant_id: str, queued_token: str | None = None) -> dict:
    """Pull new ΗΔΥΚΑ executions since the last watermark; idempotent. Μπαίνει στην ουρά ΜΟΝΟ μέσω
    `enqueue_incremental_sync`· η σημαία «στην ουρά» σβήνει όταν τελειώσει (όποιος κι αν είναι ο δρόμος)."""
    try:
        return _incremental_sync(self, tenant_id, queued_token)
    finally:
        _clear_queued(tenant_id, queued_token)


def _incremental_sync(self, tenant_id: str, queued_token: str | None) -> dict:
    # Per-tenant lock: if a previous sync for this tenant is still running (slow ΗΔΥΚΑ / big
    # window), SKIP this beat instead of stacking a duplicate concurrent sync.
    acquired, _release_lock = _sync_lock(f"hdika:sync:lock:{tenant_id}", ttl=7200)
    if not acquired:
        return {"tenant_id": tenant_id, "status": "skipped", "note": "sync already running"}

    async def _run() -> dict:
        client, db = _fresh_db()
        try:
            if await _hdika_auth_paused(db, tenant_id):   # μπήκε σε παύση από άλλο task → μη ξαναδοκιμάσεις
                return {"tenant_id": tenant_id, "status": "skipped", "note": "auth_paused"}
            # Παλιές εργασίες χωρίς σημαία (στοιβαγμένες πριν τις 02/11/2026): αν μόλις έγινε επιτυχής
            # συγχρονισμός, κλείνουν χωρίς κλήση στην ΗΔΥΚΑ — η ουρά αδειάζει μόνη της.
            if queued_token is None and await db["sync_jobs"].find_one(  # tenant-ok: φίλτρο tenant_id
                    {"tenant_id": tenant_id, "type": "incremental", "status": "success",
                     "finished_at": {"$gte": datetime.now(tz=timezone.utc) - timedelta(minutes=4)}},
                    {"_id": 1}):
                return {"tenant_id": tenant_id, "status": "skipped", "note": "synced moments ago"}
            from app.api.v1.routers.ingestion import _effective_hdika_creds
            # FULL effective creds — production ΚΛΗΡΟΝΟΜΕΙ platform api_key/integrator (test→sandbox).
            # ΚΡΙΣΙΜΟ (2026-07-02): το παλιό inline building ΔΕΝ κληρονομούσε το production api_key →
            # νέα φαρμακεία (μόνο username+password) έτρεχαν ΧΩΡΙΣ key → ΗΔΥΚΑ 911 → 0 records.
            creds = dict(await _effective_hdika_creds(tenant_id))
            creds.setdefault("throttle", 0.1)        # gentle on ΗΔΥΚΑ
            since = await _watermark(db, tenant_id)
            now = datetime.now(tz=timezone.utc)
            # ΜΕ ΚΑΤΑΛΟΓΟ. Χωρίς αυτόν (έτσι ήταν από την πρώτη μέρα, 06/06/2026) κάθε νέα εκτέλεση
            # έπαιρνε barcode = σκέτο ΕΟΦ αντί για EAN `280…` → ΔΕΥΤΕΡΟ προϊόν για κάθε φάρμακο,
            # χονδρική 100% ΕΚΤΙΜΗΣΗ, 0/875 ναρκωτικά σημειωμένα (μετρημένο 09/2026). Το ιστορικό
            # (backfill) είχε κατάλογο — γι' αυτό φαινόταν σαν «η ΗΔΥΚΑ άλλαξε κωδικοποίηση».
            from app.services.ingestion.hdika_catalog import load_catalog_map
            cat = await load_catalog_map(db)
            records = HdikaAdapter(creds, catalog=cat).fetch(since=since)
            job = await IngestionEngine(tenant_id, db=db).ingest(
                source="HDIKA", job_type="incremental", records=records,
                window=(since, now), task_id=self.request.id)
            await _maybe_first_sync_alert(db, tenant_id, int(job["stats"].get("inserted", 0)))
            return {"tenant_id": tenant_id, "status": job["status"], "stats": job["stats"]}
        except HdikaAuthError as e:   # λάθος/ληγμένος κωδικός → ΠΑΥΣΗ tenant + ειδοποίηση (μη retry)
            return await _pause_hdika_auth(db, tenant_id, str(e))
        except PermissionError as e:  # GDPR guard (δεν βρέθηκε pharmacy_id) → καθαρό μήνυμα, όχι σιωπηλό stall
            return await _record_hdika_config_error(db, tenant_id, str(e))
        finally:
            client.close()

    try:
        return _run_async(_run())
    finally:
        _release_lock()


@celery_app.task(name="app.workers.ingestion.hdika_backfill", bind=True,
                 acks_late=False, max_retries=0)
def hdika_backfill(self, tenant_id: str, since_iso: str, until_iso: str | None = None,
                   throttle: float = 0.0, continue_floor_iso: str | None = None) -> dict:
    """Historical ΗΔΥΚΑ ingest for the window [`since_iso`, `until_iso`] (until defaults
    to today), recent-first, in the worker's own Celery process so it survives. Idempotent.

    If `continue_floor_iso` is set, the backfill SELF-CHAINS: after this 400-day chunk it checks
    whether older data was fetched and, if there is still history above the floor, re-enqueues the
    next older chunk. The «resume cursor» is min(executed_at) — re-triggering always continues from
    where it stopped, even after an interruption. Stops when no older data exists or the floor is hit."""
    from app.services.ingestion.hdika_catalog import load_catalog_map

    async def _oldest(db) -> datetime | None:
        d = await db["prescription_executions"].find_one(
            {"tenant_id": tenant_id}, sort=[("executed_at", 1)], projection={"executed_at": 1})
        return d.get("executed_at") if d else None

    async def _run() -> dict:
        client, db = _fresh_db()
        try:
            if await _hdika_auth_paused(db, tenant_id):   # παύση λόγω λάθους κωδικού → μη χτυπάς την ΗΔΥΚΑ
                return {"tenant_id": tenant_id, "status": "skipped", "note": "auth_paused"}
            before_min = await _oldest(db)
            # Guard: never run two backfills for one tenant at once (they'd race over the
            # same window). Skip if one is already running with a live heartbeat (<10min).
            from datetime import datetime as _dt
            fresh = _dt.now(tz=timezone.utc) - timedelta(minutes=10)
            busy = await db["sync_jobs"].find_one(
                {"tenant_id": tenant_id, "type": "backfill", "status": "running",
                 "updated_at": {"$gte": fresh}})
            if busy:
                return {"tenant_id": tenant_id, "status": "skipped",
                        "note": "backfill already running"}
            from app.api.v1.routers.ingestion import _effective_hdika_creds
            # FULL effective creds — production ΚΛΗΡΟΝΟΜΕΙ platform api_key/integrator (test→sandbox).
            # ΚΡΙΣΙΜΟ (2026-07-02): το παλιό inline building ΔΕΝ κληρονομούσε το production api_key →
            # νέα φαρμακεία (μόνο username+password) το backfill έτρεχε ΧΩΡΙΣ key → 911 → 0 records.
            creds = dict(await _effective_hdika_creds(tenant_id))
            creds["throttle"] = throttle
            cat = await load_catalog_map(db)
            since = datetime.fromisoformat(since_iso)
            if since.tzinfo is None:
                since = since.replace(tzinfo=timezone.utc)
            until = datetime.now(tz=timezone.utc)
            if until_iso:
                until = datetime.fromisoformat(until_iso)
                if until.tzinfo is None:
                    until = until.replace(tzinfo=timezone.utc)
            records = HdikaAdapter(creds, catalog=cat).fetch(since=since, until=until)
            job = await IngestionEngine(tenant_id, db=db).ingest(
                source="HDIKA", job_type="backfill", records=records, window=(since, until),
                task_id=self.request.id)
            await _maybe_first_sync_alert(db, tenant_id, int(job["stats"].get("inserted", 0)))
            result = {"tenant_id": tenant_id, "status": job["status"], "stats": job["stats"]}
            # AUTO-CHAIN: αν ζητήθηκε ιστορική συνέχιση & κατεβάσαμε παλαιότερα δεδομένα και υπάρχει
            # ακόμη ιστορία πάνω από το floor → enqueue το επόμενο (παλαιότερο) chunk.
            if continue_floor_iso:
                floor = datetime.fromisoformat(continue_floor_iso)
                if floor.tzinfo is None:
                    floor = floor.replace(tzinfo=timezone.utc)
                # ΤΟ ΦΡΕΝΟ ΖΕΙ ΕΔΩ, ΟΧΙ ΜΟΝΟ ΣΤΟΝ ΔΡΟΜΟΛΟΓΗΤΗ (19/09/2026): το floor έρχεται
                # ως όρισμα, άρα όποιος καλέσει το task απευθείας μπορεί να ζητήσει ό,τι θέλει
                # — π.χ. 2015 — και να κατεβάσει 11 χρόνια που το παράθυρο διατήρησης θα σβήσει
                # ούτως ή άλλως. Ένα όριο που επιβάλλεται μόνο στον καλούντα δεν είναι όριο.
                from app.services.data_retention import tenant_cutoff
                floor = max(floor, await tenant_cutoff(db, tenant_id))
                new_min = await _oldest(db)
                progressed = (before_min is None) or (new_min and new_min < before_min)
                if (progressed and new_min and new_min.date() > floor.date()
                        and since.date() > floor.date()):
                    nxt_until = new_min
                    nxt_since = max(floor, nxt_until - timedelta(days=395))
                    hdika_backfill.apply_async(
                        (tenant_id, nxt_since.isoformat(), nxt_until.isoformat()),
                        kwargs={"throttle": throttle, "continue_floor_iso": continue_floor_iso})
                    result["continuing_from"] = nxt_since.date().isoformat()
                else:
                    result["historical_complete"] = True
                    # ΑΠΟΘΗΚΕΥΣΕ ΤΟ. Πριν ζούσε ΜΟΝΟ στο αποτέλεσμα του task (χάνεται), οπότε ο
                    # δρομολογητής των 20΄ έβλεπε «η παλαιότερη εκτέλεση (02/01) είναι μετά το όριο
                    # (01/01)» και ξανάρχιζε — ΓΙΑ ΠΑΝΤΑ, γιατί την 01/01 δεν εκτελείται τίποτα.
                    # Μετρημένο: ~500 άσκοπες αντλήσεις/ημέρα προς την ΗΔΥΚΑ (23–28/09/2026).
                    # Μόνο αν όντως ψάξαμε ΩΣ το όριο (since ≤ floor) — αλλιώς δεν ξέρουμε ότι τελείωσε.
                    if since.date() <= floor.date():
                        await db["hdika_history"].update_one(
                            {"_id": tenant_id},
                            {"$set": {"tenant_id": tenant_id,
                                      "complete_floor": floor.date().isoformat(),
                                      "oldest_found": (new_min.date().isoformat() if new_min else None),
                                      "at": datetime.now(tz=timezone.utc)}}, upsert=True)
            return result
        except HdikaAuthError as e:   # λάθος/ληγμένος κωδικός → ΠΑΥΣΗ tenant (μη retry/chain)
            return await _pause_hdika_auth(db, tenant_id, str(e))
        except PermissionError as e:  # GDPR guard (δεν βρέθηκε pharmacy_id) → καθαρό μήνυμα, όχι σιωπηλό stall
            return await _record_hdika_config_error(db, tenant_id, str(e))
        finally:
            client.close()

    return _run_async(_run())


@celery_app.task(name="app.workers.ingestion.hdika_backfill_continue", bind=True, max_retries=0)
def hdika_backfill_continue(self, tenant_id: str, floor_iso: str | None = None) -> dict:
    """Συνέχιση ιστορικής άντλησης από εκεί που σταμάτησε: κατεβάζει τα ΠΑΛΑΙΟΤΕΡΑ από όσα έχουμε,
    μέχρι το floor (default = history_from ή 01/01/2024). Resumable — ξεκινά πάντα από το τρέχον
    min(executed_at), οπότε ένα re-trigger μετά από διακοπή συνεχίζει χωρίς να ξαναρχίζει."""
    async def _seed():
        client, db = _fresh_db()
        try:
            floor = None
            if floor_iso:
                floor = datetime.fromisoformat(floor_iso)
            if floor is None:
                hf = (vault.get_secret(f"tenants/{tenant_id}/hdika") or {}).get("history_from")
                if hf:
                    floor = datetime.strptime(str(hf)[:10], "%Y-%m-%d")
            if floor is None:
                floor = datetime(2024, 1, 1)
            if floor.tzinfo is None:
                floor = floor.replace(tzinfo=timezone.utc)
            # Ίδιο φρένο και στην αφετηρία — δες το σχόλιο στην αλυσίδα (hdika_backfill).
            from app.services.data_retention import tenant_cutoff
            floor = max(floor, await tenant_cutoff(db, tenant_id))
            d = await db["prescription_executions"].find_one(
                {"tenant_id": tenant_id}, sort=[("executed_at", 1)], projection={"executed_at": 1})
            until = d.get("executed_at") if d else datetime.now(tz=timezone.utc)
            return floor, until
        finally:
            client.close()

    floor, until = _run_async(_seed())
    if until.date() <= floor.date():
        return {"tenant_id": tenant_id, "status": "already_complete",
                "note": f"data already reaches {floor.date().isoformat()}"}
    since = max(floor, until - timedelta(days=395))
    hdika_backfill.apply_async(
        (tenant_id, since.isoformat(), until.isoformat()),
        kwargs={"continue_floor_iso": floor.isoformat()})
    return {"tenant_id": tenant_id, "status": "started",
            "floor": floor.date().isoformat(), "first_chunk_from": since.date().isoformat(),
            "until": until.date().isoformat()}


@celery_app.task(name="app.workers.ingestion.dispatch_historical_continue")
def dispatch_historical_continue() -> int:
    """Self-heal (beat): re-trigger ιστορική συνέχιση για tenants με `history_from` που δεν έχουν
    ακόμη φτάσει εκεί — auto-resume αν ένα chunk σκοτώθηκε. Παραλείπει όσους τρέχουν ήδη backfill."""
    async def _run():
        client, db = _fresh_db()
        try:
            todo = []
            from app.services.ingestion_gate import eligible_tenant_ids
            for tid in await eligible_tenant_ids(db):
                hf = (vault.get_secret(f"tenants/{tid}/hdika") or {}).get("history_from")
                if not hf:
                    continue
                try:
                    floor = datetime.strptime(str(hf)[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
                except ValueError:
                    continue
                # μη πας πιο πίσω από το retention παράθυρο του φαρμακείου (αλλιώς re-download καθαρισμένων)
                from app.services.data_retention import tenant_cutoff
                floor = max(floor, await tenant_cutoff(db, tid))
                # Ήδη ψαγμένο ΩΣ αυτό το όριο (ή παλαιότερο) → τίποτα άλλο δεν υπάρχει εκεί πίσω.
                done = await db["hdika_history"].find_one({"_id": tid}, {"complete_floor": 1})
                if done and str(done.get("complete_floor") or "9999") <= floor.date().isoformat():
                    continue
                d = await db["prescription_executions"].find_one(
                    {"tenant_id": tid}, sort=[("executed_at", 1)], projection={"executed_at": 1})
                oldest = d.get("executed_at") if d else None
                if oldest and oldest.date() > floor.date():
                    busy = await db["sync_jobs"].find_one(
                        {"tenant_id": tid, "type": "backfill", "status": "running",
                         "updated_at": {"$gte": datetime.now(tz=timezone.utc) - timedelta(minutes=12)}})
                    if not busy:
                        todo.append((tid, floor.isoformat()))
            return todo
        finally:
            client.close()

    todo = _run_async(_run())
    for tid, floor_iso in todo:
        hdika_backfill_continue.delay(tid, floor_iso)
    return len(todo)


@celery_app.task(name="app.workers.ingestion.reap_stalled_sync")
def reap_stalled_sync(stall_minutes: int = 10) -> dict:
    """Watchdog (beat). A healthy sync writes a heartbeat (`updated_at`) every 20 records.
    If a 'running' job hasn't progressed for >`stall_minutes`, its worker is stuck →
    KILL the Celery task (SIGKILL, no redelivery) and mark the job failed. 10min gives a heavy
    rate-limited backfill page room to finish before being (falsely) reaped."""
    async def _run() -> dict:
        client, db = _fresh_db()
        try:
            cutoff = datetime.now(tz=timezone.utc) - timedelta(minutes=stall_minutes)
            nonlocal backfills
            killed: list[str] = []
            cursor = db["sync_jobs"].find(  # tenant-ok: platform stalled-job watchdog (all tenants)
                {"status": "running", "$or": [
                    {"updated_at": {"$lt": cutoff}},
                    {"updated_at": {"$exists": False}, "started_at": {"$lt": cutoff}}]})
            async for j in cursor:
                tid = j.get("task_id")
                if tid:
                    # terminate the running task + revoke so acks_late can't redeliver it
                    celery_app.control.revoke(tid, terminate=True, signal="SIGKILL")
                # Release the per-tenant lock — a SIGKILL/worker-restart never runs the task's
                # `finally`, so the lock (2h TTL) would otherwise block this tenant's syncs.
                ten = j.get("tenant_id")
                if ten:
                    try:
                        rr = _redis.from_url(settings.REDIS_URL)
                        rr.delete(f"hdika:sync:lock:{ten}", _QUEUED_KEY.format(ten))
                        rr.close()
                    except Exception:  # noqa: BLE001
                        pass
                await db["sync_jobs"].update_one(
                    {"_id": j["_id"]},
                    {"$set": {"status": "failed", "finished_at": datetime.now(tz=timezone.utc),
                              "error": f"stalled (no progress >{stall_minutes}min) — killed by watchdog"}})
                killed.append(str(j["_id"]))
                if j.get("type") == "backfill":
                    backfills += 1
            return {"killed": killed, "count": len(killed), "backfills": backfills}
        finally:
            client.close()

    backfills = 0
    res = _run_async(_run())
    # ΑΜΕΣΗ συνέχιση ιστορικού (25/11/2026): κάθε deploy ανανεώνει τους workers και κόβει όποιο backfill
    # τρέχει· πριν, η συνέχιση περίμενε τον γύρο των 20′ του `dispatch_historical_continue` → ένα νέο
    # φαρμακείο έβλεπε τον συγχρονισμό «σταματημένο» έως ~30′ μετά από κάθε deploy (pharmacy-295). Ο ίδιος
    # dispatcher (ίδιοι έλεγχοι: floor, retention, «τρέχει ήδη;»), απλώς τώρα.
    if res.get("backfills"):
        try:
            dispatch_historical_continue.delay()
        except Exception:  # noqa: BLE001 — ο γύρος των 20′ μένει ως δίχτυ
            pass
    return res


@celery_app.task(name="app.workers.ingestion.gesy_xml_ingest")
def gesy_xml_ingest(tenant_id: str, object_ref: str) -> dict:
    """ΓΕΣΥ (CY) — step 2. Parse stored XML via the same engine. Placeholder."""
    return {"tenant_id": tenant_id, "status": "stub", "note": "GESY automation = step 2"}


@celery_app.task(name="app.workers.ingestion.heal_missing_cda")
def heal_missing_cda(limit_per_tenant: int = 25) -> dict:
    """SELF-HEAL: εκτελέσεις που μπήκαν με ΠΑΛΙΟΤΕΡΟ parser δεν έχουν κάποια CDA-πεδία (π.χ.
    `details.intangible` «άυλη συνταγή» = 1.5.10). Ξανα-ανακτούμε την CDA & γεμίζουμε το πεδίο ΟΤΑΝ η
    ΗΔΥΚΑ είναι διαθέσιμη — best-effort & throttled: αν η CDA πέφτει (503) σταματάμε νωρίς και
    ξαναδοκιμάζουμε στο επόμενο run. Παύει για tenants σε auth-pause (μη χτυπάμε με λάθος κωδικό)."""
    from app.services.ingestion.hdika_client import HdikaClient

    async def _run() -> dict:
        client, db = _fresh_db()
        try:
            from app.api.v1.routers.ingestion import _effective_hdika_creds
            healed = scanned = 0
            from app.services.ingestion_gate import eligible_tenant_ids
            tenants = await eligible_tenant_ids(db)
            for tid in tenants:
                seen, barcodes = set(), []
                async for e in db["prescription_executions"].find(
                        {"tenant_id": tid, "details.intangible": None},  # = λείπει (γράφεται πάντα bool)· χρησιμοποιεί index
                        {"external_id": 1}).sort("executed_at", -1).limit(limit_per_tenant * 4):
                    bc = str(e["external_id"]).split(":")[0]
                    if bc not in seen:
                        seen.add(bc)
                        barcodes.append(bc)
                    if len(barcodes) >= limit_per_tenant:
                        break
                if not barcodes:
                    continue
                creds = dict(await _effective_hdika_creds(tid))
                creds.setdefault("throttle", 0.15)
                cl = HdikaClient(creds)
                fails = 0
                try:
                    for bc in barcodes:
                        scanned += 1
                        cda = await asyncio.to_thread(cl._fetch_cda, bc)  # sync → thread (best-effort)
                        # parse_cda_full βάζει το «άυλη» (1.5.10) στο cda["details"]["intangible"]
                        # — ΟΧΙ top-level. Διαβάζουμε τη ΣΩΣΤΗ (πραγματική) τιμή True/False από την CDA.
                        cda_det = (cda or {}).get("details") or {}
                        if cda and "intangible" in cda_det:
                            await db["prescription_executions"].update_many(
                                {"tenant_id": tid, "external_id": {"$regex": "^" + re.escape(bc)}},
                                {"$set": {"details.intangible": bool(cda_det.get("intangible"))}})
                            healed += 1
                            fails = 0
                        else:
                            fails += 1
                            if fails >= 5:      # η ΗΔΥΚΑ μάλλον down → σταμάτα, ξαναδοκίμασε αργότερα
                                break
                finally:
                    cl.close()
            return {"healed_barcodes": healed, "scanned": scanned}
        finally:
            client.close()

    return _run_async(_run())


@celery_app.task(name="app.workers.ingestion.refresh_stale_coupons")
def refresh_stale_coupons(limit_per_tenant: int = 40) -> dict:
    """SELF-HEAL (27/11/2026): εγγραφές `barcode:N` που αντλήθηκαν πριν η ΗΔΥΚΑ καταχωρίσει το κουπόνι
    της φάσης N (`coupons_stale`) → ξαναδιαβάζουμε το CDA και γράφουμε τα κουπόνια/τεμάχια
    (services/ingestion/coupon_refresh.py). Μόνο φαρμακεία με δικαίωμα συγχρονισμού (ingestion_gate)·
    το πολύ MAX_ATTEMPTS προσπάθειες ανά εγγραφή· σταματά νωρίς αν η ΗΔΥΚΑ δεν απαντά."""
    from app.services.ingestion.hdika_client import HdikaClient

    async def _run() -> dict:
        client, db = _fresh_db()
        try:
            from app.api.v1.routers.ingestion import _effective_hdika_creds
            from app.services.dispensed import rx_root
            from app.services.ingestion import coupon_refresh as cr
            from app.services.ingestion_gate import eligible_tenant_ids
            out = {"barcodes": 0, "items": 0, "still_stale": 0, "failed": 0}
            for tid in await eligible_tenant_ids(db):
                barcodes: list[str] = []
                async for e in db["prescription_executions"].find(
                        {"tenant_id": tid, "coupons_stale": True,
                         "coupon_refresh_attempts": {"$not": {"$gte": cr.MAX_ATTEMPTS}}},
                        {"external_id": 1}).sort("executed_at", -1).limit(limit_per_tenant * 3):
                    bc = rx_root(e["external_id"])
                    if bc not in barcodes:
                        barcodes.append(bc)
                    if len(barcodes) >= limit_per_tenant:
                        break
                if not barcodes:
                    continue
                creds = dict(await _effective_hdika_creds(tid))
                creds.setdefault("throttle", 0.15)
                cl = HdikaClient(creds)
                fails = 0
                try:
                    for bc in barcodes:
                        res = await cr.refresh_rx(db, tid, bc, client=cl)
                        if not res.get("ok"):
                            out["failed"] += 1
                            await db["prescription_executions"].update_many(
                                {"tenant_id": tid, "coupons_stale": True,
                                 "external_id": {"$regex": "^" + re.escape(bc) + "(:|$)"}},
                                {"$inc": {"coupon_refresh_attempts": 1}})
                            fails += 1
                            if fails >= 5:      # η ΗΔΥΚΑ μάλλον down → ξαναδοκίμασε στο επόμενο run
                                break
                            continue
                        fails = 0
                        out["barcodes"] += 1
                        out["items"] += res.get("items", 0)
                        out["still_stale"] += res.get("still_stale", 0)
                finally:
                    cl.close()
            return out
        finally:
            client.close()

    return _run_async(_run())


# ── Ειδοποίηση φαρμακοποιού όταν παγώσει ο συγχρονισμός ΗΔΥΚΑ ────────────────────────────────────
_SETTINGS_URL = "https://app.rxvision.gr/settings/ingestion"
_AUTH_NOTIFY_MAX_DAYS = 5       # μία υπενθύμιση/ημέρα, το πολύ 5· μετά σιωπή (δεν γινόμαστε spam)
_AUTH_NOTIFY_MIN_GAP_H = 23     # 23 κι όχι 24: ο ωριαίος παλμός αλλιώς «γλιστράει» και χάνει μέρα


def _pharmacy_email(t: dict) -> str | None:
    """Το email της καρτέλας του φαρμακείου (τιμολόγηση → εταιρεία)."""
    comp, bill = t.get("company") or {}, t.get("billing_profile") or {}
    return (bill.get("email") or comp.get("email") or bill.get("billing_email") or "").strip() or None


def _is_mobile(num: str | None) -> bool:
    d = "".join(ch for ch in str(num or "") if ch.isdigit())
    if d.startswith("0030"):
        d = d[4:]
    elif d.startswith("30") and len(d) == 12:
        d = d[2:]
    return len(d) == 10 and d.startswith("69")


async def _pharmacy_mobile(db, t: dict) -> str | None:
    """ΚΙΝΗΤΟ του φαρμακείου για SMS: τιμολόγηση → εταιρεία → επαφή → χρήστης. Σταθερό (210…) δεν
    παίρνει SMS — γι' αυτό ψάχνουμε το πρώτο που είναι κινητό, όχι απλώς το πρώτο τηλέφωνο."""
    comp, bill = t.get("company") or {}, t.get("billing_profile") or {}
    for n in (bill.get("phone"), comp.get("phone"), t.get("contact_phone")):
        if _is_mobile(n):
            return str(n).strip()
    async for u in db["users"].find({"tenant_id": t["_id"], "phone": {"$nin": [None, ""]}}, {"phone": 1}):
        if _is_mobile(u.get("phone")):
            return str(u["phone"]).strip()
    return None


def _auth_pause_sms(err: str | None, name: str, link: str) -> str:
    low = str(err or "").lower()
    if "κλειδ" in low or "lock" in low:
        return (f"RxVision: ο λογαριασμός ΗΔΥΚΑ του φαρμακείου {name} κλειδώθηκε και ο συγχρονισμός "
                f"σταμάτησε. Ξεκλειδώστε τον στην ΗΔΥΚΑ και μετά βάλτε τον κωδικό εδώ: {link}")
    return (f"RxVision: ο συγχρονισμός του φαρμακείου {name} με την ΗΔΥΚΑ σταμάτησε γιατί άλλαξε ο "
            f"κωδικός ΗΔΥΚΑ. Βάλτε τον νέο εδώ (ισχύει 48 ώρες): {link}")


def _auth_pause_copy(err: str | None) -> tuple[str, str]:
    """(αιτία, οδηγία) ανάλογα με το ΓΙΑΤΙ πάγωσε. Το να πεις «πέρασε τον κωδικό» σε κάποιον με
    ΚΛΕΙΔΩΜΕΝΟ λογαριασμό τον στέλνει να χτυπάει σε τοίχο — γι' αυτό ξεχωρίζουμε τις περιπτώσεις."""
    low = str(err or "").lower()
    if "κλειδ" in low or "lock" in low:
        return ("Ο λογαριασμός σου στην ΗΔΥΚΑ κλειδώθηκε προσωρινά.",
                "Ξεκλείδωσέ τον πρώτα από την πύλη της ΗΔΥΚΑ και μετά καταχώρισε τον κωδικό σου στο RxVision.")
    return ("Άλλαξε ο μηνιαίος κωδικός σου στην ΗΔΥΚΑ.",
            "Καταχώρισε τον νέο κωδικό στο RxVision για να ξαναρχίσει ο συγχρονισμός.")


_GATEWAY_PAUSE_PREFIX = "Η πύλη ΗΔΥΚΑ επέστρεψε σελίδα σφάλματος"
_RECHECK_EVERY_MIN = 30


async def _unpause_hdika(db, tenant_id: str, reason: str) -> None:
    """Ίδιο αποτέλεσμα με την καταχώριση νέου κωδικού: ο dispatcher ξαναπαίρνει το φαρμακείο."""
    await db["tenants"].update_one({"_id": tenant_id}, {
        "$set": {"ingestion_config.hdika.auth_paused": False},
        "$unset": {"ingestion_config.hdika.auth_error_at": "", "ingestion_config.hdika.auth_error_msg": "",
                   "ingestion_config.hdika.auth_notify_count": "",
                   "ingestion_config.hdika.auth_notify_last_at": "",
                   "ingestion_config.hdika.auth_recheck_at": "",
                   "ingestion_config.hdika.auth_sms_at": ""}})
    await db["sync_events"].insert_one({"tenant_id": tenant_id, "kind": "hdika_auto_resume",
                                        "reason": reason, "at": datetime.now(tz=timezone.utc)})


@celery_app.task(name="app.workers.ingestion.recheck_gateway_paused")
def recheck_gateway_paused() -> dict:
    """ΔΙΧΤΥ ΑΣΦΑΛΕΙΑΣ (24/10/2026): φαρμακεία που πάγωσαν από ΑΓΝΩΣΤΗ σελίδα σφάλματος της πύλης
    (όχι 401 / login-required / lockout) ξαναδοκιμάζονται με ΜΙΑ σύνδεση ανά 30′.

    ΓΙΑΤΙ: 23/10/2026 18:30 η ΗΔΥΚΑ έπεσε («Third-party server not responding») και 5 από τα 7 ενεργά
    φαρμακεία πάγωσαν σαν να είχε αλλάξει ο κωδικός τους — κανείς δεν θα το διόρθωνε, γιατί δεν
    υπήρχε τίποτα να διορθώσει ο φαρμακοποιός. Η άγνωστη σελίδα παγώνει συντηρητικά (μπορεί να
    είναι κλείδωμα)· εδώ ελέγχουμε αν ήταν τελικά παροδικό.
    Σύνδεση OK → συνέχεια αυτόματα. 401/login → γίνεται κανονική παύση «άλλαξε ο κωδικός» και ΔΕΝ
    ξαναδοκιμάζεται (το πολύ ΜΙΑ αποτυχημένη σύνδεση → κανένας κίνδυνος κλειδώματος)."""
    async def _run() -> dict:
        import asyncio as _aio

        from app.api.v1.routers.ingestion import _effective_hdika_creds
        from app.services.ingestion.hdika_client import HdikaAuthError, HdikaClient
        client, db = _fresh_db()
        out = {"resumed": [], "still_down": [], "auth": []}
        now = datetime.now(tz=timezone.utc)
        try:
            async for t in db["tenants"].find(
                    {"ingestion_config.hdika.auth_paused": True,
                     "ingestion_config.hdika.auth_error_msg": {"$regex": "^" + _GATEWAY_PAUSE_PREFIX}},
                    {"ingestion_config.hdika.auth_recheck_at": 1}):
                tid = str(t["_id"])
                last = (((t.get("ingestion_config") or {}).get("hdika") or {}).get("auth_recheck_at"))
                if last and (now - last.replace(tzinfo=timezone.utc)).total_seconds() < _RECHECK_EVERY_MIN * 60:
                    continue
                creds = dict(await _effective_hdika_creds(tid))

                def _try() -> None:
                    cl = HdikaClient(creds)
                    try:
                        cl.authenticate()
                    finally:
                        cl.close()
                try:
                    await _aio.to_thread(_try)
                except HdikaAuthError as exc:
                    if _GATEWAY_PAUSE_PREFIX in str(exc):          # πάλι άγνωστη σελίδα → ξανά σε 30′
                        await db["tenants"].update_one({"_id": tid}, {"$set": {
                            "ingestion_config.hdika.auth_recheck_at": now}})
                        out["still_down"].append(tid)
                    else:                                          # γνήσιο πρόβλημα κωδικού → κανονική παύση
                        await _pause_hdika_auth(db, tid, str(exc))
                        out["auth"].append(tid)
                    continue
                except Exception:  # noqa: BLE001 — ΗΔΥΚΑ ακόμη κάτω (δίκτυο/5xx) → ξανά σε 30′
                    await db["tenants"].update_one({"_id": tid}, {"$set": {
                        "ingestion_config.hdika.auth_recheck_at": now}})
                    out["still_down"].append(tid)
                    continue
                await _unpause_hdika(db, tid, "gateway_page_recovered")
                out["resumed"].append(tid)
        finally:
            client.close()
        return out
    return _run_async(_run())


@celery_app.task(name="app.workers.ingestion.notify_hdika_auth_paused")
def notify_hdika_auth_paused() -> dict:
    """Ωριαίος παλμός → ΕΝΑ email την ημέρα στον φαρμακοποιό όσο ο συγχρονισμός του είναι παγωμένος.

    ΓΙΑΤΙ ΥΠΑΡΧΕΙ: η in-app μπάρα δεν πιάνει όποιον δεν μπαίνει καθόλου — δύο φαρμακεία έμειναν
    παγωμένα 10 και 14 ημέρες χωρίς να το πάρει είδηση κανείς.

    Κανόνας: μία υπενθύμιση/ημέρα, **το πολύ 5**. Αν δεν το διορθώσει σε 5 ημέρες, σταματάμε — δεν
    έχει νόημα να στέλνουμε άλλο· ο μετρητής μηδενίζει μόλις καταχωρηθεί νέος κωδικός.

    ΜΟΝΟ email (καμία χρέωση), στο email της καρτέλας. Καμία ειδοποίηση προς τον ιδιοκτήτη.
    """
    async def _run() -> dict:
        from app.services import mailer
        client, db = _fresh_db()
        sent = 0
        try:
            now = datetime.now(tz=timezone.utc)
            from app.services.ingestion_gate import _should_stop
            async for t in db["tenants"].find(
                    {"status": {"$in": ["active", "trial"]},
                     "ingestion_config.hdika.auth_paused": True}):
                # Ληγμένη συνδρομή → καμία υπενθύμιση· ο συγχρονισμός είναι ούτως ή άλλως σταματημένος.
                if await _should_stop(db, str(t["_id"])):
                    continue
                h = (t.get("ingestion_config") or {}).get("hdika") or {}
                # Παύση από ΑΓΝΩΣΤΗ σελίδα σφάλματος = μάλλον διακοπή ΗΔΥΚΑ, όχι κωδικός: ΚΑΝΕΝΑ
                # «άλλαξε τον κωδικό σου» (23/10/2026 έφυγαν 3 λανθασμένα email). Το χειρίζεται το
                # `recheck_gateway_paused`· αν αποδειχθεί πρόβλημα κωδικού, γίνεται κανονική παύση.
                if str(h.get("auth_error_msg") or "").startswith(_GATEWAY_PAUSE_PREFIX):
                    continue
                # SMS ΜΙΑ φορά ανά παύση (απόφαση ιδιοκτήτη 24/10/2026), κεντρικός λογαριασμός, χωρίς
                # χρέωση φαρμακείου — ανεξάρτητα από το αν έχει email.
                if not h.get("auth_sms_at"):
                    mobile = await _pharmacy_mobile(db, t)
                    if mobile:
                        try:
                            from app.services import comms
                            from app.services.hdika_password_link import create_link
                            await comms.send_otp_sms(mobile, _auth_pause_sms(
                                h.get("auth_error_msg"), t.get("name") or "", await create_link(str(t["_id"]))))
                            await db["tenants"].update_one({"_id": t["_id"]}, {"$set": {
                                "ingestion_config.hdika.auth_sms_at": now}})
                        except Exception:  # noqa: BLE001 — το SMS δεν σταματά το email
                            pass
                count = int(h.get("auth_notify_count") or 0)
                if count >= _AUTH_NOTIFY_MAX_DAYS:
                    continue                      # σιωπή μετά την 5η ημέρα
                last = h.get("auth_notify_last_at")
                if last and (now - last.replace(tzinfo=timezone.utc)).total_seconds() \
                        < _AUTH_NOTIFY_MIN_GAP_H * 3600:
                    continue                      # έχει ήδη σταλεί σήμερα
                email = _pharmacy_email(t)
                if not email:
                    continue
                cause, action = _auth_pause_copy(h.get("auth_error_msg"))
                day, name = count + 1, t.get("name") or ""
                # Σύνδεσμος «ένα κλικ» (48ω, μίας χρήσης) αντί για «μπες στις Ρυθμίσεις»
                try:
                    from app.services.hdika_password_link import create_link
                    url = await create_link(str(t["_id"]))
                except Exception:  # noqa: BLE001 — χωρίς σύνδεσμο, η σελίδα ρυθμίσεων
                    url = _SETTINGS_URL
                try:
                    await mailer.send_email(
                        email, "RxVision — σταμάτησε ο συγχρονισμός με την ΗΔΥΚΑ",
                        f"<p>Γεια σου,</p><p><b>{cause}</b></p><p>{action}</p>"
                        f'<p><a href="{url}" style="background:#1d4ed8;color:#fff;'
                        f'padding:10px 18px;border-radius:8px;text-decoration:none;display:inline-block">'
                        f"Καταχώριση κωδικού</a></p>"
                        f"<p style='color:#64748b;font-size:13px'>Μέχρι να γίνει αυτό δεν κατεβαίνουν νέες "
                        f"εκτελέσεις συνταγών για το {name}. Σταματήσαμε αυτόματα κάθε προσπάθεια σύνδεσης "
                        f"ώστε να μην κλειδωθεί ο λογαριασμός σου στην ΗΔΥΚΑ.</p>"
                        f"<p style='color:#94a3b8;font-size:12px'>Υπενθύμιση {day} από "
                        f"{_AUTH_NOTIFY_MAX_DAYS} — μετά δεν θα ξαναενοχλήσουμε.</p>")
                    await db["tenants"].update_one({"_id": t["_id"]}, {"$set": {
                        "ingestion_config.hdika.auth_notify_count": day,
                        "ingestion_config.hdika.auth_notify_last_at": now}})
                    sent += 1
                except Exception:  # noqa: BLE001 — μία αποτυχία δεν σταματά τους υπόλοιπους
                    pass
        finally:
            client.close()
        return {"emails": sent}
    return _run_async(_run())


@celery_app.task(name="app.workers.ingestion.remind_monthly_hdika_password")
def remind_monthly_hdika_password() -> int:
    """1η κάθε μήνα: υπενθύμιση ΠΡΙΝ σπάσει ο συγχρονισμός.

    Ο κωδικός ΗΔΥΚΑ αλλάζει μηνιαίως σε ΟΛΟΥΣ — δεν είναι ατύχημα, είναι ραντεβού που το ξέρουμε.
    Η πρόληψη κοστίζει ένα email· η ανίχνευση κοστίζει μέρες χαμένων δεδομένων.
    Δεν στέλνεται σε ήδη παγωμένους (τους καλύπτει το notify_hdika_auth_paused).
    """
    async def _run() -> int:
        from app.services import mailer
        client, db = _fresh_db()
        n = 0
        try:
            from app.services.ingestion_gate import _should_stop
            async for t in db["tenants"].find(
                    {"country": "GR", "status": {"$in": ["active", "trial"]},
                     "credentials_ref.hdika": {"$ne": None},
                     "ingestion_config.hdika.auth_paused": {"$ne": True}}):
                if await _should_stop(db, str(t["_id"])):
                    continue          # ληγμένη συνδρομή → μην του ζητάς νέο μηνιαίο κωδικό
                email = _pharmacy_email(t)
                if not email:
                    continue
                try:
                    await mailer.send_email(
                        email, "RxVision — άλλαξες κωδικό στην ΗΔΥΚΑ αυτόν τον μήνα;",
                        "<p>Γεια σου,</p><p>Αν άλλαξες (ή αλλάξεις) τον μηνιαίο κωδικό σου στην ΗΔΥΚΑ, "
                        "θυμήσου να τον περάσεις και στο RxVision — αλλιώς ο συγχρονισμός των εκτελέσεών "
                        "σου θα σταματήσει.</p>"
                        f'<p><a href="{_SETTINGS_URL}" style="background:#1d4ed8;color:#fff;padding:10px 18px;'
                        'border-radius:8px;text-decoration:none;display:inline-block">Ενημέρωση κωδικού</a></p>'
                        "<p style='color:#64748b;font-size:13px'>Αν δεν άλλαξε τίποτα, αγνόησέ το — "
                        "όλα δουλεύουν κανονικά.</p>")
                    n += 1
                except Exception:  # noqa: BLE001
                    pass
        finally:
            client.close()
        return n
    return _run_async(_run())


#: Από ποιο φαρμακείο διαβάζεται ο ΚΟΙΝΟΣ κατάλογος ΗΔΥΚΑ (πρώτη επιλογή = δοκιμαστικός πελάτης).
_CATALOG_SOURCES = ("T-C838D2E4",)


@celery_app.task(name="app.workers.ingestion.refresh_medicine_catalog")
def refresh_medicine_catalog() -> dict:
    """ΚΑΘΗΜΕΡΙΝΑ: κατάλογος φαρμάκων ΗΔΥΚΑ (Δελτίο Τιμών) → medicine_catalog → τιμές συνταγογραφούμενων
    σε όλες τις αποθήκες. Χρησιμοποιεί τα στοιχεία ΗΔΥΚΑ ενός ενεργού φαρμακείου ΧΩΡΙΣ παύση· λάθος
    κωδικός → παύση εκείνου (ποτέ δεύτερη αποτυχημένη σύνδεση) και δοκιμή στο επόμενο."""
    async def _run() -> dict:
        _, db = _fresh_db()
        from app.api.v1.routers.ingestion import _effective_hdika_creds
        from app.services.ingestion import hdika_catalog
        from app.services.ingestion.hdika_client import HdikaClient
        others = [t["_id"] async for t in db["tenants"].find(
            {"status": "active", "ingestion_config.hdika.auth_paused": {"$ne": True}}, {"_id": 1}).limit(20)]
        tried, last_err = 0, None
        for tid in list(dict.fromkeys([*_CATALOG_SOURCES, *others])):
            if tried >= 3:
                break
            if await _hdika_auth_paused(db, tid):
                continue
            creds = await _effective_hdika_creds(tid)
            if not creds or not creds.get("api_key"):
                continue
            tried += 1
            client = HdikaClient(dict(creds, throttle=0.05))
            try:
                total = await hdika_catalog.refresh_catalog(db, client)
            except HdikaAuthError as e:
                await _pause_hdika_auth(db, tid, str(e))
                last_err = f"{tid}: λάθος/ληγμένος κωδικός ΗΔΥΚΑ"
                continue
            except Exception as e:  # noqa: BLE001
                last_err = f"{tid}: {type(e).__name__}: {e}"
                continue
            finally:
                client.close()
            if total < hdika_catalog._MIN_EXPECTED:
                last_err = f"{tid}: ήρθαν μόνο {total} φάρμακα (αναμένονται ~14.000)"
                continue
            changed = await hdika_catalog.apply_rx_prices(db)
            await hdika_catalog.record_catalog_health(db, ok=True, total=total, changed=changed,
                                                      source_tenant=tid)
            return {"ok": True, "source": tid, "medicines": total, "rx_prices_changed": changed}
        await hdika_catalog.record_catalog_health(db, ok=False, error=last_err or "κανένα φαρμακείο με ενεργή σύνδεση ΗΔΥΚΑ")
        return {"ok": False, "error": last_err}
    return _run_async(_run())
