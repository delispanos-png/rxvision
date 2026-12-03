"""Ingestion persist engine — source-agnostic core (INGESTION.md).

Takes canonical executions and: anonymises the patient, resolves/creates doctor,
fund and product references, deduplicates by natural key + content hash, upserts the
execution and its items, runs post-processing (counters, future prescriptions), and
records a sync_jobs row with stats. Tenant-scoped on every operation.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from pymongo import ReturnDocument

from app.core.db import shared_db
from app.services import dispensed
from app.services.repeat_windows import next_repeat_open
from app.services.ingestion.canonical import CanonicalExecution, CanonicalItem
from app.services.ingestion.validate import validate_execution
from app.services.vault_service import vault
from app.services import vat
from app.services.wholesale import catalog_wholesale, estimate_wholesale, load_bands
from app.utils.anonymization import age_group, pseudonymize

_REPEAT_INTERVAL_DAYS = 30
log = logging.getLogger(__name__)

# Εξαρτώμενα μιας καρτέλας ασθενή. RELATIONS = κάτι που έκανε ο ίδιος ο άνθρωπος με το φαρμακείο
# (αν υπάρχει, η καρτέλα ΔΕΝ είναι ορφανή). OWNED = ό,τι έφτιαξε το σύστημα/ο φαρμακοποιός πάνω στην
# καρτέλα — φεύγει μαζί της. Νέα συλλογή με `patient_ref` → πρόσθεσέ τη σε μία από τις δύο.
_PATIENT_RELATIONS = (
    "patient_links", "orders_delivery", "order_subscriptions", "appointments",
    "availability_requests", "rx_requests", "renewal_intents", "loyalty_members",
    "loyalty_ledger", "loyalty_events", "advance_dispensings", "med_intake_log", "patient_measurements",
    "calendar_feeds", "sent_messages")
_PATIENT_OWNED = (
    "future_prescriptions", "med_reminders", "med_settings", "med_plans", "patient_notes",
    "patient_ai_advice", "coach_findings", "coach_recoveries", "patient_nutrition_plans")


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


# Bump όταν αλλάζει η ΔΟΜΗ των αποθηκευμένων items/details (όχι μόνο οι τιμές) ώστε ένα
# re-ingest να ΞΑΝΑΓΡΑΨΕΙ τα items αντί να κάνει skip-by-hash. v2: per-τεμάχιο coupons.
_PARSE_VERSION = "v7-galenic"


def _content_hash(ex: CanonicalExecution, amount_total: int, claimed: int,
                  coupons_stale: bool = False) -> str:
    parts = [_PARSE_VERSION, ex.source, ex.external_id, ex.executed_at.isoformat(),
             str(amount_total), str(claimed), str(ex.repeat_current), str(ex.repeat_total),
             ",".join(sorted(ex.icd10)),
             ";".join(sorted(f"{i.barcode}:{i.quantity}:{i.retail_price}" for i in ex.items))]
    # Στιγμιότυπο ΠΡΙΝ η ΗΔΥΚΑ κρεμάσει το κουπόνι αυτής της φάσης (coupon_refresh.stale_phase): άλλο
    # hash, ώστε η επόμενη άντληση με το κουπόνι να ΞΑΝΑΓΡΑΨΕΙ την εγγραφή αντί για «duplicate».
    # Μόνο ως προσθήκη → τα hashes των υγιών εγγραφών μένουν ίδια (καμία μαζική επανεγγραφή).
    if coupons_stale:
        parts.append("coupons-stale")
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


class IngestionEngine:
    def __init__(self, tenant_id: str, db=None) -> None:
        # db is injectable so Celery workers can pass a client bound to their own
        # event loop (Motor clients are loop-bound). Defaults to the shared client.
        self.tenant_id = tenant_id
        self.db = db if db is not None else shared_db()
        self.pepper = vault.tenant_pepper(tenant_id)
        self._bands: list[list[float]] | None = None   # κλιμακωτή διατίμηση (platform-global, lazy)
        # caches εντός ΕΝΟΣ sync: ίδιος γιατρός/ταμείο επαναλαμβάνεται σε δεκάδες συνταγές —
        # resolve μία φορά αντί για ένα find_one_and_update ανά εκτέλεση (μείωση DB round-trips).
        self._doctor_cache: dict = {}
        self._fund_cache: dict = {}
        self._flu_eof_set: set | None = None    # eofCodes αντιγριπικών (lazy, ανά sync)
        self._catalog_retail_cache: dict = {}   # barcode/eofCode → ρυθμιζόμενη λιανική (Δελτίο Τιμών)
        self._ownership: Any = None             # HdikaOwnership (lazy, ανά sync) — βλ. _persist

    async def ingest(self, *, source: str, job_type: str,
                     records: Iterable[CanonicalExecution],
                     window: tuple | None = None, task_id: str | None = None) -> dict:
        stats = {"fetched": 0, "inserted": 0, "updated": 0, "duplicates": 0, "invalid": 0,
                 "cross_tenant_skip": 0}
        errors: list[dict] = []
        job_id = ObjectId()
        # window = (start, end) date range being ingested → enables a real % progress bar
        span = None
        if window and window[0] and window[1]:
            span = abs((window[1] - window[0]).total_seconds()) or None
        first_cursor: object = None
        far = 0.0
        cancelled = False
        await self.db["sync_jobs"].insert_one({
            "_id": job_id, "tenant_id": self.tenant_id, "source": source, "type": job_type,
            "status": "running", "cursor": {}, "stats": stats, "attempts": 1,
            "progress": 0.0, "cursor_date": None, "task_id": task_id,
            "window": ({"start": window[0], "end": window[1]} if window else None),
            "error": None, "started_at": _now(), "updated_at": _now(), "finished_at": None,
        })

        # ΚΡΙΣΙΜΟ: η άντληση (authenticate/paging/GDPR-guard pharmacy_id) γίνεται ΤΕΜΠΕΛΙΚΑ καθώς
        # καταναλώνεται ο generator ΕΔΩ. Αν σκάσει (λάθος κωδικός → HdikaAuthError, ή δεν βρέθηκε
        # pharmacy_id → PermissionError), ΠΡΕΠΕΙ να μαρκάρουμε το job «failed» με το ΠΡΑΓΜΑΤΙΚΟ μήνυμα
        # (όχι να το αφήσουμε «running» να το σκοτώσει ο watchdog ως «stalled» — ο πελάτης δεν μαθαίνει
        # ποτέ γιατί). Μετά ξανα-πετάμε ώστε ο caller (task) να βάλει auth_paused/banner όπου χρειάζεται.
        try:
            for ex in records:
                stats["fetched"] += 1
                verrs = validate_execution(ex)
                if verrs:
                    stats["invalid"] += 1
                    errors.append({"external_id": ex.external_id, "errors": verrs})
                    continue
                try:
                    outcome = await self._persist(ex, job_id)
                    stats[outcome] += 1
                except Exception as exc:  # noqa: BLE001
                    stats["invalid"] += 1
                    errors.append({"external_id": ex.external_id, "errors": [f"persist: {exc}"]})
                # live progress so the UI can show a REAL % progress bar while it runs
                if first_cursor is None and getattr(ex, "executed_at", None):
                    first_cursor = ex.executed_at
                if stats["fetched"] % 20 == 0:
                    upd = {"stats": stats, "updated_at": _now()}  # heartbeat → detect orphans
                    cur = getattr(ex, "executed_at", None)
                    if cur is not None:
                        upd["cursor_date"] = cur
                        if span and first_cursor is not None:
                            # ΜΟΝΟ προς τα εμπρός: η ΗΔΥΚΑ δίνει έναν ολόκληρο μήνα με τη σειρά που θέλει,
                            # οπότε το executed_at της τελευταίας εγγραφής πάει μπρος-πίσω → η μπάρα
                            # «έπεφτε» (7%→5%) και έμοιαζε κολλημένη. Κρατάμε την πιο μακρινή απόσταση.
                            far = max(far, abs((cur - first_cursor).total_seconds()))
                            upd["progress"] = min(1.0, far / span)
                    await self.db["sync_jobs"].update_one({"_id": job_id}, {"$set": upd})
                    # cooperative stop: the API sets cancel_requested on this running job
                    j = await self.db["sync_jobs"].find_one({"_id": job_id}, {"cancel_requested": 1})
                    if j and j.get("cancel_requested"):
                        cancelled = True
                        break
        except Exception as exc:  # noqa: BLE001 — άντληση απέτυχε → κλείσε το job ΚΑΘΑΡΑ με το μήνυμα
            await self.db["sync_jobs"].update_one({"_id": job_id}, {"$set": {
                "status": "failed", "error": str(exc)[:500], "stats": stats,
                "updated_at": _now(), "finished_at": _now()}})
            raise

        # Keep products' catalog-derived fields fresh after any ingest that created/updated products
        # (atc/category/substance/πλήρες όνομα). Χωρίς αυτό, μετά από backfill τα products έχουν κενό
        # atc → ο Σύμβουλος Διατροφής / ATC analytics δεν βρίσκουν τίποτα. Best-effort, ποτέ δεν ρίχνει
        # το job. (Idempotent· τρέχει μόνο όταν μπήκαν/άλλαξαν είδη.)
        if not cancelled and (stats.get("inserted") or stats.get("updated")):
            try:
                from app.services.ingestion.hdika_catalog import enrich_product_categories
                await enrich_product_categories(self.db)
            except Exception:  # noqa: BLE001
                pass

        # Νέες συνταγές → ξαναγράψε έτοιμα τα Patient Intelligence (≤1/30′ ανά φαρμακείο),
        # ώστε το Dashboard/Segments/Σήμερα να ανοίγουν αμέσως. Best-effort.
        if not cancelled and (stats.get("inserted") or stats.get("updated")):
            from app.workers.intelligence_warm import schedule_after_ingest
            await schedule_after_ingest(self.tenant_id)

        status = "cancelled" if cancelled else ("success" if not errors else "partial")
        final = {"status": status, "stats": stats, "errors": errors[:200], "finished_at": _now()}
        if not cancelled:
            final["progress"] = 1.0
        await self.db["sync_jobs"].update_one({"_id": job_id}, {"$set": final})
        job = await self.db["sync_jobs"].find_one({"_id": job_id})
        job["_id"] = str(job["_id"])
        return job

    # ── per-record persist ─────────────────────────────────
    async def _note_foreign(self, ex: CanonicalExecution, holder: str, job_id: ObjectId,
                            owns: bool | None) -> None:
        """Η ΗΔΥΚΑ μάς έδωσε εκτέλεση που ανήκει σε άλλο φαρμακείο — ΔΕΝ την αγγίζουμε, την
        καταγράφουμε (μία γραμμή ανά άντληση & κάτοχο, με μετρητή) για να φαίνεται στο adminpanel."""
        await self.db["ingestion_alerts"].update_one(
            {"kind": "foreign_execution_ignored", "job_id": job_id, "holder": holder},
            {"$inc": {"count": 1},
             "$set": {"tenant_id": self.tenant_id, "last_external_id": ex.external_id,
                      "verified": owns is True, "at": _now()}},
            upsert=True)

    async def _release_cross_tenant_clash(self, ex: CanonicalExecution, other_tenant: str,
                                          job_id: ObjectId) -> None:
        """Το `ex` ανήκει σε ΕΜΑΣ (scoped feed) αλλά υπάρχει αντίγραφο-διαρροή στον `other_tenant`.
        Το αφαιρούμε ΟΡΙΣΤΙΚΑ από εκεί (με backup) + καθαρίζουμε ορφανό ασθενή (raw ΑΜΚΑ = GDPR) &
        γιατρό. Μετά ο caller συνεχίζει να το γράψει στο δικό μας tenant."""
        db = self.db
        victim = await db["prescription_executions"].find_one(
            {"source": ex.source, "external_id": ex.external_id, "tenant_id": other_tenant})
        if not victim:
            return
        vid = victim["_id"]
        items = await db["prescription_items"].find(
            {"tenant_id": other_tenant, "execution_id": vid}).to_list(None)
        pref = victim.get("patient_ref")
        did = victim.get("doctor_id")
        # ορφανός; = καμία ΑΛΛΗ εκτέλεση του other_tenant δεν τον χρησιμοποιεί (αφού βγει αυτή)
        patient_orphan = bool(pref) and await db["prescription_executions"].count_documents(
            {"tenant_id": other_tenant, "patient_ref": pref, "_id": {"$ne": vid}}) == 0
        # …και ΔΕΝ έχει σχέση που ξεκίνησε ο ίδιος ο άνθρωπος με εκείνο το φαρμακείο (πύλη, παραγγελία,
        # ραντεβού, πιστότητα). Τότε είναι πραγματικός πελάτης του — φεύγει μόνο η εκτέλεση-διαρροή.
        if patient_orphan:
            for c in _PATIENT_RELATIONS:
                if await db[c].find_one({"tenant_id": other_tenant, "patient_ref": pref}, {"_id": 1}):
                    patient_orphan = False
                    break
        doctor_orphan = bool(did) and await db["prescription_executions"].count_documents(
            {"tenant_id": other_tenant, "doctor_id": did, "_id": {"$ne": vid}}) == 0
        pdoc = await db["patients_anonymized"].find_one({"_id": pref}) if patient_orphan else None
        ddoc = await db["doctors"].find_one({"_id": did}) if doctor_orphan else None
        owned: dict = {}
        if patient_orphan:
            contact = await db["patient_contacts"].find_one({"_id": pref, "tenant_id": other_tenant})
            if contact:
                owned["patient_contacts"] = [contact]
            for c in _PATIENT_OWNED:
                docs = await db[c].find({"tenant_id": other_tenant, "patient_ref": pref}).to_list(None)
                if docs:
                    owned[c] = docs
        # BACKUP (αναστρέψιμο) πριν οτιδήποτε σβηστεί
        await db["cleanup_backups"].insert_one({
            "reason": "cross_tenant_transfer", "at": _now(), "job_id": job_id,
            "source": ex.source, "external_id": ex.external_id,
            "from_tenant": other_tenant, "to_tenant": self.tenant_id,
            "execution": victim, "items": items, "patient": pdoc, "doctor": ddoc,
            "patient_owned": owned})
        # ΔΙΑΓΡΑΦΗ από τον λάθος tenant
        await db["prescription_items"].delete_many({"tenant_id": other_tenant, "execution_id": vid})
        # η πρόβλεψη επόμενης εκτέλεσης φεύγει ΜΑΖΙ της — αλλιώς μένει «φάντασμα» στον λάθος tenant
        # (10.049 τέτοια βρέθηκαν στις 28/09/2026). Ο δικός μας _persist τη δημιουργεί ξανά εδώ.
        await db["future_prescriptions"].delete_many(
            {"tenant_id": other_tenant, "source_execution_id": vid})
        await db["prescription_executions"].delete_one({"_id": vid})
        if patient_orphan:               # GDPR: φεύγει το raw ΑΜΚΑ από το λάθος φαρμακείο
            await db["patients_anonymized"].delete_one({"_id": pref})
            # ό,τι κρεμόταν από την καρτέλα (επαφές = raw τηλέφωνο/email, σημειώσεις, υπενθυμίσεις…)
            # φεύγει μαζί της· πριν έμενε πίσω ορφανό (58 επαφές βρέθηκαν στις 28/09/2026)
            for c, docs in owned.items():
                await db[c].delete_many({"_id": {"$in": [d["_id"] for d in docs]}})
        if doctor_orphan:
            await db["doctors"].delete_one({"_id": did})
        # καθάρισε τυχόν παλιό block alert & γράψε ίχνος μεταφοράς (audit)
        await db["ingestion_alerts"].delete_many(
            {"kind": "cross_tenant_barcode", "external_id": ex.external_id})
        await db["ingestion_alerts"].insert_one({
            "kind": "cross_tenant_transferred", "external_id": ex.external_id, "source": ex.source,
            "from_tenant": other_tenant, "to_tenant": self.tenant_id, "job_id": job_id,
            "patient_removed": patient_orphan, "doctor_removed": doctor_orphan, "at": _now()})
        log.warning("cross_tenant_transfer external_id=%s from=%s to=%s (patient_orphan=%s)",
                    ex.external_id, other_tenant, self.tenant_id, patient_orphan)

    # ── αλυσίδα επαναλήψεων: η εκτέλεση της θέσης n «κλείνει» τις προβλέψεις των θέσεων < n ──────
    # Πριν (έως 29/09/2026) η πρόβλεψη που γεννούσε η θέση 1/3 έμενε «αναμένεται» ΓΙΑ ΠΑΝΤΑ, ακόμη κι
    # όταν ο πελάτης εκτελούσε κανονικά την 2/3. Ο Σύμβουλος τον έβγαζε «σταμάτησε να έρχεται»:
    # μετρημένο σε ένα φαρμακείο, 326 από 379 τέτοιους πελάτες είχαν έρθει κανονικά.
    def _rx_siblings_q(self, ex: CanonicalExecution) -> dict:
        import re
        bc = (ex.external_id or "").split(":")[0]
        return {"tenant_id": self.tenant_id, "source": ex.source,
                "external_id": {"$regex": "^" + re.escape(bc) + ":"}}

    async def _newer_record_of_same_rx(self, ex: CanonicalExecution) -> bool:
        """Υπάρχει ΝΕΟΤΕΡΗ εγγραφή της ίδιας συνταγής (ίδιο barcode, άλλο `:N`);"""
        return bool(await self.db["prescription_executions"].find_one(  # tenant-ok: _rx_siblings_q έχει tenant_id
            {**self._rx_siblings_q(ex), "external_id": {**self._rx_siblings_q(ex)["external_id"],
                                                         "$ne": ex.external_id},
             "executed_at": {"$gt": ex.executed_at}}, {"_id": 1}))

    async def _retire_sibling_predictions(self, ex: CanonicalExecution, exec_id: ObjectId) -> None:
        """Οι παλαιότερες εγγραφές της ίδιας συνταγής δεν κρατούν δική τους πρόβλεψη."""
        sib = [d["_id"] async for d in self.db["prescription_executions"].find(
            {**self._rx_siblings_q(ex)}, {"_id": 1}) if d["_id"] != exec_id]
        if sib:
            await self.db["future_prescriptions"].update_many(
                {"tenant_id": self.tenant_id, "source_execution_id": {"$in": sib},
                 "status": "pending"},
                {"$set": {"status": "superseded", "superseded_by": exec_id}})

    async def _later_in_chain(self, ex: CanonicalExecution) -> dict | None:
        if not ex.repeat_root:
            return None
        return await self.db["prescription_executions"].find_one(
            {"tenant_id": self.tenant_id, "repeat_root": ex.repeat_root,
             "repeat_current": {"$gt": ex.repeat_current}, "status": {"$ne": "cancelled"}},
            {"_id": 1, "executed_at": 1}, sort=[("executed_at", 1)])

    async def _fulfil_earlier_in_chain(self, ex: CanonicalExecution, exec_id: ObjectId) -> None:
        if not ex.repeat_root or ex.repeat_current <= 1:
            return
        prior = [d["_id"] async for d in self.db["prescription_executions"].find(
            {"tenant_id": self.tenant_id, "repeat_root": ex.repeat_root,
             "repeat_current": {"$lt": ex.repeat_current}}, {"_id": 1})]
        if prior:
            await self.db["future_prescriptions"].update_many(
                {"tenant_id": self.tenant_id, "source_execution_id": {"$in": prior},
                 "status": "pending"},
                {"$set": {"status": "fulfilled", "fulfilled_by": exec_id,
                          "fulfilled_at": ex.executed_at}})

    async def _persist(self, ex: CanonicalExecution, job_id: ObjectId) -> str:
        # ── ΦΡΟΥΡΟΣ cross-tenant → AUTO-TRANSFER στον αυθεντικό ιδιοκτήτη ───────────────────────
        # Μια συνταγή/εκτέλεση (external_id = barcode:execNo) συμβαίνει σε ΕΝΑ φαρμακείο. Αν υπάρχει
        # ήδη σε ΑΛΛΟΝ tenant → διασταυρούμενη μόλυνση. ΑΥΘΕΝΤΙΚΟΣ ΙΔΙΟΚΤΗΤΗΣ = ΕΜΕΙΣ: το
        # `iter_executions` ΑΡΝΕΙΤΑΙ να τρέξει χωρίς pharmacy_id (hdika_client ~γρ.514) → το ΗΔΥΚΑ feed
        # μας είναι scoped στο δικό μας pharmacyId, άρα μας επέστρεψε ΑΥΤΗ την εκτέλεση = είναι δική μας.
        # Το αντίγραφο στον άλλο tenant είναι ΔΙΑΡΡΟΗ (κρατά raw ΑΜΚΑ ασθενή = GDPR). Παλιά το μπλοκάραμε
        # ΜΟΝΙΜΑ (first-come-wins) → ο σωστός ιδιοκτήτης το έχανε για πάντα & η διαρροή έμενε. Τώρα:
        # ΑΦΑΙΡΟΥΜΕ το αντίγραφο-διαρροή (backup + καθαρισμός ορφανών ασθενή/γιατρού) και ΣΥΝΕΧΙΖΟΥΜΕ
        # να γράψουμε ΕΔΩ με τη ΣΩΣΤΗ ψευδωνυμοποίηση (pepper) του δικού μας φαρμακείου.
        clash = await self.db["prescription_executions"].find_one(
            {"source": ex.source, "external_id": ex.external_id,
             "tenant_id": {"$ne": self.tenant_id}}, {"tenant_id": 1})
        if clash:
            # Πριν πάρουμε εκτέλεση από άλλο φαρμακείο, ρωτάμε το feed ΤΟΥ ΚΑΤΟΧΟΥ (ownership.py): σε
            # ημέρες που η ΗΔΥΚΑ αγνοεί το pharmacyId, μας δίνει ξένες εκτελέσεις — και η τυφλή
            # μεταφορά έφτιαχνε ~20.000 μεταφορές πινγκ-πονγκ (έως 29/09/2026).
            if ex.source == "HDIKA":
                if self._ownership is None:
                    from app.services.ingestion.ownership import HdikaOwnership
                    self._ownership = HdikaOwnership(self.db)
                owns = await self._ownership.holder_owns(clash["tenant_id"], ex.external_id,
                                                         ex.executed_at)
                if owns is not False:
                    await self._note_foreign(ex, clash["tenant_id"], job_id, owns)
                    return "cross_tenant_skip"
            await self._release_cross_tenant_clash(ex, clash["tenant_id"], job_id)
        patient_ref = await self._resolve_patient(ex)
        doctor_id = await self._resolve_doctor(ex)
        fund_id = await self._resolve_fund(ex)

        item_docs, amount_total, wholesale_cost = await self._resolve_items(ex)
        if ex.amount_total:                       # source-authoritative retail (ΗΔΥΚΑ) → exact totals
            # Κλιμάκωσε το χονδρικό στο ίδιο authoritative σύνολο ώστε ο λόγος χονδρ./λιαν. να
            # μένει σταθερός — αλλιώς (διπλός πολλαπλασιασμός qty) το μεικτό κέρδος βγαίνει αρνητικό.
            if amount_total > 0:
                wholesale_cost = round(wholesale_cost * ex.amount_total / amount_total)
            amount_total = ex.amount_total
        patient_share = ex.patient_share or 0
        amount_claimed = amount_total - patient_share
        from app.services.ingestion.coupon_refresh import stale_phase
        coupons_stale = stale_phase([(i.details or {}).get("coupons") for i in ex.items],
                                    dispensed.record_no(ex.external_id))
        chash = _content_hash(ex, amount_total, amount_claimed, coupons_stale)

        nat_key = {"tenant_id": self.tenant_id, "source": ex.source, "external_id": ex.external_id}
        existing = await self.db["prescription_executions"].find_one(nat_key, {"hash": 1})  # tenant-ok: nat_key carries tenant_id
        if existing and existing.get("hash") == chash:
            return "duplicates"

        # «Επόμενη εκτέλεση» ΜΟΝΟ για γνήσια επαναλαμβανόμενη συνταγή (CDA 1.1.4 = 3/4/5/6 →
        # repeat_total>1, με σειρά < σύνολο). Μια ΑΠΛΗ συνταγή (1.1.4=1, rt=1) — ακόμη κι αν είναι
        # μηνιαία/δίμηνη (η μία εκτέλεση καλύπτει 1-2 μήνες) ΔΕΝ ξανανοίγει· δεν μπαίνει στην
        # πρόβλεψη. (Το παλιό valid_until heuristic φαβρικάριζε phantom επαναλήψεις για απλές.)
        next_open = None
        if ex.repeat_current < ex.repeat_total:           # ΗΔΥΚΑ: υπάρχουν κι άλλες εκτελέσεις
            det = ex.details or {}
            # Πραγματική περίοδος επανάληψης: CDA 1.1.4.4 (30/28/60 ημ.)· αλλιώς μηνιαία/δίμηνη
            # (interval_months·30)· αλλιώς 30.
            period = det.get("repeat_period_days") or ((det.get("interval_months") or 1) * 30)
            next_open = next_repeat_open(ex.valid_from, ex.executed_at, ex.repeat_current, int(period))

        doc = {
            **nat_key, "pharmacy_id": None, "executed_at": ex.executed_at,
            "fund_id": fund_id, "doctor_id": doctor_id, "patient_ref": patient_ref,
            "repeat_current": ex.repeat_current, "repeat_total": ex.repeat_total,
            "repeat_root": ex.repeat_root, "valid_from": ex.valid_from, "valid_until": ex.valid_until,
            "icd10": ex.icd10, "amount_total": amount_total, "amount_claimed": amount_claimed,
            "patient_share": patient_share, "wholesale_cost": wholesale_cost,
            "status": ("partial" if any(not i.is_executed for i in ex.items) else "executed"),
            "has_unexecuted_substances": any(not i.is_executed for i in ex.items),
            "next_open_date": next_open, "hash": chash, "ingested_at": _now(),
            # η νυχτερινή refresh_stale_coupons ξαναδιαβάζει το CDA όσων λείπει το κουπόνι της φάσης
            "coupons_stale": coupons_stale,
            "sync_job_id": job_id, "details": ex.details or {},
        }
        # Content άλλαξε (περάσαμε το hash-equal early-return) → οι τιμές CDA ξαναγράφονται. ΚΑΘΑΡΙΣΕ
        # τα audit flags ώστε ο amount_audit να ΞΑΝΑ-επαληθεύσει vs έντυπο ΕΟΠΥΥ — αλλιώς ένα re-parse
        # «θάβει» τη διόρθωση εντύπου (patient_share γυρίζει σε ingestion) και δεν ξαναελέγχεται ποτέ.
        res = await self.db["prescription_executions"].find_one_and_update(  # tenant-ok: nat_key carries tenant_id
            nat_key, {"$set": doc, "$unset": {"amount_audited_at": "", "amount_audit_fails": ""}},
            upsert=True, return_document=ReturnDocument.AFTER)
        exec_id = res["_id"]
        is_new = existing is None

        # replace items (idempotent)
        await self.db["prescription_items"].delete_many(
            {"tenant_id": self.tenant_id, "execution_id": exec_id})
        for it_doc in item_docs:
            it_doc.update({"tenant_id": self.tenant_id, "execution_id": exec_id,
                           "executed_at": ex.executed_at})
        if item_docs:
            await self.db["prescription_items"].insert_many(item_docs)  # tenant-ok: item_docs carry tenant_id

        # ΚΥΥΑΠ: η κάλυψη είναι ΑΝΑ ΣΥΝΤΑΓΗ και γράφεται σε κάθε φάση. Ξαναμοίρασέ τη σε ΟΛΕΣ τις
        # εκτελέσεις της — όταν έρθει η φάση 2, το μερίδιο της φάσης 1 μικραίνει.
        if (ex.details or {}).get("kyyap_covered"):
            from app.services.ingestion.kyyap_split import resync_visit
            await resync_visit(self.db, self.tenant_id, ex.external_id)

        await self._maybe_record_flu_vaccine(ex, patient_ref, doc["status"])
        await self._post_process(ex, exec_id, patient_ref, amount_total, next_open,
                                 item_docs, count_patient=is_new)
        return "inserted" if is_new else "updated"

    async def _flu_eofs(self) -> set:
        """eofCodes που είναι αντιγριπικά εμβόλια (ΗΔΥΚΑ isFluantiviral). Lazy + cached ανά sync."""
        if self._flu_eof_set is None:
            self._flu_eof_set = {str(d["_id"]) async for d in
                                 self.db["medicine_catalog"].find({"flu_vaccine": True}, {"_id": 1})}
        return self._flu_eof_set

    async def _maybe_record_flu_vaccine(self, ex: CanonicalExecution, patient_ref, status: str) -> None:
        """Αν η συνταγή περιέχει αντιγριπικό εμβόλιο (συνταγογραφημένο από γιατρό), την προσθέτουμε
        ΚΑΙ στο κύκλωμα εμβολιασμών (collection `vaccinations`, source=PRESCRIPTION) — μένει κανονικά
        και στις συνταγές. Έτσι ο ασθενής μετράει ως εμβολιασμένος και από αυτή την πηγή."""
        flu = await self._flu_eofs()
        if not flu:
            return
        hit = next((it for it in ex.items if str((it.details or {}).get("eof_code") or "") in flu), None)
        if hit is None:
            return
        bc = str(ex.external_id).split(":")[0]
        amka = ex.patient.national_id if (ex.patient.national_id or "").isdigit() else None
        ag = age_group(ex.patient.birth_year, today=_now().date()) if ex.patient.birth_year else None
        # ΠΡΟΣΟΧΗ: το `vaccinations.patient_ref` είναι το **pseudo_id (string)** — έτσι το διαβάζει
        # το targeting engine (vaccination_campaigns._vaccinated_map → pid = patients.pseudo_id).
        # Γράφοντας εδώ ObjectId, 1.125 εμβολιασμένοι ασθενείς εμφανίζονταν ως «εκκρεμείς» και
        # λάμβαναν υπενθύμιση για εμβόλιο που είχαν ήδη κάνει (fix 16/09/2026).
        pdoc = await self.db["patients_anonymized"].find_one(
            {"tenant_id": self.tenant_id, "_id": patient_ref}, {"pseudo_id": 1})
        pseudo = (pdoc or {}).get("pseudo_id")
        if not pseudo:
            return
        await self.db["vaccinations"].update_one(  # tenant-ok: tenant_id in key
            {"tenant_id": self.tenant_id, "source": "PRESCRIPTION", "external_id": "rx:" + bc},
            {"$set": {"tenant_id": self.tenant_id, "source": "PRESCRIPTION", "external_id": "rx:" + bc,
                      "barcode": bc,
                      "executed_at": ex.executed_at, "cancelled": status == "cancelled",
                      "vaccine_name": hit.name, "vaccine_type": "influenza",
                      "patient_ref": pseudo, "patient_name": ex.patient.full_name, "amka": amka,
                      "patient_age_group": ag, "from_prescription": True, "updated_at": _now()}},
            upsert=True)

    # ── reference resolution (upserts) ─────────────────────
    async def _resolve_patient(self, ex: CanonicalExecution) -> ObjectId:
        pseudo = pseudonymize(ex.patient.national_id, tenant_pepper=self.pepper)
        ag = age_group(ex.patient.birth_year, today=_now().date()) if ex.patient.birth_year else "unknown"
        set_fields = {"sex": ex.patient.sex, "age_group": ag,
                      "residence_area": ex.patient.area,
                      "birth_year": ex.patient.birth_year}
        # The pharmacy is the data controller of its own patients → store identifiers so
        # the (authorised) pharmacist can see who they are. Tenant-isolated.
        if ex.patient.full_name:
            set_fields["full_name"] = ex.patient.full_name
        if ex.patient.national_id and ex.patient.national_id.isdigit():
            set_fields["amka"] = ex.patient.national_id
        # first_seen_at = EARLIEST execution date, last_seen_at = LATEST — via $min/$max so they stay
        # correct regardless of INGESTION ORDER (e.g. May-2026 downloaded before a Jan-2025 backfill).
        res = await self.db["patients_anonymized"].find_one_and_update(
            {"tenant_id": self.tenant_id, "pseudo_id": pseudo},
            {"$set": set_fields,
             "$min": {"first_seen_at": ex.executed_at},
             "$max": {"last_seen_at": ex.executed_at},
             "$setOnInsert": {"tenant_id": self.tenant_id, "pseudo_id": pseudo,
                              "rx_count": 0, "rx_value_total": 0,
                              "lifecycle": "new", "created_at": _now()}},
            upsert=True, return_document=ReturnDocument.AFTER)
        return res["_id"]

    async def _resolve_doctor(self, ex: CanonicalExecution) -> ObjectId:
        cached = self._doctor_cache.get(ex.doctor.full_name)
        if cached is not None:               # ίδιος γιατρός σε αυτό το sync → χωρίς νέο DB round-trip
            return cached
        set_fields: dict = {"specialty": ex.doctor.specialty}
        if ex.doctor.phone:                      # ΗΔΥΚΑ τηλέφωνο/email γιατρού (μη κενά μόνο)
            set_fields["phone"] = ex.doctor.phone
        if ex.doctor.email:
            set_fields["email"] = ex.doctor.email
        res = await self.db["doctors"].find_one_and_update(
            {"tenant_id": self.tenant_id, "full_name": ex.doctor.full_name},
            {"$set": set_fields,
             "$setOnInsert": {"tenant_id": self.tenant_id, "full_name": ex.doctor.full_name,
                              "first_seen_at": ex.executed_at, "created_at": _now()}},
            upsert=True, return_document=ReturnDocument.AFTER)
        self._doctor_cache[ex.doctor.full_name] = res["_id"]
        return res["_id"]

    async def _resolve_fund(self, ex: CanonicalExecution) -> ObjectId:
        cached = self._fund_cache.get(ex.fund.code)
        if cached is not None:
            return cached
        res = await self.db["insurance_funds"].find_one_and_update(
            {"tenant_id": self.tenant_id, "code": ex.fund.code},
            {"$set": {"name": ex.fund.name or ex.fund.code},
             "$setOnInsert": {"tenant_id": self.tenant_id, "code": ex.fund.code,
                              "created_at": _now()}},
            upsert=True, return_document=ReturnDocument.AFTER)
        self._fund_cache[ex.fund.code] = res["_id"]
        return res["_id"]

    async def _effective_wholesale(self, it: CanonicalItem) -> tuple[int, str]:
        """Resolve an item's wholesale cost in cents (+ its source), so profitability is
        never computed against a 0 cost (which made gross_profit == amount_claimed for
        live ΗΔΥΚΑ — T-06). Priority:
          1. value from the source feed (ΓΕΣΥ / synthetic / PharmacyOne),
          2. a known *real* price already in product masterdata,
          3. an estimate from retail via WHOLESALE_FALLBACK_MARGIN_PCT (flagged 'estimated').
        """
        if it.wholesale_price > 0:
            return it.wholesale_price, "source"
        if it.barcode:
            prod = await self.db["products"].find_one(
                {"tenant_id": self.tenant_id, "barcode": it.barcode},
                {"wholesale_price": 1, "wholesale_source": 1})
            known = (prod or {}).get("wholesale_price", 0) or 0
            # Only trust a previously-stored price if it was real, not itself an estimate.
            if known > 0 and (prod or {}).get("wholesale_source") != "estimated":
                return known, "masterdata"
        # Γαληνικά/μαγιστρικά σκευάσματα: δεν ισχύει η κανονική διατίμηση & δεν έχουμε χονδρική →
        # Ν/Α (εξαιρούνται τελείως από κόστος/κέρδος αντί να φαβρικάρουμε νούμερο).
        if (it.details or {}).get("galenic"):
            return 0, "unavailable"
        # ΕΠΙΣΗΜΗ χονδρική του Δελτίου Τιμών (κατάλογος ΗΔΥΚΑ) — πραγματική, όχι εκτίμηση
        if it.barcode:
            cw = (await catalog_wholesale(self.db, [it.barcode])).get(it.barcode)
            if cw:
                return cw, "catalog"
        # Εκτίμηση από την κλιμακωτή διατίμηση — ΕΝΑΣ τύπος με τον επανυπολογισμό (services/wholesale.py)
        if it.retail_price > 0:
            if self._bands is None:
                self._bands = await load_bands(self.db)
            return estimate_wholesale(it.retail_price, self._bands, await self._vat()), "estimated"
        return 0, "unknown"

    async def _vat(self) -> float:
        if getattr(self, "_vat_pct", None) is None:
            self._vat_pct = await vat.pct_for(self.tenant_id, self.db)
        return self._vat_pct

    async def _catalog_retail(self, barcode: str | None) -> int:
        """Ρυθμιζόμενη λιανική (Δελτίο Τιμών ΗΔΥΚΑ) από το global medicine_catalog, ανά barcode ή
        eofCode(_id). Είναι η ΕΠΙΣΗΜΗ λιανική reimbursed φαρμάκων (ταιριάζει με την εκτέλεση όπου
        αυτή είναι αξιόπιστη) → χρησιμεύει ως floor όταν το per-line CDA retail υποτιμά και η εκτέλεση
        είναι multi-item (δεν σπάει per-item). Cache ανά sync. Δες [[profitability-retail-bug]]."""
        if not barcode:
            return 0
        if barcode in self._catalog_retail_cache:
            return self._catalog_retail_cache[barcode]
        doc = await self.db["medicine_catalog"].find_one(
            {"$or": [{"barcode": barcode}, {"_id": barcode}]}, {"retail_cents": 1})
        val = int((doc or {}).get("retail_cents") or 0)
        self._catalog_retail_cache[barcode] = val
        return val

    async def _resolve_items(self, ex: CanonicalExecution) -> tuple[list[dict], int, int]:
        docs: list[dict] = []
        amount_total = wholesale_cost = 0
        amount_here = cost_here = 0       # μόνο τα τεμάχια ΑΥΤΗΣ της εγγραφής
        # ΠΛΗΡΗΣ λιανική από την ΕΚΤΕΛΕΣΗ: το CDA per-line retail (2.10.11) συχνά υποτιμά — δίνει
        # μόνο τη συμμετοχή ασφαλισμένου (π.χ. SALOSPIR line=1,17€ ενώ πλήρης λιανική 2,08€). Όταν
        # η εκτέλεση έχει ΕΝΑ εκτελεσμένο είδος, όλο το amount_total της είναι η λιανική του (claimed +
        # συμμετοχή). Το χρησιμοποιούμε ως αυθεντική λιανική. Δες [[profitability-retail-bug]].
        executed = [it for it in ex.items if it.is_executed]
        single_retail = None
        if ex.amount_total and len(executed) == 1 and executed[0].quantity:
            single_retail = round(ex.amount_total / executed[0].quantity)
        for it in ex.items:
            eff_retail = it.retail_price
            if single_retail is not None and it is executed[0]:
                eff_retail = max(eff_retail, single_retail)
            # floor στη ρυθμιζόμενη λιανική (Δελτίο Τιμών): πιάνει τα multi-item-only είδη όπου το CDA
            # line υποτιμά κι δεν υπάρχει single-item εκτέλεση για την πλήρη τιμή (π.χ. ALOPERIDIN
            # line 2,70€ ενώ ρυθμιζόμενη 12,35€). Ποτέ δεν χαμηλώνει (max) → σέβεται υψηλότερη πραγματική.
            eff_retail = max(eff_retail, await self._catalog_retail(it.barcode))
            wholesale, wsource = await self._effective_wholesale(it)
            margin = round(vat.net(eff_retail, await self._vat())) - wholesale   # χωρίς ΦΠΑ (services/vat.py)
            # Product aggregate: ΚΡΑΤΑ τη ΜΕΓΙΣΤΗ γνωστή λιανική — ΠΟΤΕ clobber σε 0/χαμηλότερη από
            # μη-εκτελεσμένη/μερική γραμμή (αλλιώς το retail_price μηδενιζόταν → ψευδο-αρνητικό περιθώριο,
            # π.χ. OPRAZIUM retail 0 ενώ items 14€). margin/margin_pct από την ΤΕΛΙΚΗ (max) λιανική.
            stage1 = {"name": it.name, "category": it.category, "substance": it.substance,
                      "updated_at": _now(), "tenant_id": self.tenant_id, "barcode": it.barcode,
                      "retail_price": {"$max": [{"$ifNull": ["$retail_price", 0]}, eff_retail]}}
            if wholesale > 0:   # μην clobber γνωστή masterdata wholesale με 0/unknown
                stage1["wholesale_price"] = wholesale
                stage1["wholesale_source"] = wsource
            _n = vat.net_expr("$retail_price", await self._vat())   # λιανική χωρίς ΦΠΑ
            res = await self.db["products"].find_one_and_update(
                {"tenant_id": self.tenant_id, "barcode": it.barcode},
                [{"$set": stage1},
                 {"$set": {"margin": {"$subtract": [_n, {"$ifNull": ["$wholesale_price", 0]}]},
                           "margin_pct": {"$cond": [{"$gt": ["$retail_price", 0]},
                               {"$round": [{"$multiply": [{"$divide": [
                                   {"$subtract": [_n, {"$ifNull": ["$wholesale_price", 0]}]},
                                   _n]}, 100]}, 2]}, 0]}}}],
                upsert=True, return_document=ReturnDocument.AFTER)
            product_id = res["_id"]
            # Τεμάχια που δόθηκαν: η πηγή το ξέρει (υπόλοιπο ΗΔΥΚΑ). Όπου δεν το δίνει, όλα ή
            # τίποτα. ΔΕΝ είναι διπλοεγγραφή του is_executed — μια γραμμή 2 τεμαχίων με ένα
            # δοσμένο είναι ΚΑΙ «όχι πλήρως εκτελεσμένη» ΚΑΙ «δόθηκε το 1».
            exec_qty = it.executed_qty
            if exec_qty is None:
                exec_qty = it.quantity if it.is_executed else 0
            exec_qty = max(0, min(int(it.quantity or 0), int(exec_qty)))
            # Ποσά γραμμής από την ΗΔΥΚΑ (1.4.20 συμμετοχή + 1.4.21 διαφορά), όχι placeholder
            # «λιανική × τεμάχια / 0» (01/10/2026). Το 1 € ανά συνταγή ανήκει στη συνταγή, όχι σε γραμμή.
            _d = it.details or {}
            qh = dispensed.qty_here(_d.get("coupons"), exec_qty, it.quantity, it.is_executed,
                                    dispensed.record_no(ex.external_id))
            # βάρη κόστους/αξίας = τεμάχια ΑΥΤΗΣ της εγγραφής (όχι όλη η συνταγή, ούτε μη δοσμένα)·
            # σε εγγραφή χωρίς κανένα δοσμένο, πέφτουμε στα συνταγογραφημένα (όπως πριν)
            amount_here += eff_retail * qh
            cost_here += wholesale * qh
            amount_total += eff_retail * it.quantity
            wholesale_cost += wholesale * it.quantity
            line_patient = int(_d.get("patient_share") or 0) + int(_d.get("difference") or 0)
            line_retail = _d.get("retail_price") if _d.get("retail_price") is not None else eff_retail
            docs.append({"product_id": product_id, "active_substance_id": None,
                         "quantity": it.quantity, "retail_price": eff_retail,
                         "wholesale_price": wholesale, "wholesale_source": wsource,
                         "margin": margin,
                         "amount_claimed": max(0, int(line_retail) * exec_qty - line_patient),
                         "patient_share": line_patient,
                         "is_executed": it.is_executed, "executed_qty": exec_qty,
                         # τεμάχια ΑΥΤΗΣ της εγγραφής (όχι όλης της συνταγής) — services/dispensed.py
                         "qty_here": qh,
                         "category": it.category,
                         "details": it.details or {}})
        if amount_here > 0:
            return docs, amount_here, cost_here
        return docs, amount_total, wholesale_cost

    async def _post_process(self, ex, exec_id, patient_ref, amount_total, next_open,
                            item_docs, *, count_patient: bool) -> None:
        if count_patient:
            await self.db["patients_anonymized"].update_one(
                {"tenant_id": self.tenant_id, "_id": patient_ref},
                {"$inc": {"rx_count": 1, "rx_value_total": amount_total},
                 "$set": {"lifecycle": "active"}})
        # ΚΑΝΕΝΑΣ μετρητής «συχνότητας» στο προϊόν. Ο παλιός `rx_frequency` αυξανόταν σε ΚΑΘΕ
        # επανα-άντληση (όχι μόνο στη νέα εκτέλεση) και είχε φουσκώσει στο 71% των προϊόντων, έως
        # ×932. Η κερδοφορία μετρά πλέον τεμάχια από τα ίδια τα είδη, για την περίοδο που ζητείται.
        # Κέρδος και στο φορτίο: μία εγγραφή λιγότερη ανά είδος σε κάθε άντληση.
        # ΜΙΑ πρόβλεψη ανά ΣΥΝΤΑΓΗ, όχι ανά εγγραφή: η ΗΔΥΚΑ δίνει μια τμηματικά εκτελεσμένη συνταγή
        # ως `barcode:1`, `:2`… και ΚΑΘΕ εγγραφή γεννούσε δική της πρόβλεψη (30/09/2026: 2.785
        # συνταγές, 3.041 διπλές → ίδιος ασθενής ×N στις Μελλοντικές, ζήτηση ×N στις Παραγγελίες).
        # Κρατά την πρόβλεψη μόνο η ΠΙΟ ΠΡΟΣΦΑΤΗ εγγραφή — αυτή έχει την τελική κατάσταση των ειδών.
        if next_open and await self._newer_record_of_same_rx(ex):
            next_open = None
        if next_open:
            await self._retire_sibling_predictions(ex, exec_id)
        if next_open:
            # Η επόμενη θέση της αλυσίδας ΕΧΕΙ ΗΔΗ εκτελεστεί; (η άντληση πάει από τις νεότερες
            # ημέρες προς τις παλαιότερες, άρα η 2/3 συχνά έρχεται ΠΡΙΝ από την 1/3.)
            later = await self._later_in_chain(ex)
            state: dict = ({"status": "fulfilled", "fulfilled_by": later["_id"],
                            "fulfilled_at": later.get("executed_at")} if later else {})
            await self.db["future_prescriptions"].update_one(
                {"tenant_id": self.tenant_id, "source_execution_id": exec_id},
                {"$set": {"expected_open_date": next_open,
                          "patient_ref": patient_ref,
                          # ΜΟΝΟ ό,τι ΔΟΘΗΚΕ, με την ποσότητα που δόθηκε: γραμμή της συνταγής που ο
                          # ασθενής δεν πήρε δεν «αναμένεται» στην επόμενη επανάληψη. Πριν έμπαινε
                          # όλη η συνταγή → οι Παραγγελίες πρότειναν φάρμακα που δεν δόθηκαν ποτέ (30/09).
                          "products": [{"product_id": it["product_id"],
                                        "expected_qty": it.get("executed_qty") or 0}
                                       for it in item_docs if (it.get("executed_qty") or 0) > 0],
                          **state},
                 # ΟΧΙ `status` στο $set χωρίς λόγο: ο καθημερινός συγχρονισμός ξαναγράφει όλο τον
                 # μήνα και θα ξανάνοιγε ως «αναμένεται» ό,τι έχει ήδη εκτελεστεί ή ακυρωθεί.
                 "$setOnInsert": {"tenant_id": self.tenant_id, "source_execution_id": exec_id,
                                  "confidence": 0.9, "created_at": _now(),
                                  **({} if later else {"status": "pending"})}},
                upsert=True)
        else:
            # καμία επόμενη εκτέλεση (απλή συνταγή) → καθάρισε τυχόν παλιά phantom πρόβλεψη
            await self.db["future_prescriptions"].delete_one(
                {"tenant_id": self.tenant_id, "source_execution_id": exec_id})
        await self._fulfil_earlier_in_chain(ex, exec_id)
