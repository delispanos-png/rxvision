"""Loyalty v3 (Φάση 2, 03/12/2026) — προσφορές, κινήσεις (αξιολογημένες πωλήσεις/γεγονότα), ιστορικό αλλαγών.
Όλα μέσα από `BaseRepository` (tenant_id σε κάθε ερώτημα). Η λογική ζει στο services/loyalty_engine.py.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from bson import ObjectId

from app.repositories.base import BaseRepository
from app.services import loyalty_engine as le


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _oid(v):
    try:
        return ObjectId(str(v))
    except Exception:  # noqa: BLE001
        return None


def _date(v):
    if not v:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    s = str(v).strip()
    m = re.match(r"^(\d{2})/(\d{2})/(\d{4})$", s)          # ΗΗ/ΜΜ/ΕΕΕΕ (σύμβαση εφαρμογής)
    if m:
        s = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("invalid_date") from None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


class OfferError(ValueError):
    pass


def _rules(raw) -> list[dict]:
    out = []
    for r in (raw or [])[:30]:
        if not isinstance(r, dict) or r.get("field") not in le.RULE_FIELDS:
            continue
        vals = [str(v).strip()[:80] for v in (r.get("values") or []) if str(v).strip()][:200]
        if vals:
            out.append({"field": r["field"], "values": vals})
    return out


def clean_offer(data: dict) -> dict:
    """Ό,τι μπαίνει στη βάση περνά από εδώ. Λάθος → OfferError με κωδικό που δείχνει η οθόνη."""
    typ = data.get("type")
    if typ not in le.OFFER_TYPES:
        raise OfferError("invalid_type")
    name = str(data.get("name") or "").strip()[:120]
    if not name:
        raise OfferError("name_required")
    a = data.get("award") or {}
    atype = a.get("type") or "amount"
    if atype not in le.AWARD_TYPES:
        raise OfferError("invalid_award_type")
    if typ in le.MEMBER_EVENT_TYPES and atype != "amount":
        raise OfferError("member_event_needs_amount")
    value = float(a.get("value") or 0)
    if atype == "percentage" and not 0 < value <= 100:
        raise OfferError("percentage_range")
    if atype in ("amount", "amount_per_quantity") and value <= 0:
        raise OfferError("amount_required")
    if atype == "free_product" and not str(a.get("free_product_barcode") or "").strip():
        raise OfferError("free_product_required")
    c = data.get("conditions") or {}
    lim = data.get("limits") or {}
    cap = lim.get("contact_cap") or {}
    red = data.get("redemption") or {}
    vf, vt = _date(data.get("valid_from")), _date(data.get("valid_to"))
    if vf and vt and vt < vf:
        raise OfferError("validity_range")
    out = {
        "type": typ, "name": name,
        "short_desc": str(data.get("short_desc") or "")[:512],
        "long_desc": str(data.get("long_desc") or "")[:2048],
        "terms": str(data.get("terms") or "")[:2048],
        "tags": [str(t).strip()[:40] for t in (data.get("tags") or []) if str(t).strip()][:20],
        "is_featured": bool(data.get("is_featured")),
        "status": "active" if data.get("status") == "active" else "inactive",
        "valid_from": vf, "valid_to": vt,
        "conditions": {
            "product_rules": _rules(c.get("product_rules")),
            "channels": [ch for ch in (c.get("channels") or []) if ch in ("in_store", "eshop")],
            "branches": [str(b)[:80] for b in (c.get("branches") or [])][:50],
            "include_rx": bool(c.get("include_rx")),
            "min_purchase_cents": max(0, int(c.get("min_purchase_cents") or 0)),
        },
        "award": {"type": atype, "value": value,
                  "applied_on": "targeted" if a.get("applied_on") == "targeted" else "whole",
                  "free_product_barcode": str(a.get("free_product_barcode") or "").strip()[:40] or None},
        "limits": {
            "max_per_transaction_cents": max(0, int(lim.get("max_per_transaction_cents") or 0)),
            "times_per_contact": max(0, int(lim.get("times_per_contact") or 0)),
            "contact_cap": ({"period": cap.get("period"), "cents": max(0, int(cap.get("cents") or 0))}
                            if cap.get("period") in le.CAP_PERIODS and int(cap.get("cents") or 0) > 0 else None),
        },
        "excluded": _rules(data.get("excluded")),
        "redemption": {"instant": False,           # Φάση 2: όλα στο πορτοφόλι (το «άμεσα στο ταμείο» = Φάση 3)
                       "expiry_months": max(0, min(120, int(red.get("expiry_months") or 0)))},
    }
    if typ == "products_discount" and not out["conditions"]["product_rules"]:
        raise OfferError("products_discount_needs_rules")
    return out


TEMPLATES: list[dict] = [
    {"key": "sign_up", "title": "Μπόνους εγγραφής", "offer": {
        "type": "sign_up", "name": "Καλωσόρισμα", "short_desc": "5 € στο πορτοφόλι με την εγγραφή σας.",
        "award": {"type": "amount", "value": 500}}},
    {"key": "referral", "title": "Σύσταση φίλου", "offer": {
        "type": "referral", "name": "Φέρε έναν φίλο", "short_desc": "1 € για κάθε φίλο που γράφεται με τον κωδικό σας.",
        "award": {"type": "amount", "value": 100}}},
    {"key": "profile", "title": "Συμπλήρωση προφίλ", "offer": {
        "type": "profile_completion", "name": "Συμπληρώστε το προφίλ σας",
        "short_desc": "2 € όταν δηλώσετε email και ημερομηνία γέννησης.", "award": {"type": "amount", "value": 200}}},
    {"key": "category_cashback", "title": "Cashback σε κατηγορίες", "offer": {
        "type": "products_discount", "name": "4% σε καλλυντικά & συμπληρώματα",
        "short_desc": "4% επιστροφή στο πορτοφόλι, για την επόμενη αγορά σας.",
        "award": {"type": "percentage", "value": 4, "applied_on": "targeted"},
        "conditions": {"product_rules": [{"field": "kind", "values": ["para", "otc"]}]},
        "redemption": {"expiry_months": 12}}},
    {"key": "monetary", "title": "Επιστροφή σε όλη την αγορά", "offer": {
        "type": "monetary_discount", "name": "1% σε κάθε αγορά",
        "award": {"type": "percentage", "value": 1, "applied_on": "whole"}, "redemption": {"expiry_months": 12}}},
]


class LoyaltyOffersRepository(BaseRepository):
    collection_name = "loyalty_offers"

    async def list_offers(self) -> list[dict]:
        return await self.find_all({"deleted_at": None}, sort=[("sort_order", 1), ("created_at", 1)])

    async def active(self) -> list[dict]:
        return await self.find_all({"deleted_at": None, "status": "active"}, sort=[("sort_order", 1)])

    async def get(self, oid: str) -> dict | None:
        o = _oid(oid)
        return await self.find_one({"_id": o, "deleted_at": None}) if o else None

    async def create(self, data: dict, *, by: str | None) -> dict:
        doc = clean_offer(data)
        last = await self.find({"deleted_at": None}, sort=[("sort_order", -1)], limit=1)
        doc.update({"sort_order": (int(last[0].get("sort_order") or 0) + 1) if last else 1,
                    "created_at": _now(), "updated_at": _now(), "created_by": by, "deleted_at": None})
        oid = await self.insert_one(doc)
        await LoyaltyAuditRepository(tenant_id=self.tenant_id).log("offer_created", str(oid), by, doc.get("name"))
        return await self.get(str(oid))

    async def update(self, oid: str, data: dict, *, by: str | None) -> dict:
        cur = await self.get(oid)
        if not cur:
            raise OfferError("not_found")
        doc = clean_offer({**cur, **data})
        doc["updated_at"] = _now()
        await self.update_one({"_id": _oid(oid)}, {"$set": doc})
        changed = sorted(k for k in doc if k != "updated_at" and doc[k] != cur.get(k))
        await LoyaltyAuditRepository(tenant_id=self.tenant_id).log("offer_updated", oid, by, ", ".join(changed))
        return await self.get(oid)

    async def set_status(self, oid: str, status: str, *, by: str | None) -> dict:
        if status not in ("active", "inactive"):
            raise OfferError("invalid_status")
        if not await self.get(oid):
            raise OfferError("not_found")
        await self.update_one({"_id": _oid(oid)}, {"$set": {"status": status, "updated_at": _now()}})
        await LoyaltyAuditRepository(tenant_id=self.tenant_id).log(f"offer_{status}", oid, by, None)
        return await self.get(oid)

    async def copy(self, oid: str, *, by: str | None) -> dict:
        cur = await self.get(oid)
        if not cur:
            raise OfferError("not_found")
        return await self.create({**cur, "name": f"{cur['name']} (αντίγραφο)", "status": "inactive"}, by=by)

    async def soft_delete(self, oid: str, *, by: str | None) -> None:
        if not await self.get(oid):
            raise OfferError("not_found")
        await self.update_one({"_id": _oid(oid)}, {"$set": {"deleted_at": _now(), "status": "inactive"}})
        await LoyaltyAuditRepository(tenant_id=self.tenant_id).log("offer_deleted", oid, by, None)

    async def reorder(self, ids: list[str], *, by: str | None) -> None:
        for i, oid in enumerate(ids[:500], start=1):
            o = _oid(oid)
            if o:
                await self.update_one({"_id": o, "deleted_at": None}, {"$set": {"sort_order": i}})
        await LoyaltyAuditRepository(tenant_id=self.tenant_id).log("offers_reordered", None, by, None)


class LoyaltyEventsRepository(BaseRepository):
    """Κάθε αξιολογημένη πώληση/γεγονός μέλους: τι δόθηκε, από ποια προσφορά, σε ποιες γραμμές. ΚΑΝΕΝΑ
    όνομα ή κωδικός φαρμάκου: οι γραμμές rx κρατούν μόνο σημαία (`kind: rx`)."""
    collection_name = "loyalty_events"

    async def by_ref(self, source_ref: str) -> dict | None:
        return await self.find_one({"source_ref": source_ref})

    async def record(self, doc: dict) -> str:
        return str(await self.insert_one({**doc, "created_at": _now()}))

    async def list_events(self, *, limit: int = 100, patient_ref: str | None = None,
                          offer_id: str | None = None) -> list[dict]:
        q: dict = {}
        if patient_ref:
            q["patient_ref"] = str(patient_ref)
        if offer_id:
            q["breakdown.offer_id"] = str(offer_id)
        return await self.with_names(await self.find(q, sort=[("performed_at", -1)], limit=limit))

    async def with_names(self, rows: list[dict]) -> list[dict]:
        """Όνομα πελάτη (όπως στις εξαργυρώσεις, με masking παρουσίασης) + ελληνική αιτία για ό,τι δεν έπιασε."""
        from app.utils.masking import mask_rows
        refs = [o for o in (_oid(r.get("patient_ref")) for r in rows) if o]
        names: dict = {}
        if refs:
            async for p in self._db["patients_anonymized"].find(
                    {"tenant_id": self.tenant_id, "_id": {"$in": refs}}, {"full_name": 1}):
                names[str(p["_id"])] = p.get("full_name")
        for r in rows:
            r["patient_name"] = names.get(str(r.get("patient_ref"))) or "—"
            for s in r.get("skipped") or []:
                s["reason_el"] = le.REASON_EL.get(s.get("reason"), s.get("reason"))
        return mask_rows(rows, self.demo) or []

    async def get(self, eid: str) -> dict | None:
        o = _oid(eid)
        ev = await self.find_one({"_id": o}) if o else None
        return (await self.with_names([ev]))[0] if ev else None


class LoyaltyAuditRepository(BaseRepository):
    collection_name = "loyalty_audit_log"

    async def log(self, action: str, offer_id: str | None, by: str | None, detail: str | None) -> None:
        await self.insert_one({"action": action, "offer_id": offer_id, "by": by,
                               "detail": (detail or "")[:500], "at": _now()})

    async def recent(self, limit: int = 100) -> list[dict]:
        return await self.find({}, sort=[("at", -1)], limit=limit)
