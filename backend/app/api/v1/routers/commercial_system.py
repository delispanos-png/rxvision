"""Εμπορικό πρόγραμμα + Ελεύθερες πωλήσεις — πλευρά ΦΑΡΜΑΚΟΠΟΙΟΥ.

Το πρόγραμμα το ορίζει ΜΟΝΟ το adminpanel (services/commercial_systems.py). Εδώ ο φαρμακοποιός βλέπει τι
ισχύει για το δικό του και, για πρόγραμμα μέσω API, εκδίδει το κλειδί με τα σωστά δικαιώματα.
Στοιχεία σύνδεσης ERP (γέφυρα SoftOne) δεν επιστρέφονται ΠΟΤΕ — μόνο κατάσταση.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.core.deps import TenantContext, require
from app.repositories.base import jsonsafe
from app.services import api_keys, commercial_systems

router = APIRouter()
_ATHENS = ZoneInfo("Europe/Athens")


@router.get("/commercial-system")
async def my_system(ctx: TenantContext = Depends(require("settings:read"))):
    from app.services.softone_erp import warehouse_status
    s = await commercial_systems.tenant_system(ctx.tenant_id)
    if not s:
        return {"system": None}
    keys = [k for k in await api_keys.list_for(ctx.tenant_id) if k.get("system") == s["id"]]
    bridge = await warehouse_status(ctx.tenant_id) if s["method"] == "softone_bridge" else None
    return jsonsafe({
        "system": {"id": s["id"], "name": s["name"], "method": s["method"], "instructions": s["instructions"],
                   "scopes": {k: api_keys.SCOPES.get(k, k) for k in s["scopes"]},
                   "free_sales": s["free_sales"]},
        "bridge": bridge, "keys": keys,
        "api_docs": "https://api.rxvision.gr/docs",
    })


@router.post("/commercial-system/key", status_code=status.HTTP_201_CREATED)
async def issue_key(ctx: TenantContext = Depends(require("settings:write"))):
    """Κλειδί για το εμπορικό πρόγραμμα: ΜΟΝΟ τα δικαιώματα που ορίζει ο κατάλογος (ποτέ δεδομένα υγείας).
    Το πλήρες κλειδί επιστρέφεται ΜΙΑ φορά."""
    s = await commercial_systems.tenant_system(ctx.tenant_id)
    if not s:
        raise HTTPException(status.HTTP_409_CONFLICT, detail={
            "error": "no_system", "message": "Δεν έχει οριστεί εμπορικό πρόγραμμα για το φαρμακείο σου.",
            "hint": "Επικοινώνησε μαζί μας για να το ορίσουμε."})
    k = await api_keys.create(ctx.tenant_id, name=f"Εμπορικό: {s['name']}", scopes=s["scopes"],
                              by=ctx.user_id, ttl_days=api_keys.MAX_TTL_DAYS, system=s["id"])
    return k


# ── Γέφυρα SoftOne: «τι θέλεις να ενημερώνω και πώς» (ρύθμιση από τον ΦΑΡΜΑΚΟΠΟΙΟ) ─────────────────
class BridgeIn(BaseModel):
    company: int
    branch: int
    whouses: list[int] = Field(..., min_length=1, max_length=20)
    sync_items: bool = True
    sync_stock: bool = True
    sync_sales: bool = True
    stock_basis: str = "available"


def _bridge_fail(exc) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT if exc.code in (
        "not_linked", "stock_needs_items", "nothing_selected", "bad_option", "setup_company", "setup_whouse")
        else status.HTTP_502_BAD_GATEWAY, detail={"error": exc.code, "detail": exc.detail})


async def _bridge_state(ctx: TenantContext) -> dict:
    from app.services import softone_erp as erp
    s = await commercial_systems.tenant_system(ctx.tenant_id)
    st = await erp.state(ctx.tenant_id)
    if not s or s["method"] != "softone_bridge" or not st.get("connection_id"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail={
            "error": "not_linked", "message": "Η άμεση σύνδεση με το SoftOne δεν έχει ενεργοποιηθεί ακόμη.",
            "hint": "Επικοινώνησε μαζί μας για να την ενεργοποιήσουμε."})
    return st


@router.get("/commercial-system/bridge/options")
async def bridge_options(ctx: TenantContext = Depends(require("settings:write"))):
    """Εταιρείες → υποκαταστήματα/αποθήκες, ζωντανά από το ERP του φαρμακείου (ποτέ στοιχεία σύνδεσης)."""
    from app.services import softone_erp as erp
    st = await _bridge_state(ctx)
    try:
        params = await erp.get_params(st["connection_id"])
    except erp.ErpError as exc:
        raise _bridge_fail(exc) from None
    return jsonsafe({**params, "current": await erp.warehouse_status(ctx.tenant_id)})


@router.put("/commercial-system/bridge")
async def bridge_configure(body: BridgeIn, ctx: TenantContext = Depends(require("settings:write"))):
    from app.services import softone_erp as erp
    from app.workers.softone_erp import sync_one
    await _bridge_state(ctx)
    try:
        st = await erp.configure(ctx.tenant_id, company=body.company, branch=body.branch, whouses=body.whouses,
                                 sync_items=body.sync_items, sync_stock=body.sync_stock, sync_sales=body.sync_sales,
                                 stock_basis=body.stock_basis, by=ctx.user_id)
    except erp.ErpError as exc:
        raise _bridge_fail(exc) from None
    sync_one.delay(ctx.tenant_id, not st.get("items_last_sync"))
    return jsonsafe({"bridge": await erp.warehouse_status(ctx.tenant_id), "queued": True})


@router.post("/commercial-system/bridge/sync")
async def bridge_sync(ctx: TenantContext = Depends(require("settings:write"))):
    from app.workers.softone_erp import sync_one
    st = await _bridge_state(ctx)
    if st.get("company") is None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail={"error": "not_set_up"})
    sync_one.delay(ctx.tenant_id, False)
    return {"ok": True, "queued": True}


# ── Ελεύθερες πωλήσεις ───────────────────────────────────────────────────────────────────────
async def _access(ctx: TenantContext) -> dict:
    a = await commercial_systems.free_sales_access(ctx.tenant_id)
    if not a["visible"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail={
            "error": "no_commercial_system",
            "message": "Οι ελεύθερες πωλήσεις έρχονται από το εμπορικό σου πρόγραμμα.",
            "hint": "Επικοινώνησε μαζί μας για να συνδέσουμε το εμπορικό σου πρόγραμμα."})
    return a


def _bounds(date_from: str | None, date_to: str | None) -> tuple[datetime, datetime]:
    """Ημερομηνίες (YYYY-MM-DD, ώρα Ελλάδας) → [αρχή, τέλος) σε UTC. Προεπιλογή: τρέχων μήνας."""
    today = datetime.now(tz=_ATHENS).date()
    try:
        d0 = datetime.strptime(date_from, "%Y-%m-%d").date() if date_from else today.replace(day=1)
        d1 = datetime.strptime(date_to, "%Y-%m-%d").date() if date_to else today
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "bad_date") from None
    if d1 < d0:
        d0, d1 = d1, d0
    lo = datetime(d0.year, d0.month, d0.day, tzinfo=_ATHENS).astimezone(timezone.utc)
    hi = (datetime(d1.year, d1.month, d1.day, tzinfo=_ATHENS) + timedelta(days=1)).astimezone(timezone.utc)
    return lo, hi


@router.get("/free-sales/summary")
async def free_sales_summary(date_from: str | None = None, date_to: str | None = None,
                             ctx: TenantContext = Depends(require("dashboard:read"))):
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    from app.repositories.pos_sales import PosSalesRepository
    access = await _access(ctx)
    lo, hi = _bounds(date_from, date_to)
    s = await PosSalesRepository(tenant_id=ctx.tenant_id).summary(date_from=lo, date_to=hi)
    bcs = [t["barcode"] for t in s["top"] if t["barcode"]]
    names = {p["barcode"]: p.get("name") for p in await PharmacyCatalogRepository(tenant_id=ctx.tenant_id)
             .find_all({"barcode": {"$in": bcs}})} if bcs else {}
    for t in s["top"]:
        t["name"] = names.get(t["barcode"])
    return jsonsafe({**s, "access": access})


@router.get("/free-sales")
async def free_sales_list(date_from: str | None = None, date_to: str | None = None, kind: str | None = None,
                          q: str | None = None, page: int = Query(1, ge=1), size: int = Query(50, ge=1, le=200),
                          ctx: TenantContext = Depends(require("dashboard:read"))):
    from app.repositories.pos_sales import PosSalesRepository
    await _access(ctx)
    lo, hi = _bounds(date_from, date_to)
    return jsonsafe(await PosSalesRepository(tenant_id=ctx.tenant_id).page(
        date_from=lo, date_to=hi, kind=kind if kind in ("rx", "otc", "para", "service") else None,
        q=q, page=page, size=size))
