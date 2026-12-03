"""Loyalty v3 — η ροή: πώληση/γεγονός → μηχανή κανόνων → ledger + κίνηση (Φάση 2, 03/12/2026).

ΔΙΑΚΟΠΤΗΣ ([[loyalty-v3-offers-engine]]): `loyalty_config.source_mode`
  · "executions" (προεπιλογή): ΤΙΠΟΤΑ νέο — μένει το σημερινό loyalty (πόντοι από εκτελέσεις + το παλιό
    «% στο ταμείο» αν είναι ενεργό).
  · "executions_and_sales": κάθε πώληση ταμείου με συνδεδεμένο πελάτη περνά από τη μηχανή προσφορών.

ΑΠΟΝΟΜΗ = γραμμή ledger τύπου "adjust" (μετράει ΗΔΗ σε κάθε υπόλοιπο: οθόνη, πύλη, ταμείο) με kind="award",
offer_id, event_ref, expires_at και κατανομή ανά γραμμή. ΙΔΕΜΠΟΤΕΝΤΙΚΗ: dedup_key ανά (πώληση, προσφορά).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.repositories.loyalty import LoyaltyRepository
from app.repositories.loyalty_offers import LoyaltyEventsRepository, LoyaltyOffersRepository
from app.services import loyalty_engine as le

log = logging.getLogger(__name__)
SALES_MODE = "executions_and_sales"


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def sales_mode(cfg: dict) -> bool:
    return bool(cfg.get("enabled")) and cfg.get("source_mode") == SALES_MODE


async def enrich(tenant_id: str, raw_lines: list[dict]) -> list[le.Line]:
    """Γραμμές ταμείου → Line με κατηγορία/μάρκα από τον κατάλογο του φαρμακείου (barcode)."""
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    bcs = list({str(r.get("barcode") or "").strip() for r in raw_lines if r.get("barcode")})
    cat: dict = {}
    if bcs:
        repo = PharmacyCatalogRepository(tenant_id=tenant_id)
        for p in await repo.find_all({"barcode": {"$in": bcs}}):
            cat[str(p.get("barcode"))] = p
    out = []
    for i, r in enumerate(raw_lines):
        bc = str(r.get("barcode") or "").strip()
        p = cat.get(bc) or {}
        qty = int(r.get("quantity") or 0)
        amount = r.get("line_total_cents")
        if amount is None:
            amount = qty * int(r.get("unit_price_cents") or 0) - int(r.get("discount_cents") or 0)
        out.append(le.Line(idx=i, barcode=bc, qty=qty, amount_cents=int(amount), kind=r.get("kind") or "otc",
                           category=p.get("category"), brand=p.get("brand")))
    return out


async def history(tenant_id: str, patient_ref: str) -> dict[str, list[dict]]:
    """Ενεργές (όχι ακυρωμένες) απονομές του πελάτη ανά προσφορά — για όρια και «μία φορά»."""
    loy = LoyaltyRepository(tenant_id=tenant_id)
    out: dict[str, list[dict]] = {}
    for r in await loy.find_all({"patient_ref": str(patient_ref), "kind": "award", "voided": {"$ne": True}}):
        out.setdefault(str(r.get("offer_id")), []).append({"cents": int(r.get("cents") or 0), "at": r.get("at")})
    return out


async def _write_awards(tenant_id: str, patient_ref: str, results: list[le.OfferResult], offers: dict,
                        *, event_ref: str, now: datetime, reason: str) -> list[dict]:
    loy = LoyaltyRepository(tenant_id=tenant_id)
    cpp = (await loy.config())["cents_per_point"]
    written = []
    for a in results:
        if a.cents <= 0:
            continue
        key = f"{event_ref}:{a.offer_id}"
        if await loy.find_one({"dedup_key": key}):
            continue
        await loy.insert_one({
            "patient_ref": str(patient_ref), "type": "adjust", "kind": "award", "cents": int(a.cents),
            "points": round(a.cents / cpp) if cpp else 0, "reason": f"{reason} · {a.name}"[:200],
            "source": "offer", "offer_id": a.offer_id, "event_ref": event_ref, "lines": a.lines,
            "expires_at": le.expires_at(offers.get(a.offer_id) or {}, now), "dedup_key": key, "at": now})
        written.append({"offer_id": a.offer_id, "name": a.name, "cents": a.cents, "lines": a.lines})
    return written


def _safe_lines(lines: list[le.Line]) -> list[dict]:
    """Γραμμές για την κίνηση — ΧΩΡΙΣ στοιχεία φαρμάκου (rx = μόνο σημαία)."""
    out = []
    for ln in lines:
        rx = ln.kind == "rx"
        out.append({"idx": ln.idx, "kind": ln.kind, "qty": ln.qty, "amount_cents": ln.amount_cents,
                    "barcode": None if rx else ln.barcode, "category": None if rx else ln.category,
                    "brand": None if rx else ln.brand})
    return out


async def process_sale(tenant_id: str, sale: dict, patient_ref: str, *, dedup_key: str,
                       channel: str = "in_store") -> dict:
    """Πώληση ταμείου → απονομές. Ποτέ δεν σπάει την πώληση (ο καλών πιάνει σφάλματα). `dedup_key` = το
    κλειδί ιδεμποτεντίας της πώλησης, ΡΗΤΟ από τον καλούντα (κάθε απονομή του παράγεται από αυτό)."""
    loy = LoyaltyRepository(tenant_id=tenant_id)
    cfg = await loy.config()
    if not cfg.get("enabled"):
        return {"credited": False, "reason": "programme_off", "cents": 0}
    if not sales_mode(cfg):
        # Λειτουργία «μόνο εκτελέσεις»: το παλιό «% στο ταμείο» (μόνο μη-συνταγογραφούμενα), αν είναι ενεργό.
        eligible = sum(int(ln.get("line_total_cents") or 0) for ln in sale.get("lines") or [] if ln.get("kind") != "rx")
        if eligible <= 0:
            return {"credited": False, "reason": "nothing_eligible", "cents": 0}
        r = await loy.earn_from_sale(patient_ref, eligible, dedup_key=dedup_key, reason="Αγορά στο ταμείο")
        return {**r, "cents": int(r.get("cents") or 0)}
    if not await loy.is_enrolled(patient_ref):
        return {"credited": False, "reason": "not_member", "cents": 0}
    event_ref = f"sale:{dedup_key}"
    events = LoyaltyEventsRepository(tenant_id=tenant_id)
    if await events.by_ref(event_ref):
        return {"credited": False, "reason": "already_processed", "cents": 0}
    now = sale.get("sold_at") or _now()
    if isinstance(now, datetime) and not now.tzinfo:
        now = now.replace(tzinfo=timezone.utc)
    lines = await enrich(tenant_id, sale.get("lines") or [])
    offers = await LoyaltyOffersRepository(tenant_id=tenant_id).active()
    res = le.evaluate_purchase(offers, lines, cfg=cfg, history=await history(tenant_id, patient_ref),
                               now=now, channel=channel, branch=tenant_id)
    written = await _write_awards(tenant_id, patient_ref, res["awards"], {str(o["_id"]): o for o in offers},
                                  event_ref=event_ref, now=now, reason="Αγορά")
    await events.record({
        "source_ref": event_ref, "type": "purchase", "channel": channel, "status": "posted",
        "patient_ref": str(patient_ref), "performed_at": now, "external_id": sale.get("external_id"),
        "spend_cents": sum(ln.amount_cents for ln in lines if ln.qty > 0),
        "award_cents": sum(w["cents"] for w in written), "lines": _safe_lines(lines),
        "breakdown": written, "skipped": res["skipped"]})
    total = sum(w["cents"] for w in written)
    return {"credited": total > 0, "cents": total, "reason": None if total else "no_offer_matched"}


async def process_member_event(tenant_id: str, patient_ref: str, event: str) -> dict:
    """Εγγραφή / σύσταση / συμπλήρωση προφίλ → απονομή (μόνο σε λειτουργία ελεύθερων πωλήσεων)."""
    loy = LoyaltyRepository(tenant_id=tenant_id)
    cfg = await loy.config()
    if not sales_mode(cfg) or event not in le.MEMBER_EVENT_TYPES:
        return {"cents": 0}
    offers = await LoyaltyOffersRepository(tenant_id=tenant_id).active()
    res = le.evaluate_member_event(offers, event, history=await history(tenant_id, patient_ref))
    if not res["awards"]:
        return {"cents": 0}
    now = _now()
    event_ref = f"{event}:{patient_ref}"
    written = await _write_awards(tenant_id, patient_ref, res["awards"], {str(o["_id"]): o for o in offers},
                                  event_ref=event_ref, now=now, reason={"sign_up": "Εγγραφή", "referral": "Σύσταση",
                                                                        "profile_completion": "Προφίλ"}[event])
    if written:
        await LoyaltyEventsRepository(tenant_id=tenant_id).record({
            "source_ref": f"{event_ref}:{int(now.timestamp())}", "type": event, "channel": "member",
            "status": "posted", "patient_ref": str(patient_ref), "performed_at": now,
            "spend_cents": 0, "award_cents": sum(w["cents"] for w in written), "lines": [],
            "breakdown": written, "skipped": res["skipped"]})
    return {"cents": sum(w["cents"] for w in written)}


async def simulate(tenant_id: str, lines: list[dict], *, patient_ref: str | None = None,
                   channel: str = "in_store") -> dict:
    """Προσομοιωτής: ΤΙΠΟΤΑ δεν γράφεται. Δείχνει ποιες προσφορές «πιάνουν», πόσα δίνει η καθεμία και γιατί
    οι υπόλοιπες όχι — με τις ΤΡΕΧΟΥΣΕΣ ρυθμίσεις (και τις ανενεργές προσφορές, σημειωμένες)."""
    loy = LoyaltyRepository(tenant_id=tenant_id)
    cfg = await loy.config()
    enriched = await enrich(tenant_id, lines)
    offers = await LoyaltyOffersRepository(tenant_id=tenant_id).list_offers()
    hist = await history(tenant_id, patient_ref) if patient_ref else {}
    res = le.evaluate_purchase(offers, enriched, cfg=cfg, history=hist, channel=channel, branch=tenant_id)
    return {
        "mode": cfg.get("source_mode") or "executions", "rx_earning_enabled": bool(cfg.get("rx_earning_enabled")),
        "lines": [{"idx": ln.idx, "barcode": ln.barcode, "kind": ln.kind, "qty": ln.qty,
                   "amount_cents": ln.amount_cents, "category": ln.category, "brand": ln.brand} for ln in enriched],
        "awards": [{"offer_id": a.offer_id, "name": a.name, "cents": a.cents, "lines": a.lines,
                    "free_product": a.free_product} for a in res["awards"]],
        "total_cents": res["total_cents"],
        "skipped": [{**s, "reason_el": le.REASON_EL.get(s["reason"], s["reason"])} for s in res["skipped"]],
    }


async def seed_from_pos_earn(tenant_id: str, cfg: dict, *, by: str | None) -> None:
    """Μετάβαση σε «ελεύθερες πωλήσεις»: όποιος είχε το παλιό «% στο ταμείο» το βρίσκει ως ΠΡΩΤΗ προσφορά."""
    repo = LoyaltyOffersRepository(tenant_id=tenant_id)
    if not cfg.get("pos_earn_enabled") or int(cfg.get("pos_earn_pct") or 0) <= 0 or await repo.list_offers():
        return
    await repo.create({"type": "monetary_discount", "name": f"{int(cfg['pos_earn_pct'])}% σε μη συνταγογραφούμενα",
                       "status": "active", "award": {"type": "percentage", "value": int(cfg["pos_earn_pct"]),
                                                     "applied_on": "whole"}}, by=by)
