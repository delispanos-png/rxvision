"""Δίκτυο φαρμακείων — κονσόλα του owner (Φάση 1, 01/12/2026). Βλ. services/network_service.py.

GET  /network                         → το δίκτυο του φαρμακείου (ή {network: null, can_convert})
POST /network/slots/{n}/activate      → θέση n → νέο φαρμακείο-υποκατάστημα (μόνο ο owner του κεντρικού)
GET  /network/quote?add=N             → Φάση 3: κόστος προσθήκης N φαρμακείων (αναλογικά, πριν την πληρωμή)
POST /network/expand                  → Φάση 3: προσθήκη φαρμακείων ή μετατροπή μεμονωμένου σε δίκτυο
POST /network/reduce                  → Φάση 3: λιγότερα (κενά) φαρμακεία από την επόμενη ανανέωση
"""

from __future__ import annotations

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.db import shared_db
from app.core.deps import TenantContext, get_current_context, require
from app.services import network_service as ns

router = APIRouter()


class MemberIn(BaseModel):
    afm: str = Field("", max_length=20)
    name: str = Field("", max_length=160)
    title: str = Field("", max_length=160)
    doy: str = Field("", max_length=80)
    address: str = Field("", max_length=160)
    postal_code: str = Field("", max_length=10)
    city: str = Field("", max_length=80)


class ExpandIn(BaseModel):
    add: int = Field(..., ge=1, le=49)
    afm_mode: str = Field("same", pattern="^(same|different)$")
    billing_mode: str = Field("single", pattern="^(single|per_pharmacy)$")
    members: list[MemberIn] = Field(default_factory=list, max_length=49)


class ReduceIn(BaseModel):
    count: int = Field(..., ge=1, le=50)


class ActivateIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    address: str = Field("", max_length=160)
    city: str = Field("", max_length=80)
    postal_code: str = Field("", max_length=10)
    phone: str = Field("", max_length=30)


async def _user(ctx: TenantContext) -> dict:
    try:
        u = await shared_db()["users"].find_one({"_id": ObjectId(ctx.user_id)})
    except Exception:  # noqa: BLE001
        u = None
    if not u:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden")
    return u


@router.get("")
async def get_network(ctx: TenantContext = Depends(get_current_context)):
    db = shared_db()
    net = await ns.for_tenant(db, ctx.tenant_id)
    if not net:
        # μεμονωμένο φαρμακείο: ο owner μπορεί να το κάνει δίκτυο (Φάση 3) — μόνο ελληνικό, ενεργή συνδρομή
        u = await _user(ctx)
        sub = await db["subscriptions"].find_one({"tenant_id": ctx.tenant_id}, {"status": 1, "plan": 1}) or {}
        t = await db["tenants"].find_one({"_id": ctx.tenant_id}, {"country": 1}) or {}
        can = (await ns.is_owner(db, ctx.tenant_id, u) and sub.get("status") in ("active", "past_due")
               and bool(sub.get("plan")) and (t.get("country") or "GR") == "GR")
        return {"network": None, "can_convert": can}
    manage = await ns.can_manage(db, net, await _user(ctx))
    if not manage:
        # υποκατάστημα/υπάλληλος: μόνο ότι ανήκει σε δίκτυο — όχι τα άλλα φαρμακεία
        return {"network": {"member": True, "manage": False, "head": ctx.tenant_id == net["head_tenant_id"]}}
    return {"network": {**await ns.summary(db, net), "member": True, "manage": True,
                        "current_tenant_id": ctx.tenant_id}}


@router.post("/slots/{n}/activate", status_code=201)
async def activate_slot(n: int, body: ActivateIn, ctx: TenantContext = Depends(require("settings:write"))):
    db = shared_db()
    net = await ns.for_tenant(db, ctx.tenant_id)
    user = await _user(ctx)
    if not net or not await ns.can_manage(db, net, user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "network_owner_only")
    try:
        return await ns.activate_slot(db, net=net, n=n, user=user, name=body.name, address=body.address,
                                      city=body.city, postal_code=body.postal_code, phone=body.phone)
    except ns.NetworkError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))


def _err(exc: Exception) -> HTTPException:
    code = str(exc)
    st = (status.HTTP_402_PAYMENT_REQUIRED if code in ("card_required", "charge_failed")
          else status.HTTP_403_FORBIDDEN if code == "network_owner_only" else status.HTTP_409_CONFLICT)
    return HTTPException(st, code)


@router.get("/quote")
async def quote(add: int, ctx: TenantContext = Depends(require("billing:manage"))):
    """Ποτέ χρέωση που ο πελάτης δεν έχει δει: το ποσό φαίνεται πριν πατήσει «Πληρωμή»."""
    try:
        q = await ns.expansion_quote(shared_db(), ctx.tenant_id, add)
    except ns.NetworkError as exc:
        raise _err(exc)
    return {k: v for k, v in q.items() if k != "period_end"} | {"period_end": q.get("period_end")}


@router.post("/expand")
async def expand(body: ExpandIn, ctx: TenantContext = Depends(require("billing:manage"))):
    db = shared_db()
    try:
        return await ns.expand(db, tenant_id=ctx.tenant_id, user=await _user(ctx), add=body.add,
                               afm_mode=body.afm_mode, billing_mode=body.billing_mode,
                               members=[m.model_dump() for m in body.members])
    except ns.NetworkError as exc:
        raise _err(exc)


@router.post("/reduce")
async def reduce(body: ReduceIn, ctx: TenantContext = Depends(require("billing:manage"))):
    try:
        return await ns.schedule_reduce(shared_db(), tenant_id=ctx.tenant_id, user=await _user(ctx),
                                        new_count=body.count)
    except ns.NetworkError as exc:
        raise _err(exc)


@router.post("/branches/{branch_tid}/remove")
async def remove_branch(branch_tid: str, ctx: TenantContext = Depends(require("billing:manage"))):
    """Ενεργό φαρμακείο εκτός δικτύου ΑΠΟ ΤΗΝ ΕΠΟΜΕΝΗ ΑΝΑΝΕΩΣΗ (ως τότε είναι πληρωμένο)."""
    try:
        return await ns.schedule_remove(shared_db(), tenant_id=ctx.tenant_id, user=await _user(ctx),
                                        branch_tid=branch_tid)
    except ns.NetworkError as exc:
        raise _err(exc)


@router.post("/branches/{branch_tid}/keep")
async def keep_branch(branch_tid: str, ctx: TenantContext = Depends(require("billing:manage"))):
    try:
        return await ns.cancel_remove(shared_db(), tenant_id=ctx.tenant_id, user=await _user(ctx),
                                      branch_tid=branch_tid)
    except ns.NetworkError as exc:
        raise _err(exc)
