"""Αυτόματη έκδοση παραστατικών (Φάση 3).

Κύκλωμα: κάθε επιτυχής χρέωση → εγγραφή `invoices` (pending) → worker → SoftOne `issue()`
(καταχώρηση + διαβίβαση myDATA + πάροχος + **αποστολή τιμολογίου στον πελάτη από το SoftOne**) →
ACCEPT (findoc/MARK/UID) → status `issued` + κλείδωμα ΑΑΔΕ.

Αρχές:
- Η δημιουργία της εγγραφής στο σημείο χρέωσης είναι **best-effort** — ΔΕΝ κάνει ποτέ raise, ώστε
  να μη σπάει η πληρωμή αν πέσει κάτι.
- Η διαβίβαση είναι **ασύγχρονη** (worker) με retry/backoff, αποσυνδεδεμένη από την πληρωμή.
- Το RxVision ΔΕΝ στέλνει email· το SoftOne στέλνει το παραστατικό στον πελάτη.
- Η χρέωση (κάρτα) = τελικό **σύνολο** → το ΦΠΑ **αφαιρείται** (gross→net), ώστε total == χρέωση.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from pymongo import ReturnDocument

from app.core.db import shared_db
from app.services import softone_service

log = logging.getLogger(__name__)

# ΦΠΑ ανά χώρα φαρμακείου (GR 24%, CY 19%).
VAT_BY_COUNTRY = {"GR": 24.0, "CY": 19.0}
DEFAULT_VAT = 24.0
MAX_ATTEMPTS = 6           # μετά → status "failed" (χειροκίνητο retry από admin)
UNMAPPED_RETRY_MIN = 10    # παραστατικό χωρίς είδος SoftOne: ξαναελέγχεται, ΧΩΡΙΣ να μετρά ως προσπάθεια
# Χρεώσεις χωρίς δικό τους item_key → σταθερό κλειδί στη λίστα «Είδη SoftOne»
_FIXED_KEYS = {"eshop_fees": "eshop_fees", "seats": "seats"}
BATCH = 25                 # πόσα pending ανά τρέξιμο worker

KIND_LABELS = {
    "subscription": "Συνδρομή RxVision (πρώτη περίοδος)",
    "renewal": "Ανανέωση συνδρομής RxVision",
    "upgrade": "Αναβάθμιση πακέτου RxVision",
    "topup": "Αγορά credits μηνυμάτων RxVision",
    "ai_credits": "Αγορά AI credits RxVision",
    "extra": "Χρεώσιμη δυνατότητα RxVision",
    "sponsor": "Χορηγία συνδρομής RxVision",
}


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def fmt_d(d) -> str:
    """Ημερομηνία παραστατικού: ΗΗ/ΜΜ/ΕΕΕΕ."""
    return d.strftime("%d/%m/%Y") if hasattr(d, "strftime") else ""


def eur(cents: int) -> str:
    """Ποσό σε κείμενο παραστατικού: 25 € / 110,36 €."""
    v = int(cents or 0) / 100
    return (f"{v:.0f} €" if v == int(v) else f"{v:.2f} €".replace(".", ","))


def cycle_el(cycle: str | None) -> str:
    return "ετήσια" if cycle == "yearly" else "μηνιαία"


def _split_gross(gross_cents: int, rate: float) -> tuple[int, int]:
    """gross (ΦΠΑ-inclusive) → (net_cents, vat_cents). Το total παραμένει ΠΑΝΤΑ == gross (η χρέωση)."""
    net = round(gross_cents / (1 + rate / 100))
    return net, gross_cents - net


def gross_from_price(price_cents: int, includes_vat: bool, country: str | None = "GR") -> int:
    """Ποσό ΜΕ ΦΠΑ που ΧΡΕΩΝΕΤΑΙ. Αν οι τιμές είναι καθαρές (includes_vat=False) → προσθέτει ΦΠΑ
    χώρας· αν ήδη περιλαμβάνουν ΦΠΑ → επιστρέφει ως έχει. Ενιαία πηγή αλήθειας για κάθε χρέωση."""
    price = int(price_cents or 0)
    if includes_vat or price <= 0:
        return price
    rate = VAT_BY_COUNTRY.get(country or "GR", DEFAULT_VAT)
    return round(price * (1 + rate / 100))


def _customer_from_tenant(tenant: dict) -> dict:
    """Στοιχεία πελάτη για το παραστατικό (snapshot). Country top-level, τα υπόλοιπα από billing_profile."""
    bp = (tenant or {}).get("billing_profile") or {}
    return {
        "afm": (bp.get("afm") or "").strip(),
        "name": bp.get("name") or tenant.get("name") or "",
        "doy": bp.get("doy") or "",
        "address": bp.get("address") or "",
        "city": bp.get("city") or "",
        "zip": bp.get("postal_code") or "",
        "country": tenant.get("country") or "GR",
        "email": bp.get("billing_email") or bp.get("email") or "",
        "phone": bp.get("phone") or "",
    }


async def _resolve_email(db, tenant: dict) -> str:
    """Email παραλήπτη (για να στείλει το SoftOne): billing_email → email → owner user."""
    c = _customer_from_tenant(tenant)
    if c["email"]:
        return c["email"]
    owner = await db["users"].find_one({"tenant_id": tenant["_id"]}, sort=[("created_at", 1)])
    return (owner or {}).get("email", "") or ""


async def _next_number(db, series: str) -> int:
    """Ατομικός μετρητής ανά σειρά (αποφεύγει το race του max()+1). Ο επίσημος αριθμός έρχεται
    από το SoftOne (`aa`)· αυτός είναι εσωτερικός για ταξινόμηση/αναφορά."""
    doc = await db["counters"].find_one_and_update(
        {"_id": f"invoice_number:{series}"}, {"$inc": {"seq": 1}},
        upsert=True, return_document=ReturnDocument.AFTER)
    return int(doc.get("seq", 1))


def payment_status(inv: dict) -> str:
    """ΕΝΑΣ ορισμός (adminpanel ΚΑΙ πελάτης): paid = επιβεβαιωμένη χρέωση· settled = χειροκίνητο «εξοφλημένο»·
    unverified = συναλλαγή που ο πάροχος (Viva/Revolut) ΔΕΝ επιβεβαιώνει (ποσό/είδος)· αλλιώς unpaid."""
    pay = inv.get("payment") or {}
    if inv.get("settled"):
        return "settled"
    if pay.get("transaction_id"):
        if pay.get("provider") not in _VERIFIED_PROVIDERS or pay.get("verified") is True:
            return "paid"
        return "unverified"
    return "unpaid"


_METHOD_EL = {"card": "Κάρτα", "iris": "IRIS", "bank": "Τραπεζική κατάθεση", "bank_transfer": "Τραπεζική κατάθεση",
              "alpha": "Κάρτα (Alpha Bank)", "wallet": "Υπόλοιπο λογαριασμού"}
_PROVIDER_EL = {"viva": "Viva", "revolut": "Revolut", "alpha": "Alpha Bank"}


def customer_view(inv: dict) -> dict:
    """Το παραστατικό όπως το βλέπει ο ΠΕΛΑΤΗΣ (Ρυθμίσεις → Χρέωση). Μόνο ό,τι τον αφορά: ΚΑΝΕΝΑ εσωτερικό
    στοιχείο (findoc, σφάλματα, προτιμολόγιο ΠΡΤΙΜ — ο επίσημος αριθμός είναι το ΤΠΥ μετά την έκδοση)."""
    pay = inv.get("payment") or {}
    st = payment_status(inv)
    if st == "settled":
        method, paid_at = "Εξόφληση με κατάθεση/χειροκίνητα", inv.get("settled_at")
    elif st == "paid":
        m = _METHOD_EL.get(str(pay.get("method") or ""), "Κάρτα" if pay.get("transaction_id") else "")
        prov = _PROVIDER_EL.get(str(pay.get("provider") or ""), "")
        method = f"{m} ({prov})" if m and prov else (m or prov)
        paid_at = pay.get("charged_at") or inv.get("created_at")
    else:
        method, paid_at = None, None
    official = inv.get("transformed_number")          # το επίσημο ΤΠΥ της SoftOne (μετά τον μετασχηματισμό)
    return {
        "id": str(inv["_id"]), "number": official, "issued": bool(official),
        "issue_date": inv.get("issue_date"), "description": inv.get("description") or "",
        "billing_cycle": inv.get("billing_cycle"),
        "net_amount": int(inv.get("net_amount") or 0), "vat_rate": inv.get("vat_rate"),
        "vat_amount": int(inv.get("vat_amount") or 0), "total": int(inv.get("total") or 0),
        "payment_status": st, "payment_method": method, "paid_at": paid_at,
        "aade_mark": inv.get("aade_mark"), "aade_qr": inv.get("aade_qr"),
    }


async def list_for_tenant(tenant_id: str, limit: int = 200) -> list[dict]:
    """Τα παραστατικά ΕΝΟΣ φαρμακείου — η ΙΔΙΑ πηγή με το adminpanel (`invoices`), όχι ξεχωριστή λίστα χρεώσεων."""
    if not tenant_id:
        return []
    cur = shared_db()["invoices"].find({"tenant_id": tenant_id}).sort("created_at", -1).limit(limit)
    return [customer_view(i) async for i in cur]


_VERIFIED_PROVIDERS = ("viva", "revolut")    # πάροχοι που ρωτάμε για κάθε «πληρωμένο»


async def payment_proof(provider: str | None, ref: str, gross_cents: int) -> dict:
    """Απόδειξη πληρωμής από τον ΙΔΙΟ τον πάροχο — ΕΝΑ σημείο για Viva και Revolut. Άλλοι → {}."""
    if provider == "viva":
        return await viva_proof(ref, gross_cents)
    if provider == "revolut":
        from app.services import revolut_service
        v = await revolut_service.verify_payment(ref, expected_cents=int(gross_cents))
        return {"verified": bool(v.get("ok")), "verified_amount": v.get("amount_cents"),
                "verify_reason": v.get("reason"), "verified_at": _now()}
    return {}


async def viva_proof(ref: str, gross_cents: int) -> dict:
    """Απόδειξη πληρωμής από την ΙΔΙΑ τη Viva για ένα παραστατικό (viva_service.verify_payment). `ref` είναι
    TransactionId — ή, στις φορτώσεις μονάδων, ο κωδικός παραγγελίας (OrderCode). «Πληρωμένο» ΜΟΝΟ με
    verified=True: ολοκληρωμένη συναλλαγή με ποσό ≥ σύνολο παραστατικού."""
    from app.services import viva_service
    v = await viva_service.verify_payment(ref, expected_cents=int(gross_cents))
    if v.get("reason") == "not_found":
        t = await viva_service.order_paid_transaction(ref)
        if t and t.get("TransactionId"):
            v = await viva_service.verify_payment(str(t["TransactionId"]), order_code=ref,
                                                  expected_cents=int(gross_cents))
    return {"verified": bool(v.get("ok")), "verified_amount": v.get("amount_cents"),
            "verify_reason": v.get("reason"), "verified_at": _now()}


async def reverify_card_invoices(db, *, only_unverified: bool = False) -> list[dict]:
    """Ξαναρωτά τον πάροχο (Viva/Revolut) για κάθε παραστατικό με συναλλαγή και ΑΠΟΘΗΚΕΥΕΙ το αποτέλεσμα.
    Επιστρέφει όσα ΔΕΝ επιβεβαιώνονται. Καλείται από τον νυχτερινό αυτοέλεγχο (και μία φορά για τα παλιά)."""
    flt: dict = {"payment.provider": {"$in": list(_VERIFIED_PROVIDERS)},
                 "payment.transaction_id": {"$nin": [None, ""]}}
    if only_unverified:
        flt["payment.verified"] = {"$ne": True}
    bad = []
    async for inv in db["invoices"].find(flt):  # tenant-ok: πλατφόρμα — παραστατικά RxVision προς φαρμακεία
        proof = await payment_proof(inv["payment"].get("provider"), str(inv["payment"]["transaction_id"]),
                                    int(inv.get("total") or 0))
        if proof["verify_reason"] in ("not_found", "not_finished") and inv.get("payment", {}).get("verified"):
            continue   # προσωρινό σφάλμα δικτύου/παρόχου → μην «ξεπληρώνεις» επιβεβαιωμένο
        await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": {
            **{f"payment.{k}": v for k, v in proof.items()}}})
        if not proof["verified"]:
            bad.append({"invoice": str(inv["_id"]), "tenant_id": inv.get("tenant_id"),
                        "number": inv.get("softone_number") or inv.get("full_number"),
                        "total": inv.get("total"), "paid": proof["verified_amount"],
                        "reason": proof["verify_reason"]})
    return bad


def line_mtrl(mm: dict, key: str | None) -> str | None:
    """MTRL ενός είδους από την αντιστοίχιση SoftOne. Παλιά κλειδιά χωρίς κύκλο ισχύουν ΜΟΝΟ ως μηνιαία·
    αλλιώς το Γενικό είδος (default)."""
    if not key:
        return mm.get("default") or None
    base, _, cyc = key.rpartition(":")
    return (mm.get(key) or (mm.get(base) if cyc == "monthly" and base else None)
            or mm.get("default") or None)


async def subscription_lines(db, tenant_id: str, gross_cents: int, rate: float, mm: dict,
                             at: datetime | None = None, one_pharmacy: bool = False) -> dict | None:
    """ΚΑΝΟΝΑΣ ΙΔΙΟΚΤΗΤΗ (01/12/2026): ό,τι αγόρασε ο πελάτης φαίνεται ΣΩΣΤΑ στο τιμολόγιο — μία γραμμή
    ανά είδος (πακέτο, κάθε πρόσθετο, επέκταση διατήρησης, επιπλέον χρήστες, SLA), καθεμία με το δικό της
    είδος SoftOne. Πριν: ΜΙΑ γραμμή «Συνδρομή Growth» 114 € ενώ το Growth κοστίζει 59 € (+ Connect 30 € +
    Σύμβουλος 25 €) — και όλο το ποσό πήγαινε στο είδος του πακέτου.

    Πηγή = ο ΙΔΙΟΣ υπολογισμός με τη χρέωση (billing_service.package_price + recurring_extras). Ό,τι
    χρεώθηκε ΛΙΓΟΤΕΡΟ από το άθροισμα (προσφορά, χορηγός, κουπόνι) γίνεται έκπτωση συνόλου, ώστε το
    παραστατικό να ισούται ΑΚΡΙΒΩΣ με τη χρέωση. Αν χρεώθηκε ΠΕΡΙΣΣΟΤΕΡΟ από όσα εξηγούν οι γραμμές,
    επιστρέφει None (ο καλών κρατά τη μονή γραμμή) — ποτέ παραστατικό με γραμμές που δεν αθροίζουν."""
    from app.services.billing_service import package_price, recurring_extras
    sub = await db["subscriptions"].find_one({"tenant_id": tenant_id})
    if not sub or not sub.get("plan"):
        return None
    pkg = await db["packages"].find_one({"_id": sub["plan"]}) or {}
    cycle = sub.get("billing_cycle") or "monthly"
    yearly = cycle == "yearly"
    lbl = "ετήσια" if yearly else "μηνιαία"
    at = at or _now()
    base = int(package_price(sub, pkg, cycle, at) or 0)
    ex = await recurring_extras(db, sub, pkg, yearly, at=at)
    # Δίκτυο φαρμακείων: ίδια είδη για όλα → ποσότητα × πλήθος (network_service)
    from app.services.network_service import count as _net_count
    nf = 1 if one_pharmacy else _net_count(sub)     # ξεχωριστό παραστατικό ανά φαρμακείο → ένα φαρμακείο
    lines: list[dict] = [{"key": f"pkg:{sub['plan']}:{cycle}", "qty": 1, "amount": base,
                          "description": f"Συνδρομή RxVision «{pkg.get('name') or sub['plan']}» ({lbl})"}]
    for x in ex.get("lines") or []:
        amt = int(x.get("amount") or 0)
        if amt <= 0:
            continue
        k = x.get("kind")
        if k == "addon":
            lines.append({"key": f"addon:{x['key']}:{cycle}", "qty": 1, "amount": amt,
                          "description": f"Πρόσθετο RxVision «{x.get('name')}» ({lbl})"})
        elif k == "seats":
            n = int(x.get("qty") or 1) or 1
            lines.append({"key": "seats", "qty": n, "amount": amt,
                          "description": f"Επιπλέον χρήστες RxVision ({lbl})"})
        elif k == "retention":
            lines.append({"key": "retention", "qty": 1, "amount": amt,
                          "description": f"Επέκταση διατήρησης δεδομένων ({lbl})"})
        elif k == "sla":
            lines.append({"key": "sla", "qty": 1, "amount": amt, "description": f"{x.get('label')} ({lbl})"})
        else:
            return None                      # άγνωστο είδος χρέωσης → καλύτερα μονή γραμμή παρά λάθος
    if nf > 1:
        from app.services.network_service import seats_cost
        seat_total, seat_rows = await seats_cost(db, sub, pkg, yearly)
        lines = [ln for ln in lines if ln["key"] != "seats"]       # θέσεις: ανά φαρμακείο, όχι × πλήθος
        for ln in lines:
            ln["qty"], ln["amount"] = ln["qty"] * nf, ln["amount"] * nf
        lines[0]["description"] += f" — δίκτυο {nf} φαρμακείων"
        if seat_total:
            lines.append({"key": "seats", "qty": sum(r["extra"] for r in seat_rows), "amount": seat_total,
                          "description": f"Επιπλέον χρήστες RxVision στα φαρμακεία του δικτύου ({lbl})"})
    net, _vat = _split_gross(int(gross_cents), rate)
    subtotal = sum(ln["amount"] for ln in lines)
    disc = subtotal - net
    if disc < -2:                            # χρεώθηκε περισσότερο απ' όσα εξηγούν οι γραμμές
        return None
    if -2 <= disc < 0:                       # στρογγυλοποίηση ΦΠΑ (λεπτά) → στη γραμμή του πακέτου
        lines[0]["amount"] -= disc
        subtotal, disc = net, 0
    out = []
    for ln in lines:
        qty = float(ln["qty"])
        out.append({"description": ln["description"], "item_key": ln["key"], "mtrl": line_mtrl(mm, ln["key"]),
                    "qty": qty, "unit_net": round(ln["amount"] / qty), "vat_rate": rate,
                    "disc_kind": "pct", "disc_value": 0.0,
                    "gross": ln["amount"], "discount": 0, "net": ln["amount"]})
    return {"lines": out, "subtotal_net": subtotal,
            "discount": {"kind": "amount", "value": disc, "amount": disc} if disc else None}


async def reitemize(db, invoice_id) -> dict:
    """Παραστατικό συνδρομής/ανανέωσης που ΔΕΝ έχει εκδοθεί ακόμη, με μία γραμμή → αναλυτικές γραμμές
    (subscription_lines). Ποτέ σε εκδοθέν (findoc/MARK) — εκείνο διορθώνεται μόνο με πιστωτικό."""
    inv = await db["invoices"].find_one({"_id": invoice_id})
    if not inv or inv.get("kind") not in ("subscription", "renewal"):
        return {"ok": False, "reason": "not_subscription"}
    if inv.get("softone_findoc") or inv.get("aade_mark") or inv.get("status") == "issued":
        return {"ok": False, "reason": "already_issued"}
    if inv.get("lines"):
        return {"ok": False, "reason": "already_itemized"}
    mm = (await softone_service.platform_config()).get("mtrl_map") or {}
    it = await subscription_lines(db, inv["tenant_id"], int(inv.get("total") or 0),
                                  float(inv.get("vat_rate") or DEFAULT_VAT), mm, at=inv.get("created_at"))
    if not it:
        return {"ok": False, "reason": "lines_do_not_add_up"}
    await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": {
        **it, "mtrl": it["lines"][0]["mtrl"] or inv.get("mtrl"), "updated_at": _now()}})
    return {"ok": True, "lines": [(ln["description"], ln["net"]) for ln in it["lines"]],
            "discount": (it.get("discount") or {}).get("amount", 0)}


async def create_subscription_invoices(*, tenant_id: str, kind: str, gross_cents: int,
                                       description: str | None = None, payment: dict | None = None) -> list:
    """Παραστατικό(ά) συνδρομής/ανανέωσης. Δίκτυο με «ξεχωριστό παραστατικό ανά φαρμακείο» (Φάση 2) →
    η ΜΙΑ χρέωση μοιράζεται σε N παραστατικά, ένα στο ΑΦΜ κάθε φαρμακείου (network_service.invoice_parties).
    Αλλιώς ΕΝΑ, όπως πάντα. Μοιρασιά: ίσα μερίδια· τα λεπτά που περισσεύουν πάνε στο κεντρικό, ώστε
    το άθροισμα των παραστατικών = ΑΚΡΙΒΩΣ η χρέωση."""
    from app.services.network_service import invoice_parties
    parties = await invoice_parties(shared_db(), tenant_id)
    if not parties:
        d = await create_for_payment(tenant_id=tenant_id, kind=kind, gross_cents=gross_cents,
                                     description=description, payment=payment)
        return [d] if d else []
    n = len(parties)
    share, rest = divmod(int(gross_cents), n)
    out = []
    for i, pt in enumerate(parties):
        g = share + (rest if pt["head"] else 0)
        desc = (description or KIND_LABELS.get(kind, "Υπηρεσία RxVision"))
        if pt.get("label"):
            desc = f"{desc} — φαρμακείο «{pt['label']}»"
        d = await create_for_payment(tenant_id=tenant_id, kind=kind, gross_cents=g, description=desc,
                                     payment=payment, customer=pt["customer"], ref_suffix=f"#{pt['n']}",
                                     one_pharmacy=True, network_size=n)
        if d:
            out.append(d)
    return out


async def create_for_payment(*, tenant_id: str, kind: str, gross_cents: int,
                             description: str | None = None, payment: dict | None = None,
                             series: str | None = None, item_key: str | None = None,
                             customer: dict | None = None, ref_suffix: str = "",
                             one_pharmacy: bool = False, network_size: int = 0,
                             lines: list[dict] | None = None) -> dict | None:
    """Δημιουργεί εγγραφή `invoices` (pending) για μια ΕΠΙΤΥΧΗ χρέωση. Idempotent στο payment ref.
    Best-effort — δεν κάνει raise (καλείται στο hot path της πληρωμής)."""
    try:
        gross = int(gross_cents or 0)
        if gross <= 0:
            return None
        db = shared_db()
        pay = payment or {}
        txn = (pay.get("transaction_id") or "").strip()

        # Δωρεάν πελάτης (χαρακτηρισμένος στη συνδρομή) → ΚΑΝΕΝΑ παραστατικό.
        sub = await db["subscriptions"].find_one({"tenant_id": tenant_id},
              {"complimentary": 1, "plan": 1, "started_at": 1, "current_period_end": 1, "billing_cycle": 1,
               "network_count": 1})
        if sub and sub.get("complimentary"):
            log.info("invoice skipped — complimentary tenant: %s (%s)", tenant_id, kind)
            return None

        # idempotency: ένα παραστατικό ανά (kind, transaction) — αντέχει webhook retries
        if txn:
            existing = await db["invoices"].find_one({"source_ref": f"{kind}:{txn}{ref_suffix}"})
            if existing:
                return existing

        tenant = await db["tenants"].find_one({"_id": tenant_id})
        if not tenant:
            log.warning("invoice: tenant %s not found — skip", tenant_id)
            return None
        own = _customer_from_tenant(tenant)
        if not own["email"]:
            own["email"] = await _resolve_email(db, tenant)
        # δίκτυο με ξεχωριστό παραστατικό: λήπτης = το ΑΛΛΟ φαρμακείο (το δικό του ΑΦΜ)· email του κεντρικού
        customer = {**own, **{k: v for k, v in customer.items() if v}} if customer else own
        rate = VAT_BY_COUNTRY.get(customer["country"], DEFAULT_VAT)
        net, vat = _split_gross(gross, rate)

        cfg = await softone_service.platform_config()
        series = series or cfg.get("series") or "Α"
        # SoftOne MTRL (είδος) από την κεντρική αντιστοίχιση· subscription/renewal/upgrade → pkg:<plan>·
        # αλλιώς το item_key του caller (credit:/addon:/ai/retention)· fallback → default (αλλιώς η JS
        # χρησιμοποιεί το δικό της CFG.SERVICE_MTRL) → το παραστατικό δεν σπάει ποτέ.
        mm = cfg.get("mtrl_map") or {}
        ik = item_key
        if not ik and kind in ("subscription", "renewal", "upgrade") and sub and sub.get("plan"):
            ik = f"pkg:{sub['plan']}"
        # ΚΥΚΛΟΣ ΧΡΕΩΣΗΣ: πακέτα & πρόσθετα έχουν ΧΩΡΙΣΤΟ είδος SoftOne για μηνιαία/ετήσια (02/10/2026 —
        # πριν, ετήσια συνδρομή πήγαινε στο ίδιο είδος με τη μηνιαία). Ετήσια ΧΩΡΙΣ ετήσιο κωδικό → γενικό
        # είδος (default), ΠΟΤΕ το μηνιαίο. Τα παλιά κλειδιά χωρίς κύκλο ισχύουν μόνο ως μηνιαία.
        cycle = (sub or {}).get("billing_cycle") or "monthly"
        mtrl = None
        if ik and ik.split(":")[0] in ("pkg", "addon") and ik.count(":") == 1:
            mtrl = mm.get(f"{ik}:{cycle}") or (mm.get(ik) if cycle == "monthly" else None)
            ik = f"{ik}:{cycle}"
            description = description or KIND_LABELS.get(kind, "Υπηρεσία RxVision")
            if "(ετήσια)" not in description and "(μηνιαία)" not in description:
                description = f"{description} ({'ετήσια' if cycle == 'yearly' else 'μηνιαία'})"
        else:
            ik = ik or _FIXED_KEYS.get(kind)
            mtrl = mm.get(ik or "")
        mtrl = mtrl or mm.get("default") or None
        now = _now()
        number = await _next_number(db, series)
        blocked = None if customer["afm"] else "missing_afm"
        # ΑΙΤΙΟΛΟΓΙΑ = περίοδος συνδρομής (για subscription/renewal/upgrade) → SoftOne COMMENTS
        comments = ""
        if kind in ("subscription", "renewal", "upgrade") and sub:
            _f = lambda d: d.strftime("%d/%m/%Y") if hasattr(d, "strftime") else ""  # noqa: E731
            st, en = sub.get("started_at"), sub.get("current_period_end")
            if en:
                comments = "Πώληση από το site του RxVision - Περίοδος: " + (f"{_f(st)} έως " if st else "έως ") + _f(en)
            _n = int((sub or {}).get("network_count") or 1)
            if _n > 1 and comments and not one_pharmacy:   # δίκτυο: ΕΝΑ παραστατικό για όλα τα φαρμακεία
                comments += f" - Δίκτυο {_n} φαρμακείων"
            elif one_pharmacy and comments and network_size > 1:
                comments += f" - Ένα από τα {network_size} φαρμακεία του δικτύου"
        doc = {
            "tenant_id": tenant_id, "tenant_name": tenant.get("name"),
            "auto": True, "kind": kind, "doc_type": "ΤΠΥ", "series": series, "number": number,
            "issue_date": now.date().isoformat(),
            "description": description or KIND_LABELS.get(kind, "Υπηρεσία RxVision"),
            "comments": comments,
            "net_amount": net, "vat_rate": rate, "vat_amount": vat, "total": gross,
            "mtrl": mtrl, "item_key": ik, "billing_cycle": cycle,
            "customer": customer,
            "payment": {"method": pay.get("method"), "provider": pay.get("provider"),
                        "transaction_id": txn or None,
                        **(await payment_proof(pay.get("provider"), txn, gross) if txn else {})},
            "source_ref": (f"{kind}:{txn}{ref_suffix}" if txn
                           else f"{kind}:{tenant_id}:{int(now.timestamp())}{ref_suffix}"),
            "status": "blocked" if blocked else "pending", "blocked_reason": blocked,
            "attempts": 0, "last_error": None, "next_attempt_at": now,
            "aade_status": "not_transmitted", "aade_mark": None, "aade_transmitted_at": None,
            "softone_findoc": None, "mydata_uid": None, "mydata_aa": None,
            "created_at": now, "updated_at": now, "issued_at": None,
        }
        # Ρητές γραμμές από τον καλούντα (π.χ. προσθήκη φαρμακείων στο δίκτυο, αναλογικά): {key, description,
        # unit (καθαρό/μονάδα), qty}. Τα λεπτά στρογγυλοποίησης πάνε στην 1η γραμμή → άθροισμα = καθαρό χρέωσης.
        if lines:
            out_l = []
            for ln in lines:
                qty = float(ln.get("qty") or 1)
                unit = int(ln.get("unit") or 0)
                out_l.append({"description": ln.get("description") or "", "item_key": ln.get("key"),
                              "mtrl": line_mtrl(mm, ln.get("key")), "qty": qty, "unit_net": unit,
                              "vat_rate": rate, "disc_kind": "pct", "disc_value": 0.0,
                              "gross": round(unit * qty), "discount": 0, "net": round(unit * qty)})
            resid = net - sum(x["net"] for x in out_l)
            if out_l and abs(resid) <= 100:
                out_l[0]["net"] += resid
                out_l[0]["gross"] += resid
                out_l[0]["unit_net"] = round(out_l[0]["net"] / out_l[0]["qty"])
                doc.update({"lines": out_l, "subtotal_net": net, "discount": None,
                            "mtrl": out_l[0]["mtrl"] or doc["mtrl"]})
            else:
                log.warning("invoice explicit lines do not add up (tenant=%s, resid=%s) — single line", tenant_id, resid)
        # Συνδρομή/ανανέωση: ΑΝΑΛΥΤΙΚΑ ό,τι αγόρασε (πακέτο + πρόσθετα + χρήστες…) — subscription_lines
        if kind in ("subscription", "renewal") and not lines:
            try:
                itemized = await subscription_lines(db, tenant_id, gross, rate, mm, one_pharmacy=one_pharmacy)
            except Exception:  # noqa: BLE001 — ποτέ δεν χάνεται παραστατικό· μένει η μονή γραμμή
                log.exception("invoice itemize failed (tenant=%s) — single line", tenant_id)
                itemized = None
            if itemized:
                doc.update(itemized)
                doc["mtrl"] = itemized["lines"][0]["mtrl"] or doc["mtrl"]
            else:
                log.warning("invoice NOT itemized (tenant=%s kind=%s €%.2f) — single line", tenant_id, kind,
                            gross / 100)
        res = await db["invoices"].insert_one(doc)
        doc["_id"] = res.inserted_id
        log.info("invoice queued: %s/%s €%.2f tenant=%s%s", kind, series, gross / 100, tenant_id,
                 " [BLOCKED: missing AFM]" if blocked else "")
        return doc
    except Exception:  # noqa: BLE001 — best-effort, ποτέ δεν σπάει την πληρωμή
        log.exception("invoice create_for_payment failed (kind=%s tenant=%s)", kind, tenant_id)
        return None


async def create_for_sponsor(*, sponsor: dict, gross_cents: int, source_ref: str, description: str,
                             comments: str = "", package: str | None = None,
                             cycle: str | None = None) -> dict | None:
    """Παραστατικό ΣΤΟΝ ΧΟΡΗΓΟ (όχι σε φαρμακείο) για μια επιβεβαιωμένη ενεργοποίηση ειδικής
    προσφοράς. Επί πιστώσει: δεν υπάρχει χρέωση κάρτας — η εξόφληση σημειώνεται στο παραστατικό
    (`settled`), όπως σε κάθε τραπεζική κατάθεση. Idempotent στο `source_ref`. Best-effort.

    Είδος SoftOne: `sponsor` (adminpanel → SoftOne → Είδη → «Χορηγία συνδρομής»)· αν δεν έχει
    οριστεί, το ετήσιο είδος του πακέτου, αλλιώς το default — ίδια σειρά με κάθε άλλο παραστατικό."""
    try:
        gross = int(gross_cents or 0)
        if gross <= 0:
            return None
        db = shared_db()
        existing = await db["invoices"].find_one({"source_ref": source_ref})
        if existing:
            return existing
        customer = {"afm": (sponsor.get("afm") or "").strip(), "name": sponsor.get("name") or "",
                    "doy": sponsor.get("doy") or "", "address": sponsor.get("address") or "",
                    "city": sponsor.get("city") or "", "zip": sponsor.get("postal_code") or "",
                    "country": sponsor.get("country") or "GR", "email": sponsor.get("email") or "",
                    "phone": sponsor.get("phone") or ""}
        rate = VAT_BY_COUNTRY.get(customer["country"], DEFAULT_VAT)
        net, vat = _split_gross(gross, rate)
        cfg = await softone_service.platform_config()
        series = cfg.get("series") or "Α"
        mm = cfg.get("mtrl_map") or {}
        cyc = cycle or "yearly"
        mtrl = (mm.get("sponsor") or (mm.get(f"pkg:{package}:{cyc}") if package else None)
                or mm.get("default") or None)
        now = _now()
        doc = {
            "tenant_id": None, "sponsor_id": sponsor["_id"], "tenant_name": f"Χορηγός: {sponsor.get('name') or ''}",
            "auto": True, "kind": "sponsor", "doc_type": "ΤΠΥ", "series": series,
            "number": await _next_number(db, series), "issue_date": now.date().isoformat(),
            "description": description, "comments": comments,
            "net_amount": net, "vat_rate": rate, "vat_amount": vat, "total": gross,
            "mtrl": mtrl, "item_key": "sponsor", "billing_cycle": cyc, "customer": customer,
            "payment": {"method": "bank_transfer", "provider": None, "transaction_id": None, "terms": "credit"},
            "source_ref": source_ref,
            "status": "pending" if customer["afm"] else "blocked",
            "blocked_reason": None if customer["afm"] else "missing_afm",
            "attempts": 0, "last_error": None, "next_attempt_at": now,
            "aade_status": "not_transmitted", "aade_mark": None, "aade_transmitted_at": None,
            "softone_findoc": None, "mydata_uid": None, "mydata_aa": None,
            "created_at": now, "updated_at": now, "issued_at": None,
        }
        res = await db["invoices"].insert_one(doc)
        doc["_id"] = res.inserted_id
        log.info("sponsor invoice queued: %s €%.2f sponsor=%s", source_ref, gross / 100, sponsor["_id"])
        return doc
    except Exception:  # noqa: BLE001 — best-effort
        log.exception("invoice create_for_sponsor failed (%s)", source_ref)
        return None


def _build_payload(inv: dict) -> dict:
    """Χαρτογράφηση invoice doc → JS Bridge Contract που περιμένει η SoftOne JS συνάρτηση.
    `net` σε ευρώ (float, όχι cents)· το clientID/appId τα βάζει μόνο του το `softone_service.issue()`.
    Πολυγραμμικό: αν το παραστατικό έχει `lines`, τις στέλνει όλες· αλλιώς μονή γραμμή (legacy)."""
    c = lambda x: round((x or 0) / 100, 2)  # noqa: E731 — cents → euros (2 δεκαδικά)
    lines = inv.get("lines") or []
    if lines:
        # έκπτωση συνόλου κατανεμημένη αναλογικά στις γραμμές (ώστε το άθροισμα καθαρών = τελικό net)
        hdisc = int((inv.get("discount") or {}).get("amount") or 0)
        subtotal = int(inv.get("subtotal_net") or sum(int(ln.get("net") or 0) for ln in lines)) or 0
        out_lines = []
        remaining = hdisc
        n = len(lines)
        for i, ln in enumerate(lines):
            line_net = int(ln.get("net") or 0)                 # καθαρή γραμμής μετά την έκπτωση γραμμής
            share = (round(line_net * hdisc / subtotal) if i < n - 1 else remaining) if (subtotal and hdisc) else 0
            remaining -= share
            final_net = line_net - share                       # καθαρή μετά ΚΑΙ την έκπτωση συνόλου
            qty = float(ln.get("qty") or 1) or 1
            gross = int(ln.get("gross") or line_net)
            out_lines.append({
                "description": ln.get("description", ""),
                "mtrl": ln.get("mtrl"),
                "qty": qty,
                "unit_net": round(final_net / qty / 100, 4),   # τιμή μονάδας (μετά εκπτώσεις) → PRICE
                "net": c(final_net),                           # καθαρή αξία γραμμής (μετά εκπτώσεις) → LINEVAL
                "gross": c(gross),                             # μικτή αξία γραμμής προ έκπτωσης
                "discount": c(gross - final_net),              # συνολική έκπτωση γραμμής (γραμμής + μερίδιο συνόλου)
                "vat_rate": ln.get("vat_rate", DEFAULT_VAT),
            })
    else:
        net = int(inv.get("net_amount", 0) or 0)
        out_lines = [{
            "description": inv.get("description", ""),
            "mtrl": inv.get("mtrl"),
            "qty": 1, "unit_net": c(net), "net": c(net), "gross": c(net), "discount": 0.0,
            "vat_rate": inv.get("vat_rate", DEFAULT_VAT),
        }]
    return {
        "ref": str(inv["_id"]),
        "kind": inv.get("kind"),
        # ΟΧΙ αριθμός & ΟΧΙ ημερομηνία: το παραστατικό το ΕΚΔΙΔΕΙ η SoftOne — δίνει τον επόμενο διαθέσιμο
        # αριθμό της σειράς με την ημερομηνία έκδοσης και μας τα επιστρέφει (ack: number/series).
        # Ο δικός μας `number` είναι εσωτερικός. Στέλνοντάς τα, ένα παραστατικό που έμεινε πίσω
        # (ΤΠΥ «7002-3», 14/09) απορριπτόταν για πάντα: «Έχει καταχωρηθεί παραστατικό σε μεταγενέστερη
        # ημερομηνία με μικρότερο αριθμό σειράς» (02/10/2026).
        "series": inv.get("series"),
        "doc_type": inv.get("doc_type"),
        "comments": inv.get("comments") or inv.get("description") or "",   # ΑΙΤΙΟΛΟΓΙΑ (π.χ. περίοδος συνδρομής)
        "customer": inv.get("customer") or {},
        "lines": out_lines,
        "totals": {"net": c(inv.get("net_amount")), "vat": c(inv.get("vat_amount")),
                   "total": c(inv.get("total")), "discount": c((inv.get("discount") or {}).get("amount"))},
        # ΜΟΝΟ ό,τι χρειάζεται η SoftOne. Τα πεδία επαλήθευσης Viva (verified_at = ημερομηνία) έσπαγαν
        # τη μετατροπή σε JSON → «connect_error:TypeError» σε ΚΑΘΕ αποστολή από 06/10/2026.
        "payment": {k: (inv.get("payment") or {}).get(k) for k in ("method", "provider", "transaction_id")},
    }


async def ensure_mtrl(db, inv: dict) -> dict:
    """Παραστατικό ΧΩΡΙΣ είδος SoftOne (MTRL) — γιατί το είδος δεν είχε αντιστοιχιστεί όταν δημιουργήθηκε —
    ξαναψάχνει την ΤΡΕΧΟΥΣΑ αντιστοίχιση πριν σταλεί. Χωρίς αυτό, η συμπλήρωση του MTRL στο adminpanel δεν
    βοηθούσε τα ήδη εκκρεμή: η SoftOne συνέχιζε «Δεν υπάρχει το πεδίο Υλικό» (21/10/2026)."""
    ik = inv.get("item_key") or ""
    if inv.get("lines") and any(not ln.get("mtrl") for ln in inv["lines"]):
        mm = (await softone_service.platform_config()).get("mtrl_map") or {}
        lines = [{**ln, "mtrl": ln.get("mtrl") or (line_mtrl(mm, ln.get("item_key")) if ln.get("item_key") else None)}
                 for ln in inv["lines"]]
        if lines != inv["lines"]:
            await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": {"lines": lines}})
            inv = {**inv, "lines": lines}
    if inv.get("mtrl"):
        return inv
    mm = (await softone_service.platform_config()).get("mtrl_map") or {}
    mtrl = ((mm.get(ik) or (mm.get(ik.rsplit(":", 1)[0]) if ik.endswith(":monthly") else None)) if ik else None) \
        or mm.get(_FIXED_KEYS.get(inv.get("kind") or "", "")) or mm.get("default")
    if mtrl:
        await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": {"mtrl": mtrl}})
        inv = {**inv, "mtrl": mtrl}
    return inv


async def _issue_one(db, inv: dict) -> bool:
    """Στέλνει ΕΝΑ invoice στο SoftOne· ενημερώνει την εγγραφή (issued ή retry/backoff)."""
    inv = await ensure_mtrl(db, inv)
    now = _now()
    missing_line = next((ln for ln in inv.get("lines") or [] if not ln.get("mtrl")), None)
    if missing_line:
        await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": {
            "status": "pending", "next_attempt_at": now + timedelta(minutes=UNMAPPED_RETRY_MIN),
            "last_error": f"Λείπει είδος SoftOne για «{missing_line.get('item_key') or missing_line.get('description')}»: "
                          "adminpanel → SoftOne → Είδη (ή Γενικό είδος). Θα σταλεί μόνο του.",
            "updated_at": now}})
        return False
    if not inv.get("mtrl"):
        # ΧΩΡΙΣ είδος SoftOne η αποστολή αποτυγχάνει ΠΑΝΤΑ («Δεν υπάρχει το πεδίο Υλικό») και έκαιγε τις
        # προσπάθειες ως «Απέτυχε». Τώρα: περιμένει χωρίς να χρεώνει προσπάθεια, με σαφές μήνυμα, και
        # φεύγει ΜΟΝΟ του μόλις γίνει η αντιστοίχιση (10/11/2026).
        await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": {
            "status": "pending", "next_attempt_at": now + timedelta(minutes=UNMAPPED_RETRY_MIN),
            "last_error": f"Λείπει είδος SoftOne για «{inv.get('item_key') or inv.get('kind')}»: "
                          "adminpanel → SoftOne → Είδη (ή Γενικό είδος). Θα σταλεί μόνο του.",
            "updated_at": now}})
        return False
    payload = _build_payload(inv)
    # IDEMPOTENCY (ΞΕΧΩΡΙΣΤΗ κλήση): ρώτα πρώτα αν υπάρχει ΗΔΗ doc με αυτό το ref (POSGUID). Αυτό ΠΡΕΠΕΙ
    # να γίνεται σε άλλη κλήση από την έκδοση — το X.SQL στο ίδιο context με το CreateObj χαλάει το MTRL.
    # Έτσι, μετά από timeout όπου το SoftOne είχε ήδη φτιάξει το doc, το retry το ΒΡΙΣΚΕΙ → κανένα διπλό.
    if payload.get("ref"):
        found = await softone_service.issue({**payload, "mode": "find"})
        if found.get("ok") and found.get("findoc"):
            await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": {
                "status": "issued", "softone_findoc": found.get("findoc"),
                "aade_mark": found.get("mark"), "mydata_uid": found.get("uid"), "mydata_aa": found.get("aa"),
                "aade_status": "transmitted", "aade_transmitted_at": now,
                "issued_at": now, "last_error": None, "updated_at": now}})
            log.info("invoice already in SoftOne (idempotent): %s findoc=%s", inv["_id"], found.get("findoc"))
            return True
    r = await softone_service.issue(payload)
    if r.get("ok"):
        await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": {
            "status": "issued", "softone_findoc": r.get("findoc"),
            "aade_mark": r.get("mark"), "mydata_uid": r.get("uid"), "mydata_aa": r.get("aa"),
            "aade_status": "transmitted", "aade_transmitted_at": now,
            "issued_at": now, "last_error": None, "updated_at": now}})
        log.info("invoice issued: %s findoc=%s mark=%s", inv["_id"], r.get("findoc"), r.get("mark"))
        return True
    attempts = int(inv.get("attempts", 0)) + 1
    backoff_min = 5                                  # σταθερό retry κάθε 5 λεπτά (έως MAX_ATTEMPTS)
    status = "failed" if attempts >= MAX_ATTEMPTS else "pending"
    await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": {
        "attempts": attempts, "last_error": str(r.get("error"))[:300], "status": status,
        "next_attempt_at": now + timedelta(minutes=backoff_min), "updated_at": now}})
    log.warning("invoice issue failed: %s err=%s attempt=%s→%s", inv["_id"], r.get("error"),
                attempts, status)
    return False


async def process_pending() -> dict:
    """Worker body: pending & ώριμα (next_attempt_at) invoices → SoftOne. Off μέχρι να ενεργοποιηθεί
    το auto_invoicing στο adminpanel ΚΑΙ να έχει ανέβει η JS του SoftOne (js_endpoint)."""
    db = shared_db()
    cfg = await softone_service.platform_config()
    if not softone_service.is_configured(cfg):
        return {"skipped": "softone_not_configured"}
    if not (cfg.get("js_endpoint") or "").strip():
        return {"skipped": "no_js_endpoint"}
    now = _now()
    issued = failed = 0
    # Τα ΧΕΙΡΟΚΙΝΗΤΑ παραστατικά (auto != True) στέλνονται πάντα (ρητή ενέργεια admin)· τα ΑΥΤΟΜΑΤΑ
    # (από χρεώσεις) μόνο όταν είναι ON το master switch «Αυτόματη έκδοση τιμολογίων».
    # ΑΤΟΜΙΚΟ CLAIM (pending→sending) ανά παραστατικό: αποτρέπει διπλή αποστολή από επικαλυπτόμενα
    # beat-runs. Μαζεύουμε και κολλημένα «sending» >10' (crash στο ενδιάμεσο) — ΑΣΦΑΛΕΣ, γιατί η γέφυρα
    # είναι idempotent (POSGUID): αν το SoftOne το είχε ήδη φτιάξει, το βρίσκει, δεν το ξαναδημιουργεί.
    stale = now - timedelta(minutes=10)
    ready = {"$or": [{"status": "pending", "next_attempt_at": {"$lte": now}},
                     {"status": "sending", "sending_at": {"$lte": stale}}]}
    claim_q: dict = ready if cfg.get("auto_invoicing") else {"$and": [ready, {"auto": {"$ne": True}}]}
    for _ in range(BATCH):
        inv = await db["invoices"].find_one_and_update(
            claim_q, {"$set": {"status": "sending", "sending_at": now}},
            sort=[("created_at", 1)])
        if not inv:
            break
        ok = await _issue_one(db, inv)
        issued += int(ok)
        failed += int(not ok)
    return {"issued": issued, "failed": failed}


async def issue_invoice_by_id(invoice_id) -> dict:
    """Χειροκίνητη έκδοση/επανάληψη ενός παραστατικού (από adminpanel)."""
    db = shared_db()
    oid = invoice_id if isinstance(invoice_id, ObjectId) else ObjectId(str(invoice_id))
    inv = await db["invoices"].find_one({"_id": oid})
    if not inv:
        return {"ok": False, "error": "not_found"}
    if inv.get("aade_mark"):   # πραγματικό ΑΑΔΕ MARK = οριστικό στο myDATA· χωρίς MARK επιτρέπεται επανέκδοση
        return {"ok": True, "already": True, "aade_mark": inv.get("aade_mark"),
                "softone_findoc": inv.get("softone_findoc")}
    if not (inv.get("customer") or {}).get("afm"):
        return {"ok": False, "error": "missing_afm"}
    ok = await _issue_one(db, inv)
    inv = await db["invoices"].find_one({"_id": oid})
    return {"ok": ok, "aade_status": inv.get("aade_status"), "aade_mark": inv.get("aade_mark"),
            "softone_findoc": inv.get("softone_findoc"),
            "error": None if ok else inv.get("last_error")}


async def check_transformations() -> dict:
    """ΜΕΤΑΣΧΗΜΑΤΙΣΜΟΣ: το παραστατικό που ρίχνουμε είναι ΠΡΟΤΙΜΟΛΟΓΙΟ. Στο SoftOne μετασχηματίζεται σε
    τελικό Τ.Π.Υ. και ΤΟΤΕ διαβιβάζεται στην ΑΑΔΕ (παίρνει MARK). Εδώ, για κάθε εκδομένο invoice που δεν
    έχει ακόμα τελικό MARK, ρωτάμε το SoftOne (mode "status") αν μετασχηματίστηκε· αν ναι, αποθηκεύουμε
    το findoc/σειρά του τελικού + το MARK, ώστε το RxVision να ξέρει την ΤΕΛΙΚΗ κατάσταση."""
    db = shared_db()
    cfg = await softone_service.platform_config()
    if not softone_service.is_configured(cfg) or not (cfg.get("js_endpoint") or "").strip():
        return {"skipped": "softone_not_configured"}
    now = _now()
    # ΠΡΟΣΟΧΗ: ΔΕΝ εξαιρούμε τα ήδη transformed — το προτιμολόγιο μπορεί να μετασχηματίστηκε σε τελικό
    # Τ.Π.Υ. που ΑΚΟΜΗ δεν έχει διαβιβαστεί στο myDATA (MARK κενό). Πρέπει να συνεχίσουμε να ρωτάμε
    # μέχρι να εμφανιστεί το MARK. Έξοδος ΜΟΝΟ όταν υπάρχει aade_mark.
    q = {"status": "issued", "softone_findoc": {"$ne": None},
         "aade_mark": {"$in": [None, ""]}}
    updated = 0
    async for inv in db["invoices"].find(q).sort("issued_at", 1).limit(BATCH):
        # Ο ΑΡΙΘΜΟΣ που έδωσε η SoftOne στο παραστατικό (π.χ. ΠΡΤΙΜ00008) — αυτόν βλέπει ο χρήστης·
        # ο δικός μας `number` είναι εσωτερικός (02/10/2026). Τυποποιημένο getData, όχι η γέφυρα JS.
        if not inv.get("softone_number"):
            e0 = await softone_service.get_einvoice(inv["softone_findoc"])
            if e0.get("ok") and e0.get("final_number"):
                await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": {
                    "softone_number": e0["final_number"], "updated_at": now}})
        res = await softone_service.call_js({"mode": "status", "ref": str(inv["_id"])})
        if not res.get("success"):
            continue
        tgt = res.get("target_findoc")
        try:
            tgt_i = int(tgt) if tgt is not None else 0
        except (TypeError, ValueError):
            tgt_i = 0
        set_doc: dict = {"fullytransf": res.get("fullytransf"), "updated_at": now}
        if tgt_i > 0:   # μετασχηματίστηκε σε τελικό παραστατικό
            # Ο πάροχος s1ecos ΔΕΝ γράφει αριθμητικό MARK στη γέφυρα (FINDOC.MARK κενό). Διαβάζουμε την
            # πραγματική απόδειξη e-invoicing (υπογραφή/UID/QR/τελικό αριθμό) απευθείας από το SoftOne (getData).
            einv = await softone_service.get_einvoice(tgt_i)
            eok = einv.get("ok")
            mark = res.get("mark") or (einv.get("uid") if eok else None) or None
            transmitted = bool(mark or (eok and einv.get("transmitted")))
            set_doc.update({"transformed": True, "transformed_findoc": tgt_i,
                            "transformed_series": res.get("target_series") or None,
                            "transformed_number": einv.get("final_number") if eok else None,
                            "aade_mark": mark,
                            "aade_sign": einv.get("sign") if eok else None,
                            "aade_qr": einv.get("qr") if eok else None,
                            "mydata_uid": (einv.get("uid") if eok else None) or res.get("uid") or None,
                            "mydata_aa": res.get("aa") or None,
                            "aade_status": "transmitted" if transmitted else "transformed",
                            "aade_transmitted_at": now if transmitted else None,
                            "transformed_at": now})
            updated += 1
            log.info("invoice transformed: %s → target=%s mark=%s", inv["_id"], tgt_i, mark)
        await db["invoices"].update_one({"_id": inv["_id"]}, {"$set": set_doc})
    return {"checked": True, "updated": updated}
