"""Εμπορικό πρόγραμμα (services/commercial_systems.py) + Partner API 1.3.0: ό,τι κάνει η γέφυρα SoftOne
το κάνει και το API, με το ΙΔΙΟ κλείδωμα. Κανένα δίκτυο — mongomock."""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from tests.test_softone_erp import erp, mem  # noqa: F401  (fixtures)

T = "T-ERP"


def _ctx(scopes=("items:write", "stock:write", "sales:write")):
    from app.api.partner.deps import PartnerContext
    return PartnerContext(tenant_id=T, key_id="k1", key_name="test", scopes=list(scopes))


async def _prod(db, bc):
    return await db["pharmacy_products"].find_one({"tenant_id": T, "barcode": bc})


async def test_catalog_seeds_defaults_and_bridge_only_for_softone(mem):  # noqa: F811
    from app.services import commercial_systems as cs
    ids = [s["id"] for s in await cs.list_systems()]
    assert ids[:3] == ["softone", "ilyda", "csa"] and "other" in ids
    assert (await cs.get_system("softone"))["free_sales"] == "free"
    assert (await cs.get_system("ilyda"))["free_sales"] == "charged"
    with pytest.raises(ValueError, match="bad_method"):
        await cs.save_system({"id": "newco", "name": "NewCo", "method": "softone_bridge"})
    with pytest.raises(ValueError, match="bad_scope"):            # ποτέ δεδομένα υγείας στο κλειδί
        await cs.save_system({"id": "newco", "name": "NewCo", "scopes": ["patients:read"]})
    s = await cs.save_system({"id": "newco", "name": "NewCo"})
    assert s["method"] == "partner_api" and "items:write" in s["scopes"]


async def test_set_system_enables_free_sales_and_softone_bridge_implies_softone(erp, mem):  # noqa: F811
    from app.services import commercial_systems as cs
    # η γέφυρα SoftOne συνδέθηκε (fixture) πριν οριστεί πρόγραμμα → θεωρείται SoftOne
    assert await cs.tenant_system_id(T) == "softone"
    with pytest.raises(ValueError, match="softone_linked"):
        await cs.set_tenant_system(T, "ilyda")
    e, _ = erp
    await e.unlink(T)
    await cs.set_tenant_system(T, "ilyda", by="admin")
    t = await mem["tenants"].find_one({"_id": T})
    assert t["commercial_system"]["id"] == "ilyda" and t["modules"]["free_sales"] == "enabled"
    acc = await cs.free_sales_access(T)
    assert acc == {"visible": True, "billing": "charged", "system": "Ιλύδα", "system_id": "ilyda"}
    await cs.set_tenant_system(T, None)
    t = await mem["tenants"].find_one({"_id": T})
    assert "commercial_system" not in t and "free_sales" not in (t.get("modules") or {})


async def test_api_items_claim_by_barcode_lock_and_reject_softone_items(erp, mem):  # noqa: F811
    from app.api.partner.schemas import ItemIn
    from app.api.partner.v1 import items
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    from app.services import commercial_systems as cs
    e, _ = erp
    await e.sync_tenant(T)                                    # 3 είδη της γέφυρας SoftOne
    # ΧΩΡΙΣ πρόγραμμα API → 409 (η γέφυρα SoftOne κατέχει τα είδη)
    with pytest.raises(HTTPException) as ex:
        await items([ItemIn(ref="A1", barcode="999")], ctx=_ctx())
    assert ex.value.status_code == 409 and ex.value.detail["error"] == "bridge_managed"

    await e.unlink(T)
    await cs.set_tenant_system(T, "ilyda")
    repo = PharmacyCatalogRepository(tenant_id=T)
    await repo.update_one({"barcode": "5200000000002"}, {"$set": {"erp_mtrl": 2}})   # ξανά SoftOne (σύγκρουση)
    await mem["pharmacy_products"].insert_one({"tenant_id": T, "barcode": "777", "name": "Δικό μου",
                                               "price_cents": 100, "photo_url": "x.jpg", "stock_qty": 1})
    r = await items([ItemIn(ref="A1", barcode="777", name="ΕΡΡ όνομα", retail_cents=350, vat_pct=24, stock_qty=5),
                     ItemIn(ref="A2", barcode="888", name="Νέο", retail_cents=200, vat_pct=6),
                     ItemIn(ref="A3", barcode="5200000000002", name="X")], ctx=_ctx())
    assert r["added"] == 1 and r["updated"] == 1
    assert [x["reason"] for x in r["rejected"]] == ["owned_elsewhere"]
    p = await _prod(mem, "777")
    assert p["erp_source"] == "ilyda" and p["erp_ref"] == "A1" and p["name"] == "ΕΡΡ όνομα"
    assert p["photo_url"] == "x.jpg" and p["stock_qty"] == 5          # κρατά τα δικά του
    assert (await _prod(mem, "888"))["type"] == "rx_medicine"         # ΦΠΑ 6% → φάρμακο
    # ΚΛΕΙΔΩΜΑ: ο φαρμακοποιός δεν αλλάζει τιμή/απόθεμα, αλλάζει περιγραφή
    await repo.upsert({"barcode": "777", "name": "άλλο", "price_cents": 1, "description_short": "ok"})
    p = await _prod(mem, "777")
    assert p["price_cents"] == 350 and p["name"] == "ΕΡΡ όνομα" and p["description_short"] == "ok"
    # δεύτερη αποστολή με ref → ίδιο είδος, όχι νέο
    r = await items([ItemIn(ref="A1", barcode="777", retail_cents=400, active=False)], ctx=_ctx())
    assert r["updated"] == 1 and (await _prod(mem, "777"))["active"] is False


async def test_stock_movements_rejected_on_items_owned_by_another_system(erp, mem):  # noqa: F811
    from app.api.partner.schemas import StockMovementIn
    from app.api.partner.v1 import stock_movements
    e, _ = erp
    await e.sync_tenant(T)                                    # είδη SoftOne (erp_mtrl)
    await mem["pharmacy_products"].insert_one({"tenant_id": T, "barcode": "free1", "stock_qty": 3})
    r = await stock_movements([StockMovementIn(barcode="5200000000001", kind="receipt", quantity=5),
                               StockMovementIn(barcode="free1", kind="receipt", quantity=2)], ctx=_ctx())
    assert r["accepted"] == 1 and r["rejected"][0]["reason"] == "erp_managed"
    assert (await _prod(mem, "5200000000001"))["stock_qty"] == 8     # ανέγγιχτο
    assert (await _prod(mem, "free1"))["stock_qty"] == 5


async def test_sales_resend_identical_is_duplicate_changed_is_update_cancel_drops_total(mem):  # noqa: F811
    from app.api.partner.schemas import SaleIn
    from app.api.partner.v1 import sales
    from app.repositories.pos_sales import PosSalesRepository
    when = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
    base = {"external_id": "POS-1", "sold_at": when,
            "lines": [{"barcode": "1", "quantity": 2, "unit_price_cents": 219, "kind": "otc"}]}
    r = await sales([SaleIn(**base)], ctx=_ctx())
    assert r["accepted"] == 1
    r = await sales([SaleIn(**base)], ctx=_ctx())
    assert r["duplicate"] == 1 and r["updated"] == 0
    r = await sales([SaleIn(**{**base, "lines": [{"barcode": "1", "quantity": 3, "unit_price_cents": 219}]})],
                    ctx=_ctx())
    assert r["updated"] == 1
    repo = PosSalesRepository(tenant_id=T)
    lo, hi = datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 31, tzinfo=timezone.utc)
    page = await repo.page(date_from=lo, date_to=hi, kind=None, q=None, page=1, size=50)
    assert page["total"] == 1 and page["items"][0]["total_cents"] == 657 and page["items"][0]["revision"] == 2
    assert "fingerprint" not in page["items"][0] and "api_key_id" not in page["items"][0]
    await sales([SaleIn(**{**base, "cancelled": True})], ctx=_ctx())
    # (τα σύνολα με ζώνη ώρας δεν τα υποστηρίζει το mongomock — ελέγχουμε το φίλτρο που χρησιμοποιούν)
    live = await mem["pos_sales"].count_documents({"tenant_id": T, "cancelled": {"$ne": True}})
    assert live == 0 and await mem["pos_sales"].count_documents({"tenant_id": T}) == 1


async def test_sales_before_the_hdika_window_are_rejected_and_purged_with_prescriptions(mem, monkeypatch):  # noqa: F811
    """Πωλήσεις και συνταγές ΗΔΥΚΑ καλύπτουν ΠΑΝΤΑ την ίδια περίοδο (data_retention.tenant_cutoff)."""
    from app.api.partner.schemas import SaleIn
    from app.api.partner.v1 import sales
    from app.services import data_retention
    line = [{"barcode": "1", "quantity": 1, "unit_price_cents": 100}]
    now = datetime.now(tz=timezone.utc)
    start = data_retention.cutoff_for(36, now)
    old = SaleIn(external_id="OLD", sold_at=start.replace(day=1) - timedelta(days=1), lines=line)
    new = SaleIn(external_id="NEW", sold_at=start + timedelta(days=1), lines=line)
    r = await sales([old, new], ctx=_ctx())
    assert r["accepted"] == 1 and r["rejected"][0]["reason"] == "before_data_window"
    assert await mem["pos_sales"].count_documents({"tenant_id": T}) == 1
    # Μια πώληση που ήταν μέσα στο παράθυρο και τώρα βγήκε: σβήνεται μαζί με τις συνταγές.
    await mem["pos_sales"].insert_one({"tenant_id": T, "external_id": "AGED",
                                       "sold_at": start - timedelta(days=10)})
    res = await data_retention.purge_old(mem)
    assert res["pos_sales"] == 1
    assert sorted([d["external_id"] async for d in mem["pos_sales"].find({"tenant_id": T})]) == ["NEW"]
