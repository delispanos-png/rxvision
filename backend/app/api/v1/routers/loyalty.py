"""Pharmacist-side loyalty circuit (under «Λειτουργίες»). Gated by the patient_portal module
(the patient wallet lives in my.rxvision.gr) + portal:manage."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.deps import TenantContext, require
from app.repositories.loyalty import LoyaltyRepository

router = APIRouter()
_MODULE = "loyalty"          # opt-in module — ενεργοποιείται ανά φαρμακείο
_PERM = "portal:manage"


async def _is_cy(ctx: TenantContext) -> bool:
    """Κύπρος: υποψήφιοι/εγγραφή από τους πελάτες ΓεΣΥ (services/cy/portal.py) — ΕΝΑ σημείο επιλογής."""
    from app.services.cy.gate import tenant_country
    return await tenant_country(ctx.tenant_id) == "CY"


@router.get("")
async def overview(ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    data = await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).overview()
    # Όνομα φαρμακείου → τυπώνεται πάνω στη φυσική κάρτα πιστότητας.
    from app.core.db import shared_db
    t = await shared_db()["tenants"].find_one({"_id": ctx.tenant_id}) or {}   # tenant-ok: own tenant
    data["pharmacy_name"] = (t.get("company") or {}).get("name") or t.get("name") or ""
    return data


@router.get("/member/{patient_ref}")
async def member(patient_ref: str, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).member(patient_ref) or {"ok": False}


# ── enrollment (opt-in) ────────────────────────────────────────────────────
@router.get("/candidates")
async def candidates(q: str = "", ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    if await _is_cy(ctx):
        from app.services.cy import portal as cy_portal
        return {"items": await cy_portal.loyalty_candidates(ctx.tenant_id, q, demo=ctx.demo)}
    return {"items": await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).candidates(q)}


class EnrollIn(BaseModel):
    patient_ref: str
    method: str = Field("physical", pattern="^(physical|electronic)$")
    name: str | None = None
    referred_by_code: str | None = Field(None, max_length=16)


@router.post("/enroll")
async def enroll(body: EnrollIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    if await _is_cy(ctx) and len(body.patient_ref) == 64:   # ψευδώνυμο ΓεΣΥ (όχι καρτέλα-γέφυρα ObjectId)
        from app.services.cy import portal as cy_portal
        return await cy_portal.loyalty_enroll(ctx.tenant_id, body.patient_ref, method=body.method,
                                              referred_by_code=body.referred_by_code)
    return await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).enroll(
        body.patient_ref, method=body.method, name=body.name, referred_by_code=body.referred_by_code)


@router.post("/unenroll")
async def unenroll(body: EnrollIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).unenroll(body.patient_ref)


# ── redemptions log + reversal ─────────────────────────────────────────────
@router.get("/redemptions")
async def redemptions(ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return {"items": await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).redemptions()}


class ReverseIn(BaseModel):
    ledger_id: str


@router.post("/reverse")
async def reverse(body: ReverseIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).reverse(body.ledger_id)


class ConfigIn(BaseModel):
    enabled: bool = True
    points_per_refill: int = Field(10, ge=0, le=1000)
    cents_per_point: int = Field(5, ge=0, le=1000)
    min_redeem_cents: int = Field(100, ge=0, le=100000)
    redeem_cart_policy: str = Field("any", pattern="^(any|non_rx_only|off)$")   # πολιτική εξαργύρωσης στο καλάθι
    welcome_cents: int = Field(0, ge=0, le=100000)
    # Πόντοι για συνεπή λήψη αγωγής (med-intake streak) — ΑΠΟΚΛΕΙΣΤΙΚΗ απόφαση του φαρμακοποιού,
    # OFF by default (οι πόντοι κοστίζουν € στο wallet). Το calendar/σερί δουλεύουν ούτως ή άλλως.
    adherence_points_enabled: bool = False
    adherence_rule: str = Field("per_day", pattern="^(per_med|per_day|full_day)$")  # συνθήκη κέρδισης
    points_per_adherence: int = Field(1, ge=0, le=100)        # πόντοι ανά γεγονός κέρδισης
    adherence_streak_bonus: int = Field(5, ge=0, le=1000)     # bonus κάθε 7-μερο σερί
    # Tier multipliers (percent, 100 = ×1.0) — υψηλότερα tiers κερδίζουν περισσότερους πόντους/εκτέλεση
    tier_multipliers_enabled: bool = False
    tier_multipliers: dict[str, int] | None = None
    # Καμπάνιες διπλών πόντων + λήξη πόντων (κυλιόμενο παράθυρο μηνών, 0 = ποτέ)
    campaigns: list[dict] | None = None
    points_expire_months: int = Field(0, ge=0, le=120)
    # Referral «σύστησε φίλο» + δώρο γενεθλίων
    referral_enabled: bool = False
    referral_referrer_cents: int = Field(500, ge=0, le=100000)
    referral_referred_cents: int = Field(300, ge=0, le=100000)
    birthday_enabled: bool = False
    birthday_bonus_cents: int = Field(500, ge=0, le=100000)
    # ── Loyalty v3 (03/12/2026) — Optional: όποια οθόνη δεν τα στέλνει, δεν τα πειράζει ──
    source_mode: str | None = Field(None, pattern="^(executions|executions_and_sales)$")
    stacking_policy: str | None = Field(None, pattern="^(stack_all|best_only|priority)$")
    rx_earning_enabled: bool | None = None
    rx_accept: bool = False            # ρητή αποδοχή ευθύνης όταν ανοίγει η απονομή από φάρμακα


@router.post("/config")
async def save_config(body: ConfigIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    from fastapi import HTTPException
    repo = LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo)
    cur = await repo.config()
    data = body.model_dump()
    if data.get("rx_earning_enabled") and not cur.get("rx_earning_enabled"):
        # Απόφαση/ευθύνη του φαρμακοποιού: χωρίς ρητή αποδοχή, δεν ανοίγει — και καταγράφεται ποιος/πότε.
        if not body.rx_accept:
            raise HTTPException(400, "rx_accept_required")
        from datetime import datetime, timezone
        from app.core.db import shared_db
        await shared_db()["loyalty_config"].update_one(   # tenant-ok: own tenant config
            {"tenant_id": ctx.tenant_id},
            {"$set": {"rx_earning_accepted": {"by": ctx.user_id, "at": datetime.now(tz=timezone.utc)}}},
            upsert=True)
    out = await repo.save_config(data)
    if out.get("source_mode") == "executions_and_sales" and cur.get("source_mode") != "executions_and_sales":
        from app.services import loyalty_program
        await loyalty_program.seed_from_pos_earn(ctx.tenant_id, out, by=ctx.user_id)
    return out


class RedeemIn(BaseModel):
    patient_ref: str
    cents: int = Field(..., ge=1)
    kind: str = Field("service", pattern="^(service|parapharma|other)$")
    reason: str | None = None


@router.post("/redeem")
async def redeem(body: RedeemIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).redeem(
        body.patient_ref, body.cents, reason=body.reason or "", kind=body.kind)


class AdjustIn(BaseModel):
    patient_ref: str
    cents: int                      # may be negative (correction)
    reason: str | None = None


@router.post("/adjust")
async def adjust(body: AdjustIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).adjust(
        body.patient_ref, body.cents, reason=body.reason or "")


# ── rewards catalogue ──────────────────────────────────────────────────────
@router.get("/rewards")
async def rewards(ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return {"items": await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).rewards()}


class RewardIn(BaseModel):
    title: str = Field(..., min_length=2, max_length=120)
    type: str = Field("product", pattern="^(product|service|percent|cash)$")
    cost_points: int = Field(100, ge=1, le=1000000)
    note: str | None = Field(None, max_length=200)
    active: bool = True


@router.post("/rewards", status_code=201)
async def add_reward(body: RewardIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return {"id": await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).add_reward(body.model_dump())}


@router.post("/rewards/{reward_id}")
async def update_reward(reward_id: str, body: RewardIn,
                        ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).update_reward(reward_id, body.model_dump())


@router.delete("/rewards/{reward_id}")
async def delete_reward(reward_id: str, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).delete_reward(reward_id)


class RedeemRewardIn(BaseModel):
    patient_ref: str
    reward_id: str


@router.post("/redeem-reward")
async def redeem_reward(body: RedeemRewardIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).redeem_reward(body.patient_ref, body.reward_id)


class ConfirmCodeIn(BaseModel):
    code: str


@router.get("/pending")
async def pending_redemptions(ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    """Ενεργές δεσμεύσεις δώρων που έκαναν οι πελάτες από την πύλη (self-redeem) — προς επιβεβαίωση."""
    return {"items": await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).pending_redemptions()}


@router.post("/confirm-redeem")
async def confirm_redeem(body: ConfirmCodeIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    """Ο φαρμακοποιός επιβεβαιώνει δέσμευση με τον 6ψήφιο κωδικό → οριστική εξαργύρωση."""
    return await LoyaltyRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).confirm_reward(body.code)



# ══ Loyalty v3 — προσφορές, προσομοιωτής, κινήσεις (Φάση 2, 03/12/2026) ═══════════════════════════════
def _offers(ctx: TenantContext):
    from app.repositories.loyalty_offers import LoyaltyOffersRepository
    return LoyaltyOffersRepository(tenant_id=ctx.tenant_id)


def _offer_err(exc):
    from fastapi import HTTPException
    return HTTPException(404 if str(exc) == "not_found" else 400, str(exc))


@router.get("/offers")
async def offers_list(ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    return {"items": await _offers(ctx).list_offers()}


@router.get("/offer-templates")
async def offer_templates(ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    from app.repositories.loyalty_offers import TEMPLATES
    return {"items": TEMPLATES}


@router.post("/offers", status_code=201)
async def offers_create(body: dict, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    from app.repositories.loyalty_offers import OfferError
    try:
        return await _offers(ctx).create(body, by=ctx.user_id)
    except OfferError as exc:
        raise _offer_err(exc)


@router.put("/offers/{offer_id}")
async def offers_update(offer_id: str, body: dict, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    from app.repositories.loyalty_offers import OfferError
    try:
        return await _offers(ctx).update(offer_id, body, by=ctx.user_id)
    except OfferError as exc:
        raise _offer_err(exc)


class OfferStatusIn(BaseModel):
    status: str = Field(..., pattern="^(active|inactive)$")


@router.post("/offers/{offer_id}/status")
async def offers_status(offer_id: str, body: OfferStatusIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    from app.repositories.loyalty_offers import OfferError
    try:
        return await _offers(ctx).set_status(offer_id, body.status, by=ctx.user_id)
    except OfferError as exc:
        raise _offer_err(exc)


@router.post("/offers/{offer_id}/copy", status_code=201)
async def offers_copy(offer_id: str, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    from app.repositories.loyalty_offers import OfferError
    try:
        return await _offers(ctx).copy(offer_id, by=ctx.user_id)
    except OfferError as exc:
        raise _offer_err(exc)


@router.delete("/offers/{offer_id}")
async def offers_delete(offer_id: str, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    from app.repositories.loyalty_offers import OfferError
    try:
        await _offers(ctx).soft_delete(offer_id, by=ctx.user_id)
    except OfferError as exc:
        raise _offer_err(exc)
    return {"ok": True}


class ReorderIn(BaseModel):
    ids: list[str] = Field(..., max_length=500)


@router.post("/offers/reorder")
async def offers_reorder(body: ReorderIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    await _offers(ctx).reorder(body.ids, by=ctx.user_id)
    return {"ok": True}


class SimLine(BaseModel):
    barcode: str = Field("", max_length=40)
    quantity: int = Field(1, ge=-999, le=999)
    unit_price_cents: int = Field(..., ge=0, le=10_000_000)
    kind: str = Field("otc", pattern="^(rx|otc|para|service)$")


class SimulateIn(BaseModel):
    patient_ref: str | None = None
    channel: str = Field("in_store", pattern="^(in_store|eshop)$")
    lines: list[SimLine] = Field(..., min_length=1, max_length=100)


@router.post("/simulate")
async def simulate(body: SimulateIn, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    """Τι θα έδινε αυτό το καλάθι — ΧΩΡΙΣ να γράψει τίποτα."""
    from app.services import loyalty_program
    return await loyalty_program.simulate(ctx.tenant_id, [ln.model_dump() for ln in body.lines],
                                          patient_ref=body.patient_ref, channel=body.channel)


@router.get("/events")
async def events_list(patient_ref: str | None = None, offer_id: str | None = None, limit: int = 100,
                      ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    from app.repositories.loyalty_offers import LoyaltyEventsRepository
    return {"items": await LoyaltyEventsRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).list_events(
        limit=max(1, min(limit, 500)), patient_ref=patient_ref, offer_id=offer_id)}


@router.get("/events/{event_id}")
async def events_get(event_id: str, ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    from fastapi import HTTPException
    from app.repositories.loyalty_offers import LoyaltyEventsRepository
    ev = await LoyaltyEventsRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).get(event_id)
    if not ev:
        raise HTTPException(404, "not_found")
    return ev


@router.get("/audit")
async def audit(ctx: TenantContext = Depends(require(_PERM, module=_MODULE))):
    from app.repositories.loyalty_offers import LoyaltyAuditRepository
    return {"items": await LoyaltyAuditRepository(tenant_id=ctx.tenant_id).recent()}
