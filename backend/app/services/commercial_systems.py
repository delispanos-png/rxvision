"""Εμπορικό πρόγραμμα φαρμακείου (SoftOne/PharmacyOne, Ιλύδα, CSA, …) — ΕΝΑ ανά φαρμακείο.

ΑΠΟΦΑΣΗ ΙΔΙΟΚΤΗΤΗ (10/12/2026):
- Ο admin διαλέγει ποιο πρόγραμμα έχει κάθε φαρμακείο (καρτέλα φαρμακείου). Ο φαρμακοποιός βλέπει στις
  Ρυθμίσεις → «Εμπορικό πρόγραμμα» ΜΟΝΟ τις ρυθμίσεις του δικού του.
- ΟΛΑ τα προγράμματα συνδέονται μέσω του Partner API. Το SoftOne έχει ΕΠΙΠΛΕΟΝ την άμεση γέφυρα
  (`services/softone_erp.py`, εμείς τραβάμε από το ERP). Ό,τι κάνει η γέφυρα, το κάνει και το API.
- «Ελεύθερες πωλήσεις»: φαίνονται σε όποιον έχει εμπορικό πρόγραμμα· δωρεάν όπου `free_sales="free"`
  (SoftOne/PharmacyOne), αλλιώς «charged» — η χρέωση ενεργοποιείται όταν φτιαχτεί ο μηχανισμός.

ΚΥΡΙΟΤΗΤΑ ΕΙΔΩΝ: είδος με `erp_mtrl` (int) ανήκει στη γέφυρα SoftOne· είδος με `erp_source` (str) ανήκει
στο πρόγραμμα που το έστειλε μέσω API. Και στις δύο περιπτώσεις τα `ERP_OWNED` πεδία τα γράφει ΜΟΝΟ ο
ιδιοκτήτης (κλείδωμα: `repositories/pharmacy_catalog.is_erp`).

ΜΙΑ ΠΗΓΗ ΑΛΗΘΕΙΑΣ (απόφαση ιδιοκτήτη 10/12/2026): όταν το πρόγραμμα ορίζει τον κατάλογο (`owns_catalog`),
τιμές/χονδρική/ΦΠΑ/όνομα/barcodes/απόθεμα/ενεργό έρχονται ΜΟΝΟ από αυτό. Profarm, νυχτερινός κατάλογος και
τιμές ΗΔΥΚΑ δεν τα αγγίζουν — μένουν για ό,τι δεν δίνει το ERP (φωτογραφίες, περιγραφές, κατηγορίες) — και
ΚΑΝΕΝΑ νέο είδος δεν μπαίνει από άλλη πηγή. Είδη που δεν υπάρχουν στο ERP «αποσύρονται» (`RETIRED`:
ανενεργά, με ό,τι είχαν)· αν εμφανιστούν αργότερα στο ERP με το ίδιο barcode, ξαναζωντανεύουν.

Ο κατάλογος ζει στη βάση (`commercial_systems`, πλατφόρμα): νέο πρόγραμμα = νέα εγγραφή, όχι κώδικας.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from typing import Any

from app.core.db import shared_db

COLL = "commercial_systems"
FIELD = "commercial_system"             # υπο-έγγραφο στο tenants: {id, set_at, set_by}
MODULE = "free_sales"                   # override στο tenants.modules → φαίνεται το μενού
METHODS = ("partner_api", "softone_bridge")
BILLING = ("free", "charged")
_ID_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{1,30}$")

#: Δικαιώματα του κλειδιού «σύνδεσης εμπορικού» — ό,τι χρειάζεται για είδη/απόθεμα/πωλήσεις, ΤΙΠΟΤΑ
#: από δεδομένα υγείας (το `patients:read` δίνεται μόνο ρητά, από τα «Κλειδιά API»).
DEFAULT_SCOPES = ["products:read", "items:write", "stock:read", "stock:write", "sales:write"]

#: Αρχικός κατάλογος. Μπαίνει με $setOnInsert — ό,τι αλλάξει ο admin δεν πατιέται ποτέ.
DEFAULTS: list[dict[str, Any]] = [
    {"_id": "softone", "name": "SoftOne / PharmacyOne", "method": "softone_bridge", "free_sales": "free",
     "order": 10},
    {"_id": "ilyda", "name": "Ιλύδα", "method": "partner_api", "free_sales": "charged", "order": 20},
    {"_id": "csa", "name": "CSA", "method": "partner_api", "free_sales": "charged", "order": 30},
    {"_id": "other", "name": "Άλλο πρόγραμμα", "method": "partner_api", "free_sales": "charged", "order": 90},
]


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


# ── κατάλογος ─────────────────────────────────────────────────────────────────────────────────
async def _seed() -> None:
    col = shared_db()[COLL]
    await asyncio.gather(*[
        col.update_one({"_id": d["_id"]},
                       {"$setOnInsert": {**d, "scopes": DEFAULT_SCOPES, "instructions": "", "active": True,
                                         "created_at": _now()}}, upsert=True)
        for d in DEFAULTS])


def _public(d: dict) -> dict:
    return {"id": d["_id"], "name": d.get("name") or d["_id"], "method": d.get("method", "partner_api"),
            "free_sales": d.get("free_sales", "charged"), "scopes": d.get("scopes") or DEFAULT_SCOPES,
            "instructions": d.get("instructions") or "", "active": d.get("active", True),
            "order": d.get("order", 50)}


async def list_systems(*, with_counts: bool = False) -> list[dict]:
    await _seed()
    out = [_public(d) async for d in shared_db()[COLL].find({}).sort([("order", 1), ("name", 1)])]
    if with_counts:
        counts = {r["_id"]: r["n"] async for r in shared_db()["tenants"].aggregate([
            {"$match": {f"{FIELD}.id": {"$exists": True}}},
            {"$group": {"_id": f"${FIELD}.id", "n": {"$sum": 1}}}])}
        for s in out:
            s["tenants"] = counts.get(s["id"], 0)
    return out


async def get_system(system_id: str | None) -> dict | None:
    if not system_id:
        return None
    await _seed()
    d = await shared_db()[COLL].find_one({"_id": system_id})
    return _public(d) if d else None


async def save_system(data: dict, system_id: str | None = None) -> dict:
    """Νέο ή ενημέρωση. ValueError: bad_id · exists · bad_method · bad_billing · bad_scope · missing_name."""
    from app.services.api_keys import SCOPES, SENSITIVE_SCOPES
    col = shared_db()[COLL]
    name = (data.get("name") or "").strip()[:80]
    if not name:
        raise ValueError("missing_name")
    method = data.get("method") or "partner_api"
    if method not in METHODS:
        raise ValueError("bad_method")
    # Η γέφυρα υπάρχει ΜΟΝΟ για το SoftOne· κάθε άλλο πρόγραμμα συνδέεται μέσω API.
    if method == "softone_bridge" and (system_id or data.get("id")) != "softone":
        raise ValueError("bad_method")
    billing = data.get("free_sales") or "charged"
    if billing not in BILLING:
        raise ValueError("bad_billing")
    scopes = sorted(set(data.get("scopes") or DEFAULT_SCOPES))
    if any(s not in SCOPES or s in SENSITIVE_SCOPES for s in scopes):
        raise ValueError("bad_scope")
    patch = {"name": name, "method": method, "free_sales": billing, "scopes": scopes,
             "instructions": (data.get("instructions") or "").strip()[:4000],
             "active": bool(data.get("active", True)), "order": int(data.get("order") or 50),
             "updated_at": _now()}
    if system_id is None:
        sid = (data.get("id") or "").strip().lower()
        if not _ID_RX.match(sid):
            raise ValueError("bad_id")
        if await col.find_one({"_id": sid}, {"_id": 1}):
            raise ValueError("exists")
        await col.insert_one({"_id": sid, **patch, "created_at": _now()})
        system_id = sid
    else:
        res = await col.update_one({"_id": system_id}, {"$set": patch})
        if not res.matched_count:
            raise LookupError(system_id)
    return await get_system(system_id) or {}


# ── ανά φαρμακείο ─────────────────────────────────────────────────────────────────────────────
async def tenant_system_id(tenant_id: str) -> str | None:
    t = await shared_db()["tenants"].find_one({"_id": tenant_id}, {FIELD: 1, "softone_erp.connection_id": 1})
    if not t:
        return None
    sid = (t.get(FIELD) or {}).get("id")
    if sid:
        return sid
    # Φαρμακεία που συνδέθηκαν με τη γέφυρα SoftOne πριν υπάρξει η επιλογή (1.81.0).
    return "softone" if (t.get("softone_erp") or {}).get("connection_id") else None


async def tenant_system(tenant_id: str) -> dict | None:
    return await get_system(await tenant_system_id(tenant_id))


async def set_tenant_system(tenant_id: str, system_id: str | None, *, by: str | None = None) -> dict:
    """Ορίζει/αλλάζει/αφαιρεί το πρόγραμμα. ValueError: unknown_system · softone_linked.

    Αλλαγή ΑΠΟ πρόγραμμα API: τα είδη του ξεκλειδώνουν (μένουν με τις τελευταίες τιμές). Αλλαγή ΑΠΟ SoftOne
    με ενεργή γέφυρα: πρώτα αποσύνδεση της γέφυρας (ρητή ενέργεια — δεν την κάνουμε σιωπηλά)."""
    db = shared_db()
    new = await get_system(system_id) if system_id else None
    if system_id and not new:
        raise ValueError("unknown_system")
    t = await db["tenants"].find_one({"_id": tenant_id}, {"softone_erp.connection_id": 1}) or {}
    old = await tenant_system_id(tenant_id)
    if old == "softone" and system_id != "softone" and (t.get("softone_erp") or {}).get("connection_id"):
        raise ValueError("softone_linked")
    released = 0
    if old and old != system_id:
        released = await release_items(tenant_id, old)
        await restore_retired(tenant_id)
    if new:
        await db["tenants"].update_one({"_id": tenant_id}, {"$set": {
            FIELD: {"id": new["id"], "set_at": _now(), "set_by": by},
            f"modules.{MODULE}": "enabled"}})
    else:
        await db["tenants"].update_one({"_id": tenant_id}, {"$unset": {FIELD: "", f"modules.{MODULE}": ""}})
    return {"system": new, "released": released}


async def release_items(tenant_id: str, system_id: str) -> int:
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    res = await PharmacyCatalogRepository(tenant_id=tenant_id).update_many(
        {"erp_source": system_id}, {"$unset": {"erp_source": "", "erp_ref": ""}})
    return getattr(res, "modified_count", 0)


# ── μία πηγή αλήθειας για τον κατάλογο ────────────────────────────────────────────────────────────
RETIRED = "erp_retired"                 # είδος που ΔΕΝ υπάρχει στο ERP → ανενεργό (αναστρέψιμο)


async def owns_catalog(tenant_id: str, db=None) -> bool:
    """Ορίζει το εμπορικό πρόγραμμα τον κατάλογο του φαρμακείου; Γέφυρα SoftOne ρυθμισμένη με «είδη», ή
    πρόγραμμα API που έχει ήδη στείλει είδη. Αν ναι, καμία άλλη πηγή δεν προσθέτει είδη ή αλλάζει τιμές.
    `db`: η βάση του καλούντος repository (ίδια σύνδεση)· αλλιώς η κοινή."""
    db = db if db is not None else shared_db()
    t = await db["tenants"].find_one({"_id": tenant_id}, {FIELD: 1, "softone_erp": 1}) or {}
    st = t.get("softone_erp") or {}
    if st.get("connection_id") and st.get("company") and st.get("sync_items", True):
        return True
    sid = (t.get(FIELD) or {}).get("id")
    if not sid or sid == "softone":
        return False
    return await db["pharmacy_products"].count_documents(   # tenant-ok: φίλτρο tenant_id
        {"tenant_id": tenant_id, "erp_source": sid}, limit=1) > 0


async def retire_foreign_items(tenant_id: str) -> int:
    """Ό,τι ενεργό ΔΕΝ ανήκει στο πρόγραμμα → ανενεργό με σημάδι. Καλείται ΜΟΝΟ μετά από πλήρη, μη-κενή
    λίστα ειδών του ERP (αλλιώς ένα λάθος ρύθμισης θα «έσβηνε» την αποθήκη)."""
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    res = await PharmacyCatalogRepository(tenant_id=tenant_id).update_many(
        {"erp_mtrl": {"$exists": False}, "erp_source": {"$in": [None, ""]}, "active": {"$ne": False}},
        {"$set": {"active": False, RETIRED: True, "updated_at": _now()}})
    return getattr(res, "modified_count", 0)


async def restore_retired(tenant_id: str) -> int:
    """Αντίστροφο: το πρόγραμμα δεν ορίζει πια τον κατάλογο (αποσύνδεση/αλλαγή/«είδη» κλειστό)."""
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    res = await PharmacyCatalogRepository(tenant_id=tenant_id).update_many(
        {RETIRED: True}, {"$set": {"active": True, "updated_at": _now()}, "$unset": {RETIRED: ""}})
    return getattr(res, "modified_count", 0)


async def free_sales_access(tenant_id: str) -> dict:
    s = await tenant_system(tenant_id)
    if not s:
        return {"visible": False, "billing": None, "system": None}
    return {"visible": True, "billing": s["free_sales"], "system": s["name"], "system_id": s["id"]}


# ── είδη μέσω API (ίδιοι κανόνες με τη γέφυρα SoftOne) ────────────────────────────────────────
def _clean_bc(v: Any) -> str:
    return str(v).strip() if v not in (None, "") else ""


def item_fields(it: dict) -> dict:
    """ItemIn (dict) → πεδία pharmacy_products. Πεδίο που ΔΕΝ στάλθηκε δεν σβήνει τίποτα."""
    from app.services.softone_erp import _now as erp_now
    primary = _clean_bc(it.get("barcode"))
    alts = [b for b in dict.fromkeys(_clean_bc(x) for x in (it.get("barcodes") or [])) if b and b != primary]
    out: dict[str, Any] = {"erp_ref": str(it["ref"]).strip()[:64], "barcodes": alts,
                           "active": bool(it.get("active", True)), "erp_synced_at": erp_now()}
    if it.get("name"):
        out["name"] = str(it["name"]).strip()[:200]
    for src, dst in (("retail_cents", "price_cents"), ("wholesale_cents", "wholesale_cents")):
        if it.get(src) is not None:
            out[dst] = max(0, int(it[src]))
    if it.get("vat_pct") is not None:
        out["vat_rate"] = int(it["vat_pct"])
    if it.get("price_includes_vat") is not None:
        out["price_includes_vat"] = bool(it["price_includes_vat"])
    if it.get("stock_qty") is not None:
        out["stock_qty"] = max(0, int(it["stock_qty"]))
    if it.get("unit"):
        out["erp_unit"] = str(it["unit"])[:20]
    return out


async def apply_api_items(tenant_id: str, system_id: str, items: list[dict]) -> dict:
    """Upsert ειδών από πρόγραμμα API. Ταίριασμα: (erp_source, erp_ref) → αλλιώς barcode υπάρχοντος είδους
    που ΔΕΝ ανήκει σε άλλον (SoftOne γέφυρα ή άλλο πρόγραμμα → απόρριψη `owned_elsewhere`)."""
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    from app.services.catalog_sync import master_tenant
    from app.services.softone_erp import default_type
    repo = PharmacyCatalogRepository(tenant_id=tenant_id)
    refs = [str(i["ref"]).strip() for i in items]
    bcs = sorted({b for i in items for b in [_clean_bc(i.get("barcode")), *map(_clean_bc, i.get("barcodes") or [])]
                  if b})
    existing = await repo.find_all({"$or": [{"erp_source": system_id, "erp_ref": {"$in": refs}},
                                            {"barcode": {"$in": bcs}}]})
    by_ref = {d["erp_ref"]: d for d in existing if d.get("erp_source") == system_id and d.get("erp_ref")}
    by_bc = {d["barcode"]: d for d in existing if d.get("barcode")}
    master = await master_tenant(shared_db())
    enrich: dict[str, dict] = {}
    if master and master != tenant_id and bcs:
        for d in await PharmacyCatalogRepository(tenant_id=master).find_all({"barcode": {"$in": bcs}}):
            enrich[d["barcode"]] = d
    added = updated = 0
    rejected: list[dict] = []
    seen: set[str] = set()
    for it in items:
        ref = str(it["ref"]).strip()
        primary = _clean_bc(it.get("barcode"))
        if not ref or not primary:
            rejected.append({"ref": ref, "reason": "missing_barcode",
                             "message": "Every item needs a `ref` and a `barcode`."})
            continue
        if ref in seen:
            rejected.append({"ref": ref, "reason": "duplicate_in_batch",
                             "message": "The same `ref` appears twice in this batch; send it once."})
            continue
        seen.add(ref)
        fields = item_fields(it)
        alts = fields["barcodes"]
        cur = by_ref.get(ref) or next((by_bc[b] for b in [primary, *alts] if b in by_bc), None)
        if cur is not None:
            if isinstance(cur.get("erp_mtrl"), int) or (cur.get("erp_source") not in (None, system_id)) or (
                    cur.get("erp_source") == system_id and cur.get("erp_ref") not in (None, ref)):
                rejected.append({"ref": ref, "barcode": primary, "reason": "owned_elsewhere",
                                 "message": "This barcode is managed by another item or another system."})
                continue
            fields["barcodes"] = [b for b in [primary, *alts] if b != cur["barcode"]]
            await repo.update_one({"barcode": cur["barcode"]},
                                  {"$set": {**fields, "erp_source": system_id, "updated_at": _now()}})
            updated += 1
            continue
        if not fields["active"]:
            rejected.append({"ref": ref, "reason": "inactive_unknown",
                             "message": "Inactive item we never had — nothing to do."})
            continue
        src = next((enrich[b] for b in [primary, *alts] if b in enrich), {})
        doc = {**{k: src[k] for k in ("type", "category", "photo_url", "description_short", "brand") if src.get(k)},
               **fields, "erp_source": system_id, "barcode": primary, "source": system_id, "origin": system_id,
               "for_sale": False, "created_at": _now(), "updated_at": _now()}
        doc.setdefault("name", src.get("name") or primary)
        doc.setdefault("type", default_type(it.get("vat_pct")))
        doc.setdefault("stock_qty", 0)
        doc.setdefault("price_includes_vat", True)
        await repo.update_one({"barcode": primary}, {"$setOnInsert": doc}, upsert=True)
        for b in [primary, *alts]:
            by_bc.setdefault(b, {"barcode": primary, "erp_source": system_id, "erp_ref": ref})
        added += 1
    return {"added": added, "updated": updated, "rejected": rejected}


def stock_owner_block(prod: dict, api_system: str | None) -> str | None:
    """Γιατί ΔΕΝ επιτρέπεται κίνηση αποθέματος μέσω API σε αυτό το είδος (None = επιτρέπεται).
    Είδη της γέφυρας SoftOne: το απόθεμα το ορίζει ΜΟΝΟ το ERP. Είδη άλλου προγράμματος: μόνο εκείνο."""
    if isinstance(prod.get("erp_mtrl"), int):
        return None if prod.get("erp_stock_free") else "erp_managed"
    src = prod.get("erp_source")
    if src and src != api_system:
        return "erp_managed"
    return None
