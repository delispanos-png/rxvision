"""Μηχανή κανόνων πιστότητας (Loyalty v3, Φάση 2 — 03/12/2026). ΚΑΘΑΡΗ λογική: καμία βάση, κανένα I/O.

Δέχεται: προσφορές, ένα καλάθι (γραμμές εμπλουτισμένες με κατηγορία/μάρκα από τον κατάλογο), το ιστορικό του
πελάτη ανά προσφορά, τη ρύθμιση του φαρμακείου. Επιστρέφει: ποια προσφορά δίνει πόσα και σε ποιες γραμμές,
και ΓΙΑΤΙ όσες δεν έδωσαν (για τον προσομοιωτή — «ο φαρμακοποιός πρέπει να εμπιστευτεί τους κανόνες»).

ΚΑΝΟΝΕΣ ΠΟΥ ΔΕΝ ΑΛΛΑΖΟΥΝ ([[loyalty-v3-offers-engine]]):
  · ΦΑΡΜΑΚΑ (kind=rx): μετράνε για απονομή ΜΟΝΟ αν το επέλεξε ο φαρμακοποιός (`rx_earning_enabled`) ΚΑΙ η
    προσφορά το επιτρέπει (`conditions.include_rx`). Βάση = ό,τι πλήρωσε ο πελάτης (τιμή γραμμής ταμείου).
    Εξαργύρωση σε φάρμακο: ΠΟΤΕ — αυτό το φυλάει η εξαργύρωση, όχι η απονομή.
  · Επιστροφές (ποσότητα < 0) δεν δίνουν ποτέ απονομή εδώ — αντιλογίζονται χωριστά (Φάση 3).
  · Όλα τα ποσά σε ΑΚΕΡΑΙΑ λεπτά €.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

PURCHASE_TYPES = ("monetary_discount", "products_discount")
MEMBER_EVENT_TYPES = ("sign_up", "referral", "profile_completion")
OFFER_TYPES = PURCHASE_TYPES + MEMBER_EVENT_TYPES
AWARD_TYPES = ("amount", "percentage", "amount_per_quantity", "free_product")
RULE_FIELDS = ("category", "brand", "barcode", "kind")
STACKING = ("stack_all", "best_only", "priority")
CAP_PERIODS = ("day", "week", "month", "year", "validity")


@dataclass
class Line:
    idx: int
    barcode: str
    qty: int
    amount_cents: int                 # σύνολο γραμμής όπως χρεώθηκε (μετά την έκπτωση γραμμής)
    kind: str = "otc"                 # rx | otc | para | service
    category: str | None = None
    brand: str | None = None


@dataclass
class OfferResult:
    offer_id: str
    name: str
    cents: int
    lines: list[dict] = field(default_factory=list)   # [{idx, cents}]
    free_product: str | None = None
    note: str | None = None


def _aware(d):
    if d is None:
        return None
    if isinstance(d, str):
        try:
            d = datetime.fromisoformat(d.replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _norm(v) -> str:
    return str(v or "").strip().casefold()


def offer_active(offer: dict, now: datetime) -> tuple[bool, str | None]:
    if offer.get("deleted_at"):
        return False, "deleted"
    if offer.get("status") != "active":
        return False, "inactive"
    f, t = _aware(offer.get("valid_from")), _aware(offer.get("valid_to"))
    if f and now < f:
        return False, "not_started"
    if t and now > t:
        return False, "expired"
    return True, None


def _rule_match(line: Line, rule: dict) -> bool:
    fld = rule.get("field")
    vals = {_norm(v) for v in (rule.get("values") or []) if _norm(v)}
    if fld not in RULE_FIELDS or not vals:
        return False
    return _norm(getattr(line, fld, None)) in vals


def line_targeted(line: Line, offer: dict) -> bool:
    """Ταιριάζει η γραμμή στους κανόνες προϊόντων (γραμμές OR); Χωρίς κανόνες = όλες."""
    rules = (offer.get("conditions") or {}).get("product_rules") or []
    return True if not rules else any(_rule_match(line, r) for r in rules)


def line_excluded(line: Line, offer: dict) -> bool:
    return any(_rule_match(line, r) for r in (offer.get("excluded") or []))


def line_eligible(line: Line, offer: dict, cfg: dict) -> tuple[bool, str | None]:
    if line.qty <= 0 or line.amount_cents <= 0:
        return False, "return_or_zero"
    if line.kind == "rx" and not (cfg.get("rx_earning_enabled")
                                  and (offer.get("conditions") or {}).get("include_rx")):
        return False, "rx_excluded"
    if line_excluded(line, offer):
        return False, "excluded_product"
    return True, None


def period_start(period: str, now: datetime, offer: dict) -> datetime | None:
    if period == "day":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        d = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return d - timedelta(days=d.weekday())
    if period == "month":
        return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if period == "year":
        return now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    if period == "validity":
        return _aware(offer.get("valid_from")) or datetime(2000, 1, 1, tzinfo=timezone.utc)
    return None


def remaining_allowance(offer: dict, history: list[dict], now: datetime) -> tuple[int | None, str | None]:
    """(πόσα λεπτά επιτρέπονται ακόμη — None = χωρίς όριο, λόγος αν μηδέν). `history` = παλιές ΕΝΕΡΓΕΣ
    απονομές ΑΥΤΗΣ της προσφοράς στον πελάτη [{cents, at}] (οι ακυρωμένες ΔΕΝ μετράνε)."""
    lim = offer.get("limits") or {}
    times = int(lim.get("times_per_contact") or 0)
    if times and len(history) >= times:
        return 0, "times_per_contact"
    cap = lim.get("contact_cap") or {}
    cap_cents = int(cap.get("cents") or 0)
    if cap_cents > 0 and cap.get("period") in CAP_PERIODS:
        start = period_start(cap["period"], now, offer)
        used = sum(int(h.get("cents") or 0) for h in history if _aware(h.get("at")) and _aware(h["at"]) >= start)
        left = max(0, cap_cents - used)
        return left, (None if left else "contact_cap")
    return None, None


def _award_on(lines: list[Line], offer: dict) -> tuple[int, list[dict], str | None]:
    """Ποσό απονομής πάνω στις επιλέξιμες γραμμές + κατανομή ανά γραμμή (αναλογική — χρειάζεται για
    τον ΑΝΑΛΟΓΙΚΟ αντιλογισμό σε επιστροφή)."""
    a = offer.get("award") or {}
    typ = a.get("type")
    value = float(a.get("value") or 0)
    base = sum(l.amount_cents for l in lines)
    if base <= 0 or not lines:
        return 0, [], None
    if typ == "percentage":
        total = round(base * value / 100)
    elif typ == "amount":
        total = int(round(value))
    elif typ == "amount_per_quantity":
        total = int(round(value)) * sum(l.qty for l in lines)
    elif typ == "free_product":
        return 0, [], a.get("free_product_barcode") or None
    else:
        return 0, [], None
    total = max(0, total)
    # αναλογική κατανομή, τα λεπτά που περισσεύουν στη μεγαλύτερη γραμμή
    split, acc = [], 0
    for l in lines:
        c = (base and total * l.amount_cents // base) or 0
        split.append({"idx": l.idx, "cents": c})
        acc += c
    if split and acc != total:
        big = max(range(len(lines)), key=lambda i: lines[i].amount_cents)
        split[big]["cents"] += total - acc
    return total, [s for s in split if s["cents"]], None


def evaluate_purchase(offers: list[dict], lines: list[Line], *, cfg: dict, history: dict[str, list[dict]],
                      now: datetime | None = None, channel: str = "in_store",
                      branch: str | None = None) -> dict:
    """Αξιολόγηση καλαθιού. `history` = {offer_id: [παλιές απονομές]}. Επιστρέφει
    {awards: [OfferResult…], total_cents, skipped: [{offer_id, name, reason}]}."""
    now = _aware(now) or datetime.now(tz=timezone.utc)
    awards: list[OfferResult] = []
    skipped: list[dict] = []
    ordered = sorted((o for o in offers if o.get("type") in PURCHASE_TYPES),
                     key=lambda o: (int(o.get("sort_order") or 0), str(o.get("_id"))))
    for o in ordered:
        oid, name = str(o.get("_id")), o.get("name") or ""
        ok, why = offer_active(o, now)
        if not ok:
            skipped.append({"offer_id": oid, "name": name, "reason": why})
            continue
        cond = o.get("conditions") or {}
        if cond.get("channels") and channel not in cond["channels"]:
            skipped.append({"offer_id": oid, "name": name, "reason": "channel"})
            continue
        if cond.get("branches") and branch not in cond["branches"]:
            skipped.append({"offer_id": oid, "name": name, "reason": "branch"})
            continue
        eligible, reasons = [], set()
        for l in lines:
            good, r = line_eligible(l, o, cfg)
            if not good:
                reasons.add(r)
                continue
            if o["type"] == "products_discount" or (o.get("award") or {}).get("applied_on") == "targeted":
                if not line_targeted(l, o):
                    reasons.add("not_targeted")
                    continue
            eligible.append(l)
        min_cents = int(cond.get("min_purchase_cents") or 0)
        if min_cents and sum(l.amount_cents for l in eligible) < min_cents:
            skipped.append({"offer_id": oid, "name": name, "reason": "min_purchase"})
            continue
        if not eligible:
            skipped.append({"offer_id": oid, "name": name,
                            "reason": "rx_excluded" if reasons == {"rx_excluded"} else "no_eligible_lines"})
            continue
        total, split, free = _award_on(eligible, o)
        if free:
            awards.append(OfferResult(oid, name, 0, [], free_product=free))
            continue
        lim = o.get("limits") or {}
        if int(lim.get("max_per_transaction_cents") or 0) > 0:
            total = min(total, int(lim["max_per_transaction_cents"]))
        left, why = remaining_allowance(o, history.get(oid, []), now)
        if left is not None:
            total = min(total, left)
        if total <= 0:
            skipped.append({"offer_id": oid, "name": name, "reason": why or "zero_award"})
            continue
        if sum(s["cents"] for s in split) != total:        # κόπηκε από όριο → ξανά αναλογικά
            scale = [{"idx": s["idx"], "cents": s["cents"]} for s in split]
            full = sum(s["cents"] for s in scale) or 1
            split, acc = [], 0
            for s in scale:
                c = total * s["cents"] // full
                split.append({"idx": s["idx"], "cents": c})
                acc += c
            if split:
                split[0]["cents"] += total - acc
            split = [s for s in split if s["cents"]]
        awards.append(OfferResult(oid, name, total, split))
    policy = cfg.get("stacking_policy") or "stack_all"
    paid = [a for a in awards if a.cents > 0]
    if policy == "best_only" and len(paid) > 1:
        best = max(paid, key=lambda a: a.cents)
        for a in paid:
            if a is not best:
                skipped.append({"offer_id": a.offer_id, "name": a.name, "reason": "stacking_best_only"})
        awards = [a for a in awards if a.cents == 0 or a is best]
    elif policy == "priority" and len(paid) > 1:
        first = paid[0]                                    # ήδη ταξινομημένες κατά sort_order
        for a in paid[1:]:
            skipped.append({"offer_id": a.offer_id, "name": a.name, "reason": "stacking_priority"})
        awards = [a for a in awards if a.cents == 0 or a is first]
    return {"awards": awards, "total_cents": sum(a.cents for a in awards), "skipped": skipped}


def evaluate_member_event(offers: list[dict], event: str, *, history: dict[str, list[dict]],
                          now: datetime | None = None) -> dict:
    """Εγγραφή / σύσταση / συμπλήρωση προφίλ → σταθερό ποσό (award.type=amount)."""
    now = _aware(now) or datetime.now(tz=timezone.utc)
    awards, skipped = [], []
    for o in offers:
        if o.get("type") != event:
            continue
        oid, name = str(o.get("_id")), o.get("name") or ""
        ok, why = offer_active(o, now)
        if not ok:
            skipped.append({"offer_id": oid, "name": name, "reason": why})
            continue
        cents = int(round(float((o.get("award") or {}).get("value") or 0)))
        lim = o.get("limits") or {}
        hist = history.get(oid, [])
        if hist and not int(lim.get("times_per_contact") or 0):      # γεγονότα μέλους: μία φορά εξ ορισμού
            skipped.append({"offer_id": oid, "name": name, "reason": "times_per_contact"})
            continue
        left, why = remaining_allowance(o, hist, now)
        if left is not None:
            cents = min(cents, left)
        if cents <= 0:
            skipped.append({"offer_id": oid, "name": name, "reason": why or "zero_award"})
            continue
        awards.append(OfferResult(oid, name, cents))
    return {"awards": awards, "total_cents": sum(a.cents for a in awards), "skipped": skipped}


def expires_at(offer: dict, now: datetime) -> datetime | None:
    months = int((offer.get("redemption") or {}).get("expiry_months") or 0)
    return now + timedelta(days=30 * months) if months > 0 else None


REASON_EL = {
    "deleted": "διαγραμμένη", "inactive": "ανενεργή", "not_started": "δεν ξεκίνησε ακόμη",
    "expired": "έληξε", "channel": "άλλο κανάλι πώλησης", "branch": "άλλο φαρμακείο",
    "min_purchase": "κάτω από την ελάχιστη αγορά", "rx_excluded": "μόνο φάρμακα (εκτός επιβράβευσης)",
    "no_eligible_lines": "κανένα προϊόν δεν ταιριάζει", "times_per_contact": "έχει ήδη πάρει τη μέγιστη φορές",
    "contact_cap": "συμπληρώθηκε το όριο ποσού για την περίοδο", "zero_award": "μηδενική απονομή",
    "stacking_best_only": "δόθηκε μόνο η καλύτερη προσφορά", "stacking_priority": "δόθηκε η πρώτη κατά σειρά",
}
