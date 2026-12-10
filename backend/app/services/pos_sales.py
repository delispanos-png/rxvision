"""Ελεύθερες πωλήσεις (`pos_sales`) — ΕΝΑ σημείο εγγραφής για Partner API και γέφυρα SoftOne.

ΚΑΝΟΝΕΣ (ίδιοι για κάθε πηγή):
- Κλειδί = (tenant_id, external_id). Ίδιο περιεχόμενο ξανά → `duplicate` (τίποτα δεν αλλάζει)·
  ΔΙΑΦΟΡΕΤΙΚΟ περιεχόμενο → `updated` (η νεότερη εκδοχή αντικαθιστά — διόρθωση παραστατικού).
- `cancelled=True` → μένει αποθηκευμένη αλλά βγαίνει από κάθε σύνολο.
- Πόντοι πιστότητας: ΜΙΑ φορά ανά external_id (dedup στο loyalty_program), μόνο σε νέα, μη-ακυρωμένη
  πώληση με συνδεδεμένο `customer_ref`. Αποτυχία πίστωσης δεν χαλάει ποτέ την πώληση.
- ΙΔΙΟ ΠΑΡΑΘΥΡΟ ΜΕ ΤΑ ΔΕΔΟΜΕΝΑ ΗΔΥΚΑ (απόφαση ιδιοκτήτη 10/12/2026): πώληση πριν από την αρχή του
  παραθύρου διατήρησης του φαρμακείου (`data_retention.tenant_cutoff`) → `out_of_window`, δεν αποθηκεύεται·
  όσες βγαίνουν από το παράθυρο σβήνονται μαζί με τις συνταγές (`data_retention.purge_old`). Έτσι οι
  πωλήσεις και οι συνταγές καλύπτουν ΠΑΝΤΑ την ίδια περίοδο και οι συγκρίσεις στέκουν.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone

from pymongo.errors import DuplicateKeyError

from app.core.db import shared_db

log = logging.getLogger(__name__)

#: Πεδία που ορίζουν το «περιεχόμενο» μιας πώλησης (για ίδια/διαφορετική εκδοχή).
_CONTENT = ("sold_at", "total_cents", "payment_method", "operator", "till", "customer_ref", "lines",
            "cancelled", "doc_no", "doc_kind")


def _fingerprint(doc: dict) -> str:
    body = {k: doc.get(k) for k in _CONTENT}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def build(sale: dict) -> dict:
    """Κανονικοποίηση: γραμμές με line_total, σύνολο, έλεγχος ασυμφωνίας."""
    lines = [{
        "barcode": str(l.get("barcode") or "").strip(), "quantity": l["quantity"],
        "unit_price_cents": int(l["unit_price_cents"]), "discount_cents": int(l.get("discount_cents") or 0),
        "vat_pct": l.get("vat_pct"), "kind": l.get("kind") or "otc",
        "line_total_cents": l["quantity"] * int(l["unit_price_cents"]) - int(l.get("discount_cents") or 0),
        **({"erp_ref": l["erp_ref"]} if l.get("erp_ref") else {}),
    } for l in sale.get("lines") or []]
    computed = sum(l["line_total_cents"] for l in lines)
    given = sale.get("total_cents")
    return {
        "external_id": sale["external_id"], "sold_at": sale["sold_at"],
        "total_cents": given if given is not None else computed, "computed_cents": computed,
        "total_mismatch": bool(given is not None and given != computed),
        "payment_method": sale.get("payment_method"), "operator": sale.get("operator"),
        "till": sale.get("till"), "customer_ref": sale.get("customer_ref"), "lines": lines,
        "cancelled": bool(sale.get("cancelled")), "doc_no": sale.get("doc_no"), "doc_kind": sale.get("doc_kind"),
    }


async def window_start(tenant_id: str) -> datetime:
    """Η πρώτη ημέρα που κρατάμε — η ΙΔΙΑ με τις συνταγές ΗΔΥΚΑ του φαρμακείου."""
    from app.services.data_retention import tenant_cutoff
    return await tenant_cutoff(shared_db(), tenant_id)


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


async def upsert(tenant_id: str, sale: dict, *, source: str, api_key_id: str | None = None,
                 since: datetime | None = None) -> dict:
    """→ {"status": accepted|updated|duplicate|out_of_window, "loyalty_cents": int}.
    `since`: η αρχή του παραθύρου, αν ο καλών την έχει ήδη (μαζικές λήψεις) — αλλιώς διαβάζεται."""
    db = shared_db()
    doc = build(sale)
    sold = doc["sold_at"]
    if isinstance(sold, datetime) and _aware(sold) < _aware(since or await window_start(tenant_id)):
        return {"status": "out_of_window", "loyalty_cents": 0}
    fp = _fingerprint(doc)
    now = datetime.now(tz=timezone.utc)
    cur = await db["pos_sales"].find_one({"tenant_id": tenant_id, "external_id": doc["external_id"]},
                                         {"_id": 1, "fingerprint": 1, "revision": 1})
    if cur:
        if cur.get("fingerprint") == fp:
            return {"status": "duplicate", "loyalty_cents": 0}
        await db["pos_sales"].update_one(
            {"_id": cur["_id"], "tenant_id": tenant_id},
            {"$set": {**doc, "fingerprint": fp, "source": source, "updated_at": now,
                      "revision": int(cur.get("revision") or 1) + 1}})
        return {"status": "updated", "loyalty_cents": 0}
    try:
        await db["pos_sales"].insert_one({**doc, "tenant_id": tenant_id, "fingerprint": fp, "revision": 1,
                                          "source": source, "api_key_id": api_key_id, "received_at": now})
    except DuplicateKeyError:
        # Δύο ταυτόχρονα αιτήματα με το ίδιο external_id: το μοναδικό ευρετήριο είναι η εγγύηση.
        return {"status": "duplicate", "loyalty_cents": 0}
    cents = 0
    if doc["customer_ref"] and not doc["cancelled"]:
        cents = await _credit_loyalty(tenant_id, doc)
    return {"status": "accepted", "loyalty_cents": cents}


async def _credit_loyalty(tenant_id: str, doc: dict) -> int:
    try:
        from app.services import loyalty_program, partner_customers
        ref = await partner_customers.patient_ref_for(tenant_id, doc["customer_ref"])
        if not ref:
            return 0
        r = await loyalty_program.process_sale(tenant_id, doc, ref, dedup_key=f"pos:earn:{doc['external_id']}")
        return int(r.get("cents") or 0) if r.get("credited") else 0
    except Exception as exc:  # noqa: BLE001
        log.warning("loyalty credit skipped for sale %s: %s", doc.get("external_id"), exc)
        return 0
