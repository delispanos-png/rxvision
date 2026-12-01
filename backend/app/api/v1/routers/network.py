"""Δίκτυο φαρμακείων — κονσόλα του owner (Φάση 1, 01/12/2026). Βλ. services/network_service.py.

GET  /network                         → το δίκτυο του φαρμακείου (ή {network: null})
POST /network/slots/{n}/activate      → θέση n → νέο φαρμακείο-υποκατάστημα (μόνο ο owner του κεντρικού)
"""

from __future__ import annotations

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.db import shared_db
from app.core.deps import TenantContext, get_current_context, require
from app.services import network_service as ns

router = APIRouter()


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
        return {"network": None}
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
