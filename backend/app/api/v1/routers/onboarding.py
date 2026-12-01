"""Onboarding router — public pharmacy registration."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field

from app.core.ratelimit import rate_limit
from app.core.db import shared_db
from app.services.onboarding_service import OnboardingError, OnboardingService

router = APIRouter()


def _require_afm(company, country: str | None = "GR") -> None:
    """ΑΦΜ ΥΠΟΧΡΕΩΤΙΚΟ στην αυτοεγγραφή (24/10/2026): χωρίς αυτό δεν τιμολογείται ο πελάτης αν
    συνεχίσει, και ο φραγμός επανα-δοκιμής πέφτει μόνο στο email. Η δημιουργία από το adminpanel
    δεν περνά από εδώ."""
    from app.utils import afm as afm_util
    raw = (company.afm if company else None) or ""
    if not str(raw).strip():
        raise HTTPException(422, detail={"error": "afm_required"})
    if (country or "GR") == "GR":          # Κύπρος: άλλη μορφή VAT (8 ψηφία + γράμμα) — μόνο υποχρεωτικό
        if not afm_util.is_valid(raw):
            raise HTTPException(422, detail={"error": "afm_invalid"})
        company.afm = afm_util.normalize(raw)


class CompanyIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)        # επωνυμία
    title: str | None = Field(None, max_length=200)             # διακριτικός τίτλος
    afm: str | None = Field(None, max_length=20)
    doy: str | None = Field(None, max_length=120)
    email: EmailStr | None = None                               # contact email
    billing_email: EmailStr | None = None
    phone: str | None = Field(None, max_length=40)
    website: str | None = Field(None, max_length=200)
    address: str | None = Field(None, max_length=200)
    postal_code: str | None = Field(None, max_length=12)
    city: str | None = Field(None, max_length=120)
    region: str | None = Field(None, max_length=120)


# ── Φάση 1: πληρωμή-πρώτα (pending → Viva/Revolut → materialize) ────────────────────────────────
class NetworkMemberIn(BaseModel):
    """Ένα από τα φαρμακεία 2..N του δικτύου (Φάση 2) — το ΑΦΜ ελέγχεται στον server (utils/afm)."""
    afm: str = Field("", max_length=20)
    name: str = Field("", max_length=160)
    title: str = Field("", max_length=160)
    doy: str = Field("", max_length=80)
    address: str = Field("", max_length=160)
    postal_code: str = Field("", max_length=10)
    city: str = Field("", max_length=80)


class IntentIn(BaseModel):
    pharmacy_name: str = Field(..., min_length=2, max_length=120)
    country: Literal["GR", "CY"] = "GR"
    owner_email: EmailStr
    owner_name: str = Field(..., min_length=2, max_length=120)
    company: CompanyIn | None = None
    package_code: str | None = Field(None, max_length=40)
    billing_cycle: Literal["monthly", "yearly"] | None = None
    sla: str | None = Field(None, max_length=40)
    seats: int | None = Field(None, ge=1, le=999)
    payment_method: Literal["card", "bank"] = "card"
    card_provider: Literal["viva", "revolut"] | None = None   # η επιλογή του πελάτη· ελέγχεται στον server
    addons: list[str] | None = None
    accepted_terms: bool = False               # αποδοχή Όρων Χρήσης (υποχρεωτική στο frontend)
    terms_version: str | None = Field(None, max_length=40)
    promo_code: str | None = Field(None, max_length=24)
    referral_code: str | None = Field(None, max_length=24)
    # Δίκτυο φαρμακείων: πόσα φαρμακεία καλύπτει η εγγραφή (1 = μεμονωμένο· network_service.MAX_PHARMACIES)
    network_count: int = Field(1, ge=1, le=50)
    # Φάση 2: «same»/«different» ΑΦΜ · τιμολόγηση «single»/«per_pharmacy» · στοιχεία φαρμακείων 2..N
    network_afm_mode: str = Field("same", pattern="^(same|different)$")
    network_billing: str = Field("single", pattern="^(single|per_pharmacy)$")
    network_members: list[NetworkMemberIn] = Field(default_factory=list, max_length=49)


class OfferIn(BaseModel):
    package_code: str | None = Field(None, max_length=40)
    billing_cycle: Literal["monthly", "yearly"] | None = None
    country: Literal["GR", "CY"] = "GR"
    sla: str | None = Field(None, max_length=40)
    seats: int | None = Field(None, ge=1, le=999)
    addons: list[str] | None = None
    afm: str | None = Field(None, max_length=12)
    owner_email: str | None = Field(None, max_length=200)
    promo_code: str | None = Field(None, max_length=24)
    referral_code: str | None = Field(None, max_length=24)
    # Δίκτυο φαρμακείων: πόσα φαρμακεία καλύπτει η εγγραφή (1 = μεμονωμένο· network_service.MAX_PHARMACIES)
    network_count: int = Field(1, ge=1, le=50)


class CompleteIn(BaseModel):
    pending_id: str = Field(..., min_length=8, max_length=64)
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str | None = Field(None, max_length=120)


@router.get("/check-afm/{afm}",
            dependencies=[Depends(rate_limit("onboarding_afm", limit=60, window_seconds=600))])
async def check_afm(afm: str):
    """Υπάρχει ήδη συνδρομή για αυτό το ΑΦΜ; `blocked`=ενεργή πληρωμένη (μπλοκ διπλής εγγραφής)·
    `reactivation`=υπάρχει αλλά ληγμένο/trial → επιτρέπεται αγορά κανονικού πακέτου (ίδιος tenant)."""
    tgt = await OnboardingService().reactivation_target("", afm)
    if not tgt:
        # Ο tenant μπορεί να διαγράφηκε (ληγμένο trial) — αλλά κρατάμε το ΑΦΜ στα leads → μπλοκ επανα-trial.
        from app.services import trial_leads
        if await trial_leads.afm_had_trial(afm):
            return {"exists": True, "blocked": False, "reactivation": False, "trial_used": True,
                    "mode": "reactivate", "pharmacy_name": None}
        return {"exists": False, "blocked": False, "reactivation": False, "mode": "new",
                "pharmacy_name": None, "special_offer": await _special(afm)}
    # ΜΟΝΟ η επωνυμία επιστρέφεται — είναι ήδη δημόσιο στοιχείο για το ίδιο ΑΦΜ μέσω ΑΑΔΕ
    # (βλ. /onboarding/aade/{afm}). ΠΟΤΕ email/τηλέφωνο/διεύθυνση: θα ήταν διαρροή σε όποιον
    # ξέρει ένα ΑΦΜ.
    t = await shared_db()["tenants"].find_one({"_id": tgt["tenant_id"]}, {"name": 1})
    return {"exists": True, "blocked": tgt["blocked"], "reactivation": not tgt["blocked"],
            "mode": "blocked" if tgt["blocked"] else "reactivate",
            "pharmacy_name": (t or {}).get("name"),
            "special_offer": None if tgt["blocked"] else await _special(afm)}


async def _special(afm: str) -> dict | None:
    """Ειδική προσφορά για αυτό το ΑΦΜ (μόνο όνομα/πακέτο — ποτέ η λίστα). Το ΑΦΜ ελέγχεται κατά
    ΑΑΔΕ πρώτα, ώστε να μη γίνεται ψάρεμα με τυχαίους αριθμούς."""
    from app.services import promotions
    from app.utils.afm import is_valid
    afm = (afm or "").strip()
    return await promotions.special_offer_for_afm(afm) if is_valid(afm) else None


@router.post("/offers", dependencies=[Depends(rate_limit("onboarding_offers", limit=120, window_seconds=600))])
async def offers(body: OfferIn):
    """Ποιες προσφορές ισχύουν για αυτή την επιλογή και πόσο κάνει τελικά. Δεν επιστρέφει ποιο
    φαρμακείο έδωσε τον κωδικό σύστασης: μόνο αν ισχύει."""
    res = await OnboardingService().offer(
        package_code=body.package_code, billing_cycle=body.billing_cycle, sla=body.sla, seats=body.seats,
        addons=body.addons, country=body.country, afm=(body.afm or "").strip(),
        owner_email=(body.owner_email or "").strip(), promo_code=body.promo_code,
        referral_code=body.referral_code, network_count=body.network_count)
    from app.services import promotions
    names = await promotions._module_names()
    return {"promotions": [{"name": p["name"], "public_text": p["public_text"],
                            "discount_net": p["discount_net"],
                            "gifts": [{**g, "module_name": names.get(g["module"], g["module"]),
                                       "text": promotions.gift_text(g, names.get(g["module"], g["module"]))}
                                      for g in p["gifts"] if g["to"] in ("buyer", "both")]}
                           for p in res["promotions"]],
            "referral_valid": res["referral_valid"], "promo_code_valid": res["promo_code_valid"],
            "lock_text": res["lock_text"],
            "lock_until": res["price_lock"]["until"] if res.get("price_lock") else None,
            "sponsor": ({"name": res["sponsor"].get("name"), "pct": res["sponsor"]["pct"],
                         "gross": res["sponsor_gross"]} if res.get("sponsor") else None),
            "gross_before": res["gross_before"], "gross_after": res["gross_after"],
            "discount_gross": res["discount_gross"]}


@router.post("/register-intent", status_code=201,
             dependencies=[Depends(rate_limit("onboarding_intent", limit=10, window_seconds=600))])
async def register_intent(body: IntentIn):
    """Δημιουργεί προσωρινή εγγραφή (ΧΩΡΙΣ λογαριασμό) & ξεκινά την πληρωμή.
    Κάρτα → Viva checkout_url ή Revolut token (παράθυρο πληρωμής), κατά τον πάροχο."""
    _require_afm(body.company, body.country)
    svc = OnboardingService()
    try:
        pending = await svc.create_pending(
            pharmacy_name=body.pharmacy_name, country=body.country,
            owner_email=body.owner_email, owner_name=body.owner_name,
            company=body.company.model_dump() if body.company else {},
            package_code=body.package_code, billing_cycle=body.billing_cycle,
            sla=body.sla, seats=body.seats, addons=body.addons,
            payment_method=body.payment_method,
            accepted_terms=body.accepted_terms, terms_version=body.terms_version,
            promo_code=body.promo_code, referral_code=body.referral_code,
            network_count=body.network_count,
            network={"afm_mode": body.network_afm_mode, "billing_mode": body.network_billing,
                     "members": [m.model_dump() for m in body.network_members]})
    except OnboardingError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail={"error": str(exc)})
    pid = pending["pending_id"]
    if pending.get("no_payment"):
        # Ειδική προσφορά χωρίς τίποτα να πληρώσει: ίδια διαδρομή με επιβεβαιωμένη πληρωμή (email
        # ολοκλήρωσης κ.λπ.), χωρίς πάροχο. Το μηδενικό ποσό το υπολόγισε ο server, όχι ο browser.
        await svc.mark_pending_paid(pid)
        return {"pending_id": pid, "status": "paid", "amount_cents": 0, "no_payment": True}
    if body.payment_method == "card":
        from app.core.db import shared_db
        from app.services import billing_service, revolut_service, viva_service
        if await billing_service.signup_provider(body.card_provider) == "revolut":
            order = await revolut_service.create_topup_order(
                amount=pending["amount_cents"], currency="EUR", email=body.owner_email, name=body.owner_name,
                tenant_id=f"signup:{pid}",
                description=f"RxVision {body.billing_cycle or 'monthly'} — {body.pharmacy_name}")
            if not order.get("ok"):
                raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail={"error": order.get("error", "revolut_error")})
            await shared_db()["pending_registrations"].update_one(
                {"_id": pid}, {"$set": {"revolut_order_id": order["order_id"], "card_provider": "revolut"}})
            return {"pending_id": pid, "provider": "revolut", "token": order["token"],
                    "mode": (await revolut_service.config()).get("mode", "sandbox"),
                    "amount_cents": pending["amount_cents"]}
        order = await viva_service.create_checkout_order(
            amount=pending["amount_cents"], ref=f"signup:{pid}",
            description=f"RxVision {body.billing_cycle or 'monthly'} — {body.pharmacy_name}",
            email=body.owner_email, full_name=body.owner_name, allow_recurring=True)
        if not order.get("ok"):
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail={"error": order.get("error", "viva_error")})
        await shared_db()["pending_registrations"].update_one(
            {"_id": pid}, {"$set": {"viva_order_code": order.get("order_code")}})
        return {"pending_id": pid, "checkout_url": order["checkout_url"], "amount_cents": pending["amount_cents"]}
    # bank → αναμονή έγκρισης admin (Φάση 2)
    return {"pending_id": pid, "status": "awaiting_bank_approval", "amount_cents": pending["amount_cents"]}


@router.get("/register-status/{pending_id}",
            dependencies=[Depends(rate_limit("onboarding_status", limit=120, window_seconds=600))])
async def register_status(pending_id: str):
    """Poll κατάστασης προσωρινής εγγραφής μετά την επιστροφή από τον πάροχο."""
    svc = OnboardingService()
    p = await svc.get_pending(pending_id)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail={"error": "not_found"})
    if p.get("status") == "awaiting_payment" and p.get("revolut_order_id"):
        # ρωτάμε ΕΜΕΙΣ τη Revolut: ο πελάτης δεν περιμένει το webhook
        from app.services import revolut_service
        order_id = str(p["revolut_order_id"])
        if (await revolut_service.verify_payment(order_id, reference=f"signup:{pending_id}")).get("ok"):
            await svc.mark_pending_paid(pending_id, revolut_order_id=order_id)
            p = await svc.get_pending(pending_id) or p
    return {"status": p.get("status"), "payment_method": p.get("payment_method"),
            "is_trial": bool(p.get("is_trial")),
            "owner_email": p.get("owner_email"), "owner_name": p.get("owner_name")}


@router.post("/register-complete", status_code=201,
             dependencies=[Depends(rate_limit("onboarding_complete", limit=10, window_seconds=600))])
async def register_complete(body: CompleteIn):
    """Ολοκλήρωση: ο πελάτης βάζει κωδικό ΜΟΝΟ αφού επιβεβαιωθεί η πληρωμή → δημιουργείται ο λογαριασμός."""
    try:
        return await OnboardingService().materialize(
            pending_id=body.pending_id, password=body.password, full_name=body.full_name)
    except OnboardingError as exc:
        code = (status.HTTP_409_CONFLICT if str(exc) in ("payment_not_confirmed", "already_completed",
                                                         "email_already_registered")
                else status.HTTP_400_BAD_REQUEST)
        raise HTTPException(code, detail={"error": str(exc)})


@router.get("/packages",
            dependencies=[Depends(rate_limit("onboarding_packages", limit=60, window_seconds=600))])
async def public_packages():
    """Active subscription packages + active SLA tiers for the public /register wizard & Lovable
    pricing page. Only `active` items are exposed. Στέλνει ΜΟΝΟ τους διαθέσιμους κύκλους χρέωσης
    (billing_cycles): αν ένα πακέτο είναι μόνο ετήσιο → μόνο η ετήσια τιμή (όχι μηνιαία), ώστε η
    σελίδα να δείχνει μόνο ό,τι χρειάζεται."""
    from app.core.db import shared_db
    from app.repositories.base import jsonsafe
    db = shared_db()
    # η δοκιμή δίνεται ΜΟΝΟ από εξουσιοδοτημένο άτομο (adminpanel): δεν υπάρχει στη δημόσια εγγραφή
    flt = {"$and": [{"$or": [{"active": {"$ne": False}}, {"active": {"$exists": False}}]},
                    {"trial_days": {"$in": [0, None]}}]}

    def _public_pkg(p: dict) -> dict:
        cycles = [c for c in (p.get("billing_cycles") or ["monthly", "yearly"]) if c in ("monthly", "yearly")] or ["monthly", "yearly"]
        out = {
            "_id": p["_id"], "name": p.get("name"), "description": p.get("description"),
            "seats": p.get("seats"), "included_users": int(p.get("included_users") or 1),
            "trial_days": p.get("trial_days"), "sla": p.get("sla"),
            "modules": p.get("modules", []), "features": p.get("features", []),
            "available_addons": p.get("available_addons", []),
            "billing_cycles": cycles, "price_includes_vat": bool(p.get("price_includes_vat")),
        }
        # μόνο οι τιμές των προσφερόμενων κύκλων (+ τιμή επιπλέον χρήστη αντίστοιχα)
        if "monthly" in cycles:
            out["price_monthly"] = int(p.get("price_monthly") or 0)
            out["extra_user_price"] = int(p.get("extra_user_price") or 0)
        if "yearly" in cycles:
            out["price_yearly"] = int(p.get("price_yearly") or 0)
            out["extra_user_price_yearly"] = int(p.get("extra_user_price_yearly") or 0)
        return out

    pkgs = [_public_pkg(p) async for p in db["packages"].find(flt).sort("price_monthly", 1)]
    sla = [s async for s in db["sla_tiers"].find(flt).sort("response_hours", 1)]
    from app.services import addon_service
    addons = await addon_service.catalog(active_only=True)   # à-la-carte add-ons for the pricing page
    from app.services import payment_methods
    methods = await payment_methods.public_methods()
    return {"packages": jsonsafe(pkgs), "sla": jsonsafe(sla), "addons": jsonsafe(addons),
            "payment_methods": methods}


@router.get("/payment-methods",
            dependencies=[Depends(rate_limit("onboarding_pm", limit=60, window_seconds=600))])
async def public_payment_methods():
    """Enabled payment methods — the public registration wizard adapts to these."""
    from app.services import payment_methods
    return {"methods": await payment_methods.public_methods()}


@router.get("/aade/{afm}",
            dependencies=[Depends(rate_limit("onboarding_aade", limit=15, window_seconds=600))])
async def aade_lookup(afm: str):
    """Public ΑΑΔΕ VAT lookup for the signup wizard — AFM → company details auto-fill."""
    from app.services.aade_service import lookup
    return await lookup(afm)
