"""Data retention — ΗΜΕΡΟΛΟΓΙΑΚΑ ΕΤΗ ΑΝΑ ΦΑΡΜΑΚΕΙΟ.

Default 36 μήνες (χωρίς extra χρέωση). Ο πελάτης μπορεί να αγοράσει μεγαλύτερο παράθυρο (π.χ. 60μ)
ως πρόσθετη υπηρεσία → `tenants.retention_months`. Εκτελέσεις/είδη παλαιότερα από το ΔΙΚΟ ΤΟΥ cutoff
διαγράφονται ΟΡΙΣΤΙΚΑ (GDPR data minimization).

Το κατώφλι του ingestion σέβεται ΤΟ ΙΔΙΟ per-tenant cutoff (ingestion._watermark) ώστε η ΗΔΥΚΑ να
ΜΗΝ ξανακατεβάζει ό,τι μόλις καθαρίσαμε. Και τα δύο collections (prescription_executions,
prescription_items) έχουν δικό τους `executed_at` → διαγραφή απευθείας με ημερομηνία, χωρίς joins.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.db import shared_db

BASE_RETENTION_YEARS = 3         # τρέχον + 2 ΠΛΗΡΗ προηγούμενα — το βασικό (χωρίς χρέωση)
DEFAULT_RETENTION_MONTHS = 36    # η ίδια συμφωνία σε μήνες — μένει ως πεδίο ΧΡΕΩΣΗΣ
MIN_RETENTION_MONTHS = 36        # ποτέ κάτω από αυτό (νομικό/λειτουργικό ελάχιστο)
MAX_RETENTION_MONTHS = 120       # ασφαλές ταβάνι
DEFAULT_PRICE_PER_EXTRA_YEAR = 1000   # cents/μήνα ανά ΕΠΙΠΛΕΟΝ έτος πάνω από 36μ (default 10€/μ)


def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)


def cutoff_for(months: int, now: datetime | None = None) -> datetime:
    """Παλαιότερη ημερομηνία που ΚΡΑΤΑΜΕ (executed_at < αυτής → διαγραφή).

    ΗΜΕΡΟΛΟΓΙΑΚΑ ΕΤΗ, ΟΧΙ ΚΥΛΙΟΜΕΝΟΙ ΜΗΝΕΣ (απόφαση ιδιοκτήτη 19/09/2026): κάθε φαρμακείο
    κρατά την ΤΡΕΧΟΥΣΑ χρονιά + τις 2 ΠΛΗΡΕΙΣ προηγούμενες. Μέσα στο 2026 → από 01/01/2024.
    Την 01/01/2027 το 2024 φεύγει ΟΛΟΚΛΗΡΟ και μένουν 2025, 2026 + η τρέχουσα.

    ΓΙΑΤΙ ΑΛΛΑΞΕ: το κυλιόμενο παράθυρο έδινε κινούμενο στόχο (π.χ. 19/09/2023) — ο πελάτης
    έβλεπε «μισό 2023» που λιγόστευε κάθε μέρα, και η σύγκριση με πέρυσι ήταν ασύμμετρη.
    Με ημερολογιακά έτη, ό,τι βλέπει είναι πάντα ΟΛΟΚΛΗΡΕΣ χρονιές.

    Το `months` ΔΕΝ καταργείται: παραμένει το πεδίο ΧΡΕΩΣΗΣ, απ' όπου βγαίνουν τα αγορασμένα
    επιπλέον έτη (36μ→0, 48μ→+1, 60μ→+2). Όποιος έχει αγοράσει, κρατά αναλόγως περισσότερα.
    """
    now = now or _utcnow()
    years = BASE_RETENTION_YEARS + extra_years(months)
    return datetime(now.year - (years - 1), 1, 1, tzinfo=timezone.utc)


def clamp_months(months) -> int:
    try:
        v = int(months)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_MONTHS
    return max(MIN_RETENTION_MONTHS, min(MAX_RETENTION_MONTHS, v))


async def tenant_retention_months(db, tenant_id: str) -> int:
    """Το συμφωνημένο παράθυρο του φαρμακείου (default 36). Ρυθμίζεται από το adminpanel/add-on."""
    t = await db["tenants"].find_one({"_id": tenant_id}, {"retention_months": 1})
    return clamp_months((t or {}).get("retention_months") or DEFAULT_RETENTION_MONTHS)


async def tenant_cutoff(db, tenant_id: str, now: datetime | None = None) -> datetime:
    return cutoff_for(await tenant_retention_months(db, tenant_id), now)


# ── Τιμολόγηση extended retention (κλιμακωτά, ανά επιπλέον έτος πάνω από 36μ) ──────────────
def extra_years(months) -> int:
    """Πόσα ΕΠΙΠΛΕΟΝ έτη πάνω από το βασικό (36μ). 36→0, 48→1, 60→2, 72→3…"""
    m = clamp_months(months)
    return max(0, -(-(m - DEFAULT_RETENTION_MONTHS) // 12))   # ceil((m-36)/12)


async def retention_price_per_year(db=None) -> int:
    """Μηνιαία χρέωση (cents) ανά επιπλέον έτος retention — platform setting, ρυθμιζόμενη."""
    db = db if db is not None else shared_db()
    doc = await db["platform_settings"].find_one({"_id": "retention"})
    v = (doc or {}).get("price_per_year_cents")
    return int(v) if v is not None else DEFAULT_PRICE_PER_EXTRA_YEAR


async def retention_surcharge_monthly(db, tenant_id: str) -> int:
    """Μηνιαία επιβάρυνση (cents) του φαρμακείου για extended retention (0 αν 36μ)."""
    months = await tenant_retention_months(db, tenant_id)
    return extra_years(months) * await retention_price_per_year(db)


async def _batched_delete(coll, query: dict, batch: int = 5000) -> int:
    """Διαγραφή σε παρτίδες ώστε ένα μεγάλο πρώτο run να μη «κλειδώνει» τη βάση."""
    total = 0
    while True:
        ids = [d["_id"] async for d in coll.find(query, {"_id": 1}).limit(batch)]
        if not ids:
            break
        res = await coll.delete_many({"_id": {"$in": ids}})
        total += res.deleted_count
        if len(ids) < batch:
            break
    return total


async def _purge_executions(db, tenant_id: str, query: dict, batch: int = 5000) -> int:
    """Σβήνει εκτελέσεις ΜΑΖΙ με τις προβλέψεις που βγήκαν από αυτές (future_prescriptions).
    Χωρίς αυτό έμεναν προβλέψεις-φαντάσματα με πηγή που δεν υπάρχει (20.793 στις 28/09/2026)."""
    total = 0
    coll = db["prescription_executions"]
    while True:
        ids = [d["_id"] async for d in coll.find(query, {"_id": 1}).limit(batch)]
        if not ids:
            break
        await db["future_prescriptions"].delete_many(
            {"tenant_id": tenant_id, "source_execution_id": {"$in": ids}})
        res = await coll.delete_many({"_id": {"$in": ids}})
        total += res.deleted_count
        if len(ids) < batch:
            break
    return total


async def storage_by_tenant(db=None) -> list[dict]:
    """Εκτίμηση αποθηκευτικού χώρου ΑΝΑ φαρμακείο (για διαφάνεια κόστους — όχι billing-grade).

    Οι collections είναι κοινές (tenant_id-scoped), οπότε το ακριβές μέγεθος/tenant δεν υπάρχει
    στη Mongo. Εκτίμηση: πλήθος εγγραφών × μέσο μέγεθος (avgObjSize) + αναλογικό μερίδιο indexes.
    Αρκετά ακριβές για να δεις ποιος καταναλώνει πολύ.
    """
    db = db if db is not None else shared_db()
    stats = {}
    for coll in ("prescription_executions", "prescription_items"):
        try:
            stats[coll] = await db.command("collStats", coll)
        except Exception:  # noqa: BLE001
            stats[coll] = {}
    avg_ex = stats["prescription_executions"].get("avgObjSize", 0) or 0
    avg_it = stats["prescription_items"].get("avgObjSize", 0) or 0
    idx_ex = stats["prescription_executions"].get("totalIndexSize", 0) or 0
    idx_it = stats["prescription_items"].get("totalIndexSize", 0) or 0
    tot_ex = max(1, stats["prescription_executions"].get("count", 0) or 0)
    tot_it = max(1, stats["prescription_items"].get("count", 0) or 0)
    ex_n = {r["_id"]: r["n"] async for r in db["prescription_executions"].aggregate(
        [{"$group": {"_id": "$tenant_id", "n": {"$sum": 1}}}])}
    it_n = {r["_id"]: r["n"] async for r in db["prescription_items"].aggregate(
        [{"$group": {"_id": "$tenant_id", "n": {"$sum": 1}}}])}
    rows = []
    async for t in db["tenants"].find({}, {"_id": 1, "name": 1}):
        tid = t["_id"]
        ne, ni = ex_n.get(tid, 0), it_n.get(tid, 0)
        b = ne * avg_ex + ni * avg_it + idx_ex * (ne / tot_ex) + idx_it * (ni / tot_it)
        rows.append({"tenant_id": str(tid), "name": t.get("name"),
                     "executions": ne, "items": ni, "mb": round(b / 1048576, 1)})
    rows.sort(key=lambda r: -r["mb"])
    return rows


async def purge_old(db=None, *, dry_run: bool = False) -> dict:
    """Καθαρισμός εκτός παραθύρου, ΑΝΑ ΦΑΡΜΑΚΕΙΟ (κάθε ένα με το δικό του retention).
    dry_run=True → μόνο μέτρηση. Επιστρέφει σύνολα + ανάλυση ανά φαρμακείο.
    db: πέρασέ το από worker context (_fresh_db)· default = shared_db() για FastAPI."""
    db = db if db is not None else shared_db()
    now = _utcnow()
    # SAFETY CAP: κανονικά κάθε run σβήνει μια μικρή «φέτα» που μόλις βγήκε από το παράθυρο. Αν ένα run
    # θα έσβηνε δυσανάλογα μεγάλο ποσοστό (πιθανό bug σε cutoff/retention_months), ΠΑΡΑΚΑΜΨΕ + ειδοποίησε
    # τον ιδιοκτήτη αντί να διαγράψεις μαζικά (μη-αναστρέψιμο, μόνο από backup).
    _SAFETY_FRACTION = 0.25
    _SAFETY_MIN_TOTAL = 200
    per: list[dict] = []
    tot_exec = tot_item = tot_sales = 0
    async for t in db["tenants"].find({}, {"_id": 1, "name": 1, "retention_months": 1}):
        tid = t["_id"]
        months = clamp_months(t.get("retention_months") or DEFAULT_RETENTION_MONTHS)
        cutoff = cutoff_for(months, now)
        q = {"tenant_id": tid, "executed_at": {"$lt": cutoff}}
        n_exec = await db["prescription_executions"].count_documents(q)   # tenant-ok: scoped by tenant_id
        n_item = await db["prescription_items"].count_documents(q)  # tenant-ok: q έχει tenant_id
        guarded = False
        if not dry_run and (n_exec or n_item):
            total_ex = await db["prescription_executions"].count_documents({"tenant_id": tid})
            if total_ex > _SAFETY_MIN_TOTAL and n_exec > total_ex * _SAFETY_FRACTION:
                guarded = True   # ύποπτα πολλά → μη διαγράψεις, ειδοποίησε
                try:
                    from app.services.comms import admin_alert
                    await admin_alert(
                        f"⚠️ RxVision retention: ΠΑΡΑΛΕΙΦΘΗΚΕ purge {n_exec}/{total_ex} εκτελέσεων για "
                        f"«{t.get('name') or tid}» (>{int(_SAFETY_FRACTION*100)}% σε ένα run — πιθανό λάθος "
                        f"retention {months}μ). Έλεγξε πριν τρέξεις χειροκίνητη διαγραφή.")
                except Exception:  # noqa: BLE001
                    pass
            else:
                # items ΠΡΩΤΑ (τα «παιδιά»), μετά οι εκτελέσεις — αν διακοπεί, δεν μένουν ορφανά items
                await _batched_delete(db["prescription_items"], q)
                await _purge_executions(db, tid, q)
        # Ελεύθερες πωλήσεις: ΙΔΙΟ παράθυρο με τις συνταγές (services/pos_sales.py) — ό,τι βγήκε από αυτό
        # φεύγει μαζί τους, ώστε οι δύο σειρές δεδομένων να καλύπτουν πάντα την ίδια περίοδο.
        qs = {"tenant_id": tid, "sold_at": {"$lt": cutoff}}
        n_sales = await db["pos_sales"].count_documents(qs)   # tenant-ok: scoped by tenant_id
        if n_sales and not dry_run and not guarded:
            await _batched_delete(db["pos_sales"], qs)
        if n_exec or n_item or n_sales:
            per.append({"tenant_id": str(tid), "name": t.get("name"), "months": months,
                        "cutoff": cutoff.date().isoformat(), "executions": n_exec, "items": n_item,
                        "pos_sales": n_sales, "guarded": guarded})
        tot_exec += 0 if guarded else n_exec
        tot_item += 0 if guarded else n_item
        tot_sales += 0 if guarded else n_sales
    return {"deleted": not dry_run, "executions": tot_exec, "items": tot_item, "pos_sales": tot_sales,
            "per_tenant": per}
