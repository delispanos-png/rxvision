"""Subscription plan changes.

Two directions, different mechanics:

* **Upgrade** — takes effect after PAYMENT. Two payment methods the tenant chooses:
    - `card`  → Revolut checkout (instant); the plan is applied on the paid-order webhook.
    - `bank`  → bank-transfer to the platform account; surfaces as a **request in the admin panel**
                (`pending_change.status = "awaiting_payment"`), applied when the admin approves it.
* **Downgrade** — no payment; it is **scheduled to the end of the paid period** (monthly → current
    period end, yearly → yearly renewal) so the tenant keeps what they paid for until then. A daily
    beat task applies due downgrades.

State lives on `subscriptions.pending_change`. Money is integer cents (project convention).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.db import shared_db
from app.services import revolut_service as rv
from app.services.billing_service import _period_end  # reuse the period math

CURRENCY = "EUR"


class PlanChangeError(Exception):
    """Business-rule violation (unknown/trial/same plan, provider error). Surfaced as 400."""


LOG = "plan_change_log"      # μόνιμο ιστορικό αλλαγών πακέτου


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else (v or None)


async def _pkg(plan: str | None) -> dict | None:
    if not plan:
        return None
    return await shared_db()["packages"].find_one({"_id": plan})


def _price(pkg: dict | None, yearly: bool) -> int:
    """Price (cents) of a package for the tenant's billing cycle (fallback to monthly)."""
    if not pkg:
        return 0
    v = pkg.get("price_yearly") if yearly else pkg.get("price_monthly")
    return int(v if v is not None else (pkg.get("price_monthly") or 0) or 0)


# ── bank account config (platform-level; shown to tenants for bank-transfer upgrades) ────────────
async def bank_details() -> dict:
    return await shared_db()["platform_settings"].find_one({"_id": "billing_bank"}) or {}


def bank_public(doc: dict) -> dict:
    return {k: doc.get(k) for k in ("beneficiary", "bank_name", "iban", "swift", "notes")}


async def set_bank_details(data: dict) -> dict:
    upd = {k: v for k, v in data.items() if v is not None}
    upd["updated_at"] = _now()
    await shared_db()["platform_settings"].update_one({"_id": "billing_bank"}, {"$set": upd}, upsert=True)
    return bank_public(await bank_details())


# ── classification ──────────────────────────────────────────────────────────────────────────────
async def _guard_target(sub: dict, plan: str) -> dict:
    pkg = await _pkg(plan)
    if not pkg or pkg.get("active") is False:
        raise PlanChangeError("unknown_plan")
    if int(pkg.get("price_monthly", 0) or 0) <= 0:
        raise PlanChangeError("trial_not_selectable")   # δωρεάν δοκιμή — όχι επιλέξιμο πακέτο
    if plan == sub.get("plan"):
        raise PlanChangeError("already_on_plan")
    from app.services.network_service import is_branch   # δίκτυο: ένα πακέτο για όλα — αλλάζει ΜΟΝΟ από το κεντρικό
    if is_branch(sub):
        raise PlanChangeError("network_managed")
    from app.services import promotions
    if promotions.offer_lock_blocks(sub, plan):
        raise PlanChangeError("offer_locked")          # ειδική προσφορά: μόνο πρόσθετα όσο διαρκεί
    return pkg


async def classify(tenant_id: str, plan: str) -> dict:
    db = shared_db()
    sub = await db["subscriptions"].find_one({"tenant_id": tenant_id}) or {}
    pkg = await _guard_target(sub, plan)
    yearly = sub.get("billing_cycle") == "yearly"
    new_price = _price(pkg, yearly)
    cur_pkg = await _pkg(sub.get("plan"))
    cur_price = _price(cur_pkg, yearly) if cur_pkg else int(sub.get("price_per_pharmacy", 0) or 0)
    kind = "upgrade" if new_price > cur_price else "downgrade"
    return {"kind": kind, "new_price": new_price, "current_price": cur_price,
            "yearly": yearly, "pkg": pkg, "sub": sub}


# ── request a change ──────────────────────────────────────────────────────────────────────────────
async def request_change(tenant_id: str, plan: str, *, method: str | None = None,
                         by_email: str | None = None) -> dict:
    db = shared_db()
    c = await classify(tenant_id, plan)
    sub, pkg, yearly, kind, new_price = c["sub"], c["pkg"], c["yearly"], c["kind"], c["new_price"]
    cycle = sub.get("billing_cycle", "monthly")
    plan_name = pkg.get("name") or plan
    from app.services.invoice_service import gross_from_price
    tenant = await db["tenants"].find_one({"_id": tenant_id}) or {}
    # ── ΑΝΑΛΟΓΙΚΗ (prorated) χρέωση upgrade: μόνο η ΔΙΑΦΟΡΑ για τους εναπομείναντες μήνες ──
    # Η περίοδος ΔΕΝ αλλάζει (αναβάθμιση για το υπόλοιπο)· στην ανανέωση χρεώνεται η πλήρης νέα τιμή.
    now = _now()
    period_end = sub.get("current_period_end")
    period_days = 365 if yearly else 30
    remaining_days = max(0, (period_end - now).days) if period_end else period_days
    remaining_frac = min(1.0, max(0.0, remaining_days / period_days))
    # καθαρή διαφορά (νέο − τρέχον) × αναλογία υπολοίπου· ό,τι πλήρωσε ήδη πιστώνεται
    prorated_net = max(0, round((new_price - int(c["current_price"] or 0)) * remaining_frac))
    from app.services.network_service import count as _nc   # δίκτυο: η διαφορά για ΚΑΘΕ φαρμακείο
    nf = _nc(sub)
    unit_prorated = prorated_net
    prorated_net *= nf
    charge_base = prorated_net if kind == "upgrade" else new_price
    charge_amount = gross_from_price(charge_base, bool(pkg.get("price_includes_vat")), tenant.get("country"))
    base = {"plan": plan, "plan_name": plan_name, "kind": kind, "billing_cycle": cycle,
            "new_price": new_price, "charge_amount": charge_amount, "prorated": kind == "upgrade",
            "remaining_days": remaining_days, "requested_at": now, "requested_by": by_email,
            "network_count": nf, "unit_prorated_net": unit_prorated}

    # ── DOWNGRADE — schedule at period end / yearly renewal, no payment ──
    if kind == "downgrade":
        eff = sub.get("current_period_end") or _period_end(cycle, _now())
        pend = {**base, "status": "scheduled", "effective_at": eff}
        await db["subscriptions"].update_one({"tenant_id": tenant_id}, {"$set": {"pending_change": pend}})
        return {"kind": "downgrade", "status": "scheduled", "effective_at": _iso(eff),
                "plan": plan, "plan_name": plan_name, "new_price": new_price, "billing_cycle": cycle}

    # ── UPGRADE — payment required (only via an ENABLED method) ──
    from app.services import billing_service, payment_methods, viva_service
    # η κάρτα πληρώνεται στον επιλεγμένο πάροχο: ένας κανόνας με την εγγραφή και την ανανέωση
    card_provider = await billing_service.provider_for(tenant_id)
    _method_key = {"card": f"card_{card_provider}", "alpha": "card_alpha", "bank": "bank_transfer"}.get(method or "")
    if not _method_key or not await payment_methods.is_enabled(_method_key):
        await notify_upgrade_blocked(tenant_id, plan_name)
        raise PlanChangeError("method_disabled")

    if method == "card" and card_provider == "viva":
        bp = tenant.get("billing_profile") or {}
        # allow_recurring: το webhook κρατά αυτή τη συναλλαγή ως κάρτα για τις αυτόματες χρεώσεις
        res = await viva_service.create_checkout_order(
            amount=charge_amount, ref=tenant_id, description=f"RxVision αναβάθμιση σε {plan_name}",
            email=await billing_service._billing_email(db, tenant_id, tenant) or "",
            full_name=bp.get("name") or tenant.get("name") or tenant_id, allow_recurring=True)
        if not res.get("ok"):
            raise PlanChangeError(res.get("error", "viva_error"))
        pend = {**base, "status": "awaiting_payment", "method": "viva",
                "order_code": res.get("order_code"), "effective_at": None}
        await db["subscriptions"].update_one({"tenant_id": tenant_id}, {"$set": {
            "pending_change": pend, "viva_order_code": res.get("order_code")}})
        return {"kind": "upgrade", "method": "card", "status": "awaiting_payment",
                "checkout_url": res["checkout_url"], "amount": charge_amount, "plan": plan, "plan_name": plan_name}

    if method == "card":   # Revolut hosted checkout (instant)
        bp = tenant.get("billing_profile") or {}
        from app.services.billing_service import _billing_email
        res = await rv.create_topup_order(
            amount=charge_amount, currency=CURRENCY,
            email=await _billing_email(db, tenant_id, tenant) or "",
            name=bp.get("name") or tenant.get("name") or tenant_id,
            tenant_id=tenant_id, description=f"RxVision αναβάθμιση σε {plan_name}")
        if not res.get("ok"):
            raise PlanChangeError(res.get("error", "revolut_error"))
        pend = {**base, "status": "awaiting_payment", "method": "card",
                "revolut_order_id": res.get("order_id"), "effective_at": None}
        await db["subscriptions"].update_one({"tenant_id": tenant_id}, {"$set": {"pending_change": pend}})
        return {"kind": "upgrade", "method": "card", "status": "awaiting_payment",
                "token": res.get("token"), "order_id": res.get("order_id"),
                "mode": (await rv.config()).get("mode", "sandbox"),
                "amount": charge_amount, "plan": plan, "plan_name": plan_name}

    if method == "alpha":  # Alpha Bank hosted payment page (redirect)
        from app.services import alphabank_service as ab
        order_id = f"{tenant_id}-{plan}-{int(_now().timestamp())}".upper()
        tenant = await db["tenants"].find_one({"_id": tenant_id}) or {}
        bp = tenant.get("billing_profile") or {}
        res = await ab.create_payment(
            amount_cents=charge_amount, currency=CURRENCY, order_id=order_id,
            description=f"RxVision αναβάθμιση σε {plan_name}",
            confirm_url="https://app.rxvision.gr/api/v1/subscription/alpha-callback",
            cancel_url="https://app.rxvision.gr/settings/modules",
            email=bp.get("email") or bp.get("billing_email") or "")
        if not res.get("ok"):
            raise PlanChangeError(res.get("error", "alphabank_error"))
        pend = {**base, "status": "awaiting_payment", "method": "alpha",
                "alpha_order_id": order_id, "effective_at": None}
        await db["subscriptions"].update_one({"tenant_id": tenant_id}, {"$set": {"pending_change": pend}})
        return {"kind": "upgrade", "method": "alpha", "status": "awaiting_payment",
                "action": res["action"], "fields": res["fields"], "order_id": order_id,
                "amount": charge_amount, "plan": plan, "plan_name": plan_name}

    # bank transfer → admin request
    reference = f"{tenant_id}-{plan}".upper()
    pend = {**base, "status": "awaiting_payment", "method": "bank",
            "reference": reference, "effective_at": None}
    await db["subscriptions"].update_one({"tenant_id": tenant_id}, {"$set": {"pending_change": pend}})
    return {"kind": "upgrade", "method": "bank", "status": "awaiting_payment",
            "amount": charge_amount, "reference": reference, "bank": bank_public(await bank_details()),
            "plan": plan, "plan_name": plan_name}


def is_broken(pend: dict | None, pkg: dict | None) -> bool:
    """Εγγραφή που ΔΕΝ είναι αίτημα: λείπει kind/status/requested_at ή το πακέτο δεν υπάρχει."""
    pend = pend or {}
    return not (pend.get("kind") and pend.get("status") and pend.get("requested_at") and pkg)


async def cancel_change(tenant_id: str) -> dict:
    """Ακύρωση μη-εφαρμοσμένης αλλαγής (προγραμματισμένη υποβάθμιση ή αναβάθμιση σε αναμονή).

    Επιστρέφει `cleared` ώστε ο καλών να ΞΕΡΕΙ αν όντως έγινε κάτι. Πριν επέστρεφε πάντα
    `ok: True` ακόμη κι όταν δεν ταίριαζε τίποτα — το κουμπί «έπαιζε» χωρίς να κάνει τίποτα.
    """
    res = await shared_db()["subscriptions"].update_one(
        {"tenant_id": tenant_id, "pending_change.status": {"$in": ["scheduled", "awaiting_payment"]}},
        {"$unset": {"pending_change": ""}})
    return {"ok": bool(res.modified_count), "cleared": res.modified_count}


async def clear_broken(tenant_id: str) -> dict:
    """Σβήνει ΜΟΝΟ χαλασμένη εγγραφή — ποτέ έγκυρο αίτημα σε εξέλιξη.

    Ξεχωριστή διαδρομή από την ακύρωση επίτηδες: η ακύρωση κρατά τον έλεγχο κατάστασης ώστε
    κανείς να μη σβήσει κατά λάθος μια πληρωμή με κάρτα που είναι στον αέρα.
    """
    db = shared_db()
    sub = await db["subscriptions"].find_one({"tenant_id": tenant_id})
    if not sub or not sub.get("pending_change"):
        return {"ok": False, "error": "nothing_to_clear"}
    pend = sub["pending_change"]
    if not is_broken(pend, await _pkg(pend.get("plan"))):
        return {"ok": False, "error": "not_broken"}
    # Κρατάμε αντίγραφο πριν σβήσουμε — δεν πετάμε ποτέ δεδομένα χωρίς ίχνος.
    await db["plan_change_discarded"].insert_one(
        {"tenant_id": tenant_id, "pending_change": pend, "at": _now()})
    res = await db["subscriptions"].update_one({"tenant_id": tenant_id},
                                               {"$unset": {"pending_change": ""}})
    return {"ok": bool(res.modified_count), "cleared": res.modified_count}


async def get_pending(tenant_id: str) -> dict:
    """The tenant's current pending change (annotated for display) + bank details when relevant."""
    sub = await shared_db()["subscriptions"].find_one({"tenant_id": tenant_id}) or {}
    pend = sub.get("pending_change")
    if not pend:
        return {"pending": None}
    out = {**pend, "effective_at": _iso(pend.get("effective_at")),
           "requested_at": _iso(pend.get("requested_at"))}
    if pend.get("method") == "bank":
        out["bank"] = bank_public(await bank_details())
    return {"pending": out}


# ── apply (upgrade paid / downgrade due) ──────────────────────────────────────────────────────────
async def apply_change(tenant_id: str, *, source: str = "system") -> dict:
    """Apply the tenant's pending change: switch plan + price + included modules, clear pending."""
    db = shared_db()
    sub = await db["subscriptions"].find_one({"tenant_id": tenant_id}) or {}
    pend = sub.get("pending_change")
    if not pend:
        return {"ok": False, "error": "no_pending"}
    pkg = await _pkg(pend["plan"])
    if not pkg:
        return {"ok": False, "error": "unknown_plan"}
    yearly = (pend.get("billing_cycle") or sub.get("billing_cycle")) == "yearly"
    from app.services.billing_service import seats_for_package
    upd: dict = {"plan": pend["plan"], "price_per_pharmacy": _price(pkg, yearly),
                 # ΝΕΟ πακέτο → και οι χρήστες του νέου πακέτου. Χωρίς αυτό, όποιος αναβάθμιζε από
                 # Essential (1) σε Advanced (6) πλήρωνε 6 και κρατούσε 1.
                 "seats": seats_for_package(pkg, current=sub.get("seats"),
                                            prev_pkg=await _pkg(sub.get("plan")) if sub.get("plan") else None),
                 "price_includes_vat": bool(pkg.get("price_includes_vat")),
                 "modules_included": pkg.get("modules", []), "updated_at": _now(),
                 "last_plan_change": {"kind": pend.get("kind"), "at": _now(), "source": source,
                                      "from": sub.get("plan"), "to": pend["plan"]}}
    if pkg.get("sla"):
        upd["sla"] = pkg["sla"]
    # Upgrade = αναλογική χρέωση διαφοράς για το ΥΠΟΛΟΙΠΟ της περιόδου → ΔΕΝ αλλάζει το renewal date
    # (στην ανανέωση χρεώνεται η πλήρης νέα τιμή, ήδη αποθηκευμένη στο price_per_pharmacy). Downgrade:
    # κυλάει στο όριο περιόδου (bill_due), οπότε ούτε εκεί αγγίζουμε το current_period_end.
    if pend.get("kind") == "upgrade":
        upd["status"] = "active"
        upd["payment_status"] = "active"
    await db["subscriptions"].update_one({"tenant_id": tenant_id},
                                         {"$set": upd, "$unset": {"pending_change": "", "price_lock": ""}})
    from app.services import addon_service   # επιπλέον χρεώσεις/MRR με τις ΝΕΕΣ θέσεις & πακέτο
    await addon_service._recompute_total(tenant_id)
    from app.services import network_service as _ns
    nf = _ns.count(sub)
    if nf > 1:
        # δίκτυο: ΚΑΘΕ φαρμακείο στο νέο πακέτο (καθρέφτης) + οι χρήστες του τουλάχιστον όσοι περιλαμβάνει
        prev = await _pkg(sub.get("plan")) if sub.get("plan") else None
        async for b in db["subscriptions"].find({"network_head": tenant_id}, {"tenant_id": 1, "seats": 1}):
            await db["subscriptions"].update_one({"tenant_id": b["tenant_id"]}, {"$set": {
                "seats": seats_for_package(pkg, current=b.get("seats"), prev_pkg=prev)}})
        await _ns.sync_branches(db, tenant_id)
    # ΜΟΝΙΜΟ ΙΣΤΟΡΙΚΟ: το `last_plan_change` κρατά μόνο την τελευταία αλλαγή και χάνεται στην
    # επόμενη. Χωρίς αυτό δεν μπορείς να απαντήσεις «ποιοι άλλαξαν πακέτο φέτος και προς τα πού».
    old_price = int(sub.get("price_per_pharmacy", 0) or 0)
    new_price = int(upd["price_per_pharmacy"] or 0)
    await db[LOG].insert_one({
        "tenant_id": tenant_id, "at": _now(), "source": source,
        "kind": pend.get("kind") or ("upgrade" if new_price > old_price else "downgrade"),
        "from_plan": sub.get("plan"), "to_plan": pend["plan"],
        "to_plan_name": pend.get("plan_name") or pkg.get("name"),
        "billing_cycle": pend.get("billing_cycle") or sub.get("billing_cycle"),
        "from_price": old_price, "to_price": new_price, "delta": new_price - old_price,
        "requested_by": pend.get("requested_by"), "requested_at": pend.get("requested_at"),
        "method": pend.get("method"),
    })
    # Παραστατικό αναβάθμισης (η υποβάθμιση δεν έχει πληρωμή).
    if pend.get("kind") == "upgrade":
        from app.services import receipts
        method = {"card": "card", "viva": "card", "bank": "bank_transfer"}.get(pend.get("method"), pend.get("method"))
        provider = {"card": "revolut", "viva": "viva", "alpha": "alphabank"}.get(pend.get("method"))
        paid_ref = pend.get("revolut_order_id") or pend.get("viva_transaction_id")
        _charged = int(pend.get("charge_amount", pend.get("new_price", 0)) or 0)   # gross (με ΦΠΑ)
        await receipts.record(tenant_id, "upgrade",
                              f"Αναβάθμιση σε {pend.get('plan_name') or pend['plan']}",
                              _charged, method=method, provider=provider, provider_order_id=paid_ref)
        from app.services import invoice_service
        _desc = (f"Αναβάθμιση πακέτου RxVision σε «{pend.get('plan_name') or pend['plan']}» "
                 f"({invoice_service.cycle_el(pend.get('billing_cycle') or sub.get('billing_cycle'))}) — "
                 f"αναλογική διαφορά τιμής έως τη λήξη της περιόδου "
                 f"{invoice_service.fmt_d(sub.get('current_period_end'))}")
        _pay = {"method": method, "provider": provider, "transaction_id": paid_ref}
        if nf <= 1:
            await invoice_service.create_for_payment(tenant_id=tenant_id, kind="upgrade", gross_cents=_charged,
                                                     description=_desc, payment=_pay)
        else:
            # δίκτυο: ποσότητα = φαρμακεία ([[rule-invoice-shows-everything]])· ή ένα ανά φαρμακείο στο ΑΦΜ του
            _cyc = pend.get("billing_cycle") or sub.get("billing_cycle") or "monthly"
            _line = {"key": f"pkg:{pend['plan']}:{_cyc}", "unit": int(pend.get("unit_prorated_net") or 0),
                     "description": f"Αναβάθμιση σε «{pend.get('plan_name') or pend['plan']}» — αναλογική διαφορά"}
            parties = await _ns.invoice_parties(db, tenant_id)
            if parties:
                share, rest = divmod(_charged, len(parties))
                for pt in parties:
                    await invoice_service.create_for_payment(
                        tenant_id=tenant_id, kind="upgrade", gross_cents=share + (rest if pt["head"] else 0),
                        description=_desc + (f" — φαρμακείο «{pt['label']}»" if pt.get("label") else ""),
                        payment=_pay, customer=pt["customer"], ref_suffix=f"#{pt['n']}",
                        lines=[{**_line, "qty": 1}])
            else:
                await invoice_service.create_for_payment(
                    tenant_id=tenant_id, kind="upgrade", gross_cents=_charged,
                    description=f"{_desc} — δίκτυο {nf} φαρμακείων", payment=_pay, lines=[{**_line, "qty": nf}])
    return {"ok": True, "plan": pend["plan"], "kind": pend.get("kind")}


async def apply_due_downgrades() -> dict:
    """Beat: apply scheduled downgrades whose effective date has arrived."""
    db = shared_db()
    now = _now()
    applied = 0
    cur = db["subscriptions"].find({"pending_change.kind": "downgrade",  # tenant-ok: beat/adminpanel — όλες οι συνδρομές
                                    "pending_change.status": "scheduled",
                                    "pending_change.effective_at": {"$lte": now}})
    async for sub in cur:
        res = await apply_change(sub["tenant_id"], source="scheduled_downgrade")
        if res.get("ok"):
            applied += 1
    return {"applied": applied}


async def list_pending_admin() -> list[dict]:
    """All tenants with a pending change for the admin panel (bank-transfer upgrades to approve,
    plus scheduled downgrades & card payments in flight — read-only context)."""
    db = shared_db()
    out: list[dict] = []
    cur = db["subscriptions"].find({"pending_change": {"$exists": True}})  # tenant-ok: beat/adminpanel — όλες οι συνδρομές
    async for sub in cur:
        pend = sub.get("pending_change") or {}
        tenant = await db["tenants"].find_one({"_id": sub["tenant_id"]}, {"name": 1}) or {}
        # Μια έγκυρη εγγραφή έχει ΠΑΝΤΑ kind + status + requested_at (τα γράφει το `request_change`).
        # Ό,τι δεν τα έχει είναι κατάλοιπο παλιότερης μορφής — δεν είναι αίτημα και δεν πρέπει να
        # εμφανίζεται σαν αίτημα (η σελίδα έδειχνε «Υποβάθμιση» για εγγραφή χωρίς kind).
        valid = bool(pend.get("kind") and pend.get("status") and pend.get("requested_at"))
        known = bool(await _pkg(pend.get("plan")))
        out.append({
            "broken": is_broken(pend, await _pkg(pend.get("plan"))),
            "broken_reason": (None if valid and known else
                              ("άγνωστο πακέτο «%s»" % pend.get("plan") if valid
                               else "παλιά/ημιτελής εγγραφή χωρίς αίτημα")),
            "tenant_id": sub["tenant_id"], "tenant_name": tenant.get("name"),
            "current_plan": sub.get("plan"), "billing_cycle": sub.get("billing_cycle"),
            "kind": pend.get("kind"), "method": pend.get("method"), "status": pend.get("status"),
            "plan": pend.get("plan"), "plan_name": pend.get("plan_name"),
            "new_price": int(pend.get("new_price", 0) or 0), "reference": pend.get("reference"),
            "requested_by": pend.get("requested_by"),
            "requested_at": _iso(pend.get("requested_at")),
            "effective_at": _iso(pend.get("effective_at")),
        })
    # bank-transfer upgrades awaiting approval first
    out.sort(key=lambda r: (r["broken"],
                            not (r["method"] == "bank" and r["status"] == "awaiting_payment"),
                            r["requested_at"] or ""))
    return out


async def upcoming() -> dict:
    """Ποιοι πελάτες έχουν ΗΔΗ επιλέξει να ανανεώσουν σε άλλο πακέτο.

    Καθαρή γνώση, όχι ουρά έγκρισης: την αλλαγή την κάνουν μόνοι τους και ισχύει στη λήξη της
    περιόδου τους. Εμείς θέλουμε να ΞΕΡΟΥΜΕ τι αλλάζει και πόσο πιάνει, όχι να την εγκρίνουμε.
    """
    db = shared_db()
    rows: list[dict] = []
    delta_month = 0
    async for sub in db["subscriptions"].find({"pending_change": {"$exists": True}}):  # tenant-ok: beat/adminpanel — όλες οι συνδρομές
        pend = sub.get("pending_change") or {}
        if not (pend.get("kind") and pend.get("status") and pend.get("requested_at")):
            continue                                    # χαλασμένη — βλ. list_pending_admin
        pkg = await _pkg(pend.get("plan"))
        if not pkg:
            continue
        tenant = await db["tenants"].find_one({"_id": sub["tenant_id"]}, {"name": 1}) or {}
        yearly = (pend.get("billing_cycle") or sub.get("billing_cycle")) == "yearly"
        cur = int(sub.get("price_per_pharmacy", 0) or 0)
        new = int(pend.get("new_price") or _price(pkg, yearly))
        d = new - cur
        delta_month += round(d / 12) if yearly else d    # ό,τι πιάνει ανά ΜΗΝΑ, για να συγκρίνεται
        rows.append({
            "tenant_id": sub["tenant_id"], "tenant_name": tenant.get("name"),
            "from_plan": sub.get("plan"), "to_plan": pend.get("plan"),
            "to_plan_name": pend.get("plan_name") or pkg.get("name"),
            "kind": pend.get("kind"), "status": pend.get("status"), "method": pend.get("method"),
            "billing_cycle": pend.get("billing_cycle") or sub.get("billing_cycle"),
            "from_price": cur, "to_price": new, "delta": d,
            "effective_at": _iso(pend.get("effective_at") or sub.get("current_period_end")),
            "requested_by": pend.get("requested_by"), "requested_at": _iso(pend.get("requested_at")),
        })
    rows.sort(key=lambda r: r["effective_at"] or "")
    return {"items": rows, "monthly_delta": delta_month}


async def history(months: int = 12, limit: int = 200) -> list[dict]:
    """Τι ΑΛΛΑΞΕ πραγματικά — από το μόνιμο ημερολόγιο."""
    db = shared_db()
    since = _now() - timedelta(days=30 * max(1, months))
    out = []
    async for r in db[LOG].find({"at": {"$gte": since}}).sort("at", -1).limit(limit):
        tenant = await db["tenants"].find_one({"_id": r["tenant_id"]}, {"name": 1}) or {}
        out.append({**r, "_id": str(r["_id"]), "at": _iso(r["at"]),
                    "requested_at": _iso(r.get("requested_at")),
                    "tenant_name": tenant.get("name")})
    return out


async def notify_upgrade_blocked(tenant_id: str, plan: str) -> None:
    """Ο πελάτης ΘΕΛΗΣΕ να αναβαθμίσει και δεν μπόρεσε — μάθε το ΤΩΡΑ.

    Χωρίς αυτό, ένα κλειστό μέσο πληρωμής σημαίνει χαμένα έσοδα που δεν τα βλέπει κανείς: ο
    πελάτης βλέπει «δεν υπάρχει διαθέσιμος τρόπος πληρωμής» και φεύγει σιωπηλά.
    Μία ειδοποίηση ανά φαρμακείο ανά ημέρα — όχι καταιγισμός.
    """
    db = shared_db()
    key = f"{tenant_id}|{_now().date().isoformat()}"
    try:
        await db["plan_change_alerts"].insert_one({"_id": key, "at": _now(), "plan": plan})
    except Exception:                                   # noqa: BLE001 — ήδη ειδοποιήθηκε σήμερα
        return
    tenant = await db["tenants"].find_one({"_id": tenant_id}, {"name": 1}) or {}
    try:
        from app.services.comms import admin_alert
        await admin_alert(f"⚠️ RxVision: το «{tenant.get('name') or tenant_id}» προσπάθησε να "
                          f"αναβαθμίσει σε «{plan}» αλλά ΔΕΝ υπάρχει ενεργός τρόπος πληρωμής.")
    except Exception:                                   # noqa: BLE001
        pass
