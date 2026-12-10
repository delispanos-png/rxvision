"""SoftOne ERP φαρμακείων (services/softone_erp.py): είσοδος/επανάληψη, σελιδοποίηση, upsert ανά id,
ανενεργά, κλείδωμα πεδίων στην Αποθήκη. Ψεύτικο ERP με httpx.MockTransport — ΚΑΝΕΝΑ πραγματικό δίκτυο."""
import json

import httpx
import pytest

T = "T-ERP"


@pytest.fixture
async def mem(monkeypatch):
    from mongomock_motor import AsyncMongoMockClient

    from app.core import db as core_db
    from app.core import shared_cache
    mock = AsyncMongoMockClient(tz_aware=True)
    monkeypatch.setattr(core_db, "get_client", lambda: mock)
    locks: set[str] = set()

    async def claim(k, ttl):
        if k in locks:
            return False
        locks.add(k)
        return True

    async def release(k):
        locks.discard(k)
    monkeypatch.setattr(shared_cache, "claim", claim)
    monkeypatch.setattr(shared_cache, "release", release)
    db = core_db.shared_db()
    await db["tenants"].insert_one({"_id": T, "country": "GR"})
    return db


class FakeErp:
    """Ελάχιστο ERP: login → clientID, get_params, get_items/get_stocks με offset/has_more/server_time."""

    def __init__(self, items, stocks=None, sales=None):
        self.items = items
        self.stocks = stocks                     # None → απόθεμα από τα `stock` των ειδών (ανά αποθήκη)
        self.sales = sales if sales is not None else []
        self.logins = 0
        self.auths = 0
        self.expire_next = False
        self.fail_on_offset = None
        self.calls: list[tuple[str, dict]] = []
        self.server_time = "2026-12-10 10:00:00"

    def handler(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        path = req.url.path
        if path.endswith("/s1services"):
            if body.get("service") == "authenticate":
                self.auths += 1
                return httpx.Response(200, json={"success": True, "clientID": f"auth-{body['clientID']}"})
            self.logins += 1
            out = {"success": True, "clientID": f"cid-{self.logins}"}
            if "COMPANY" not in body:            # είσοδος χωρίς εταιρεία → λίστα εταιρειών (objs)
                out["objs"] = [{"COMPANY": "1001", "BRANCH": "1000", "MODULE": "0", "REFID": "9"}]
            return httpx.Response(200, json=out)
        fn = path.rsplit("/", 1)[-1]
        self.calls.append((fn, body))
        if self.expire_next:
            self.expire_next = False
            return httpx.Response(200, json={"success": False, "error": "Invalid clientID / session expired"})
        if fn == "get_params":
            return httpx.Response(200, json={"success": True, "data": [
                {"company": 1001, "name": "Φαρμακείο", "branches": [{"branch": 1000, "name": "Κεντρικό"}],
                 "whouses": [{"whouse": 1000, "name": "Κύρια αποθήκη"}, {"whouse": 1001, "name": "Υπόγειο"}]}]})
        if fn == "get_sales" and self.sales is None:
            return httpx.Response(200, json={"success": False, "error": "Unknown function get_sales"})
        if fn == "get_stocks":
            w = body.get("whouse")
            rows = self.stocks if self.stocks is not None else [
                {"id": i["id"], "whouse": w, **(i.get("stock") or {}), "_changed": i.get("_changed", "")}
                for i in self.items if i.get("stock")]
            rows = [r for r in rows if r.get("whouse", w) == w]
        else:
            rows = {"get_items": self.items, "get_sales": self.sales}[fn]
        if fn == "get_sales" and body.get("from_date"):
            rows = [r for r in rows if body["from_date"] <= r["trndate"] <= body.get("to_date", "9999")]
        if body.get("timestamp"):
            rows = [r for r in rows if r.get("_changed", "") >= body["timestamp"]]
        off, lim = int(body.get("offset", 0)), int(body.get("limit", 100))
        if self.fail_on_offset is not None and off == self.fail_on_offset:
            return httpx.Response(200, json={"success": False, "error": "SQL error"})
        page = [{k: v for k, v in r.items() if k != "_changed"} for r in rows[off:off + lim]]
        more = off + lim < len(rows)
        st = self.server_time if off == 0 else "2099-01-01 00:00:00"   # ΜΟΝΟ η 1η σελίδα μετρά
        # windows-1253 + χαρακτήρας ελέγχου μέσα σε κείμενο (όπως το πραγματικό ERP)
        raw = json.dumps({"success": True, "count": len(rows), "offset": off + lim, "has_more": more,
                          "server_time": st, "data": page}, ensure_ascii=False).replace("@TAB@", "\t")
        return httpx.Response(200, content=raw.encode("windows-1253"),
                              headers={"content-type": "application/json; charset=windows-1253"})


def item(i, **kw):
    base = {"id": i, "code": f"C{i}", "code1": f"52000000000{i:02d}", "code2": None, "name": f"Είδος {i}",
            "active": True, "vat_percent": 24, "wholesale_price": 2.1, "retail_price": 3.5,
            "barcodes": [f"52000000000{i:02d}"], "mtrunit_shortcut": "ΤΕΜ",
            "stock": {"whouse": 1000, "stock": 10, "reserved": 2, "available": 8}, "_changed": "2026-12-01"}
    base.update(kw)
    return base


@pytest.fixture
async def erp(mem, monkeypatch):
    from app.services import softone_erp as e
    fake = FakeErp([item(1), item(2), item(3)])
    real = httpx.AsyncClient
    monkeypatch.setattr(e.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(fake.handler)))
    monkeypatch.setattr(e, "PAGE", 2)
    e._SESSIONS.clear()
    c = await e.save_connection({"name": "Test ERP", "domain": "testpharm", "username": "u", "password": "p",
                                 "app_id": "1", "refid": "9"})
    await e.assign(T, c["id"])                                   # admin: ποια εγκατάσταση
    await e.configure(T, company=1001, branch=1000, whouses=[1000])   # φαρμακοποιός: τι και πώς
    return e, fake


async def _prod(db, bc):
    return await db["pharmacy_products"].find_one({"tenant_id": T, "barcode": bc})


def test_mapping_cents_barcode_and_available_stock():
    from app.services.softone_erp import barcodes_of, stock_fields, to_fields
    it = item(7, code1="", barcodes=["111", "222"], retail_price="3,49")
    assert barcodes_of(it) == ("111", ["222"])
    assert barcodes_of({"id": 1, "code": "X9", "barcodes": []}) == ("X9", [])
    f = to_fields(it)
    assert f["price_cents"] == 349 and f["wholesale_cents"] == 210 and f["vat_rate"] == 24
    assert f["erp_mtrl"] == 7 and "stock_qty" not in f                 # απόθεμα ΜΟΝΟ από get_stocks
    neg = stock_fields({"1000": {"stock": 1, "reserved": 4, "available": -3}})
    assert neg["stock_qty"] == 0 and neg["erp_stock"]["available"] == -3   # αρνητικό διαθέσιμο → 0
    two = {"1000": {"stock": 10, "reserved": 2, "available": 8}, "1001": {"stock": 5, "reserved": 0, "available": 5}}
    assert stock_fields(two)["stock_qty"] == 13 and stock_fields(two, "stock")["stock_qty"] == 15


def test_domain_is_never_a_free_url():
    from app.services.softone_erp import ErpError, base_url
    assert base_url("DokosHome") == "https://dokoshome.oncloud.gr/s1services"
    for bad in ("evil.com/x", "a..b", "-x", "x" * 70, "http://x"):
        with pytest.raises(ErpError):
            base_url(bad)


async def test_full_sync_pages_and_first_page_server_time(erp, mem):
    e, fake = erp
    res = await e.sync_tenant(T)
    assert res["ok"] and res["items"]["added"] == 3 and res["items"]["full"]
    p = await _prod(mem, "5200000000001")
    assert p["erp_mtrl"] == 1 and p["price_cents"] == 350 and p["stock_qty"] == 8 and p["origin"] == "softone"
    assert p["type"] == "parapharmacy" and p["for_sale"] is False
    st = await e.state(T)
    assert st["items_last_sync"] == "2026-12-10 10:00:00"     # της ΠΡΩΤΗΣ σελίδας, όχι της τελευταίας
    assert st["stocks_last_syncs"] == {"1000": "2026-12-10 10:00:00"} and st["stocks_full_at"]
    # σειριακές σελίδες 0 → 2 (PAGE=2)
    assert [b["offset"] for f, b in fake.calls if f == "get_items"] == [0, 2]


async def test_session_error_relogs_once(erp):
    e, fake = erp
    before = fake.logins
    fake.expire_next = True
    await e.sync_tenant(T)
    assert fake.logins == before + 1


async def test_failed_page_keeps_old_last_sync(erp, mem):
    e, fake = erp
    await e.sync_tenant(T)
    fake.server_time = "2026-12-11 09:00:00"
    fake.fail_on_offset = 2
    for r in fake.items:
        r["_changed"] = "2026-12-11"
    with pytest.raises(e.ErpError):
        await e.sync_tenant(T)
    st = await e.state(T)
    assert st["items_last_sync"] == "2026-12-10 10:00:00"      # επανάληψη από την παλιά τιμή
    assert st["last_result"]["ok"] is False and st["running_since"] is None


async def test_delta_deactivates_never_deletes(erp, mem):
    e, fake = erp
    await e.sync_tenant(T)
    fake.items[1].update(active=False, _changed="2026-12-10 11:00:00")
    await e.sync_tenant(T)
    p = await _prod(mem, "5200000000002")
    assert p is not None and p["active"] is False


async def test_full_sync_deactivates_items_missing_from_erp(erp, mem):
    e, fake = erp
    await e.sync_tenant(T)
    fake.items = fake.items[:2]
    await e.sync_tenant(T, full=True)
    assert (await _prod(mem, "5200000000003"))["active"] is False
    assert (await _prod(mem, "5200000000001"))["active"] is True


async def test_existing_product_is_claimed_by_barcode_not_duplicated(erp, mem):
    e, fake = erp
    await mem["pharmacy_products"].insert_one({"tenant_id": T, "barcode": "5200000000001", "name": "Δικό μου",
                                               "price_cents": 999, "description_short": "κράτα με",
                                               "for_sale": True, "stock_qty": 1})
    await e.sync_tenant(T)
    rows = [d async for d in mem["pharmacy_products"].find({"tenant_id": T, "barcode": "5200000000001"})]
    assert len(rows) == 1
    p = rows[0]
    assert p["erp_mtrl"] == 1 and p["price_cents"] == 350 and p["name"] == "Είδος 1"
    assert p["description_short"] == "κράτα με" and p["for_sale"] is True     # του φαρμακοποιού: μένουν


async def test_barcode_owned_by_another_erp_item_is_a_conflict(erp, mem):
    e, fake = erp
    fake.items.append(item(9, code1="5200000000001", barcodes=[]))     # ίδιο barcode με το είδος 1
    res = await e.sync_tenant(T)
    assert res["items"]["conflicts"] == 1
    assert await mem["pharmacy_products"].count_documents({"tenant_id": T}) == 3


async def test_stock_delta_updates_by_mtrl(erp, mem):
    e, fake = erp
    await e.sync_tenant(T)
    fake.stocks = [{"id": 2, "whouse": 1000, "stock": 5, "reserved": 0, "available": 5, "_changed": "2026-12-11"}]
    res = await e.sync_tenant(T)
    assert res["stocks"]["matched"] == 1
    assert (await _prod(mem, "5200000000002"))["stock_qty"] == 5


async def test_one_job_per_erp_at_a_time(erp):
    e, fake = erp
    from app.core import shared_cache
    st = await e.state(T)
    assert await shared_cache.claim(f"softone_erp:lock:{st['connection_id']}", 60)
    with pytest.raises(e.ErpError) as ex:
        await e.sync_tenant(T)
    assert ex.value.code == "busy"


async def test_warehouse_edits_cannot_touch_erp_fields(erp, mem):
    e, fake = erp
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    await e.sync_tenant(T)
    repo = PharmacyCatalogRepository(tenant_id=T)
    await repo.upsert({"barcode": "5200000000001", "name": "Αλλαγμένο", "price_cents": 1, "stock_qty": 99,
                       "description_short": "νέα περιγραφή", "source": "manual"})
    p = await _prod(mem, "5200000000001")
    assert (p["name"], p["price_cents"], p["stock_qty"]) == ("Είδος 1", 350, 8)
    assert p["description_short"] == "νέα περιγραφή"
    assert await repo.apply_stock("5200000000001", delta=5) is None
    assert (await repo.set_flags("5200000000001", active=False))["error"] == "erp_managed"
    assert (await repo.delete("5200000000001"))["error"] == "erp_managed"


async def test_unlink_releases_items(erp, mem):
    e, fake = erp
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    await e.sync_tenant(T)
    res = await e.unlink(T)
    assert res["released"] == 3 and await e.state(T) == {}
    assert await PharmacyCatalogRepository(tenant_id=T).apply_stock("5200000000001", delta=2) == 10


async def test_configure_rejects_unknown_whouse_and_stock_without_items(erp):
    e, fake = erp
    with pytest.raises(e.ErpError) as ex:
        await e.configure(T, company=1001, branch=1000, whouses=[1005])
    assert ex.value.code == "setup_whouse"
    with pytest.raises(e.ErpError) as ex:
        await e.configure(T, company=1001, branch=1000, whouses=[1000], sync_items=False, sync_stock=True)
    assert ex.value.code == "stock_needs_items"


async def test_params_without_setup_company_use_login_then_authenticate(erp):
    e, fake = erp
    e._SESSIONS.clear()
    before = fake.auths
    st = await e.state(T)
    p = await e.get_params(st["connection_id"])
    assert p["companies"][0]["company"] == 1001 and fake.auths == before + 1


async def test_assigned_but_not_set_up_never_syncs(mem, erp):
    e, fake = erp
    await mem["tenants"].insert_one({"_id": "T-NEW", "country": "GR"})
    st = await e.state(T)
    await e.assign("T-NEW", st["connection_id"])
    assert "T-NEW" not in await e.due_tenants()
    with pytest.raises(e.ErpError) as ex:
        await e.sync_tenant("T-NEW")
    assert ex.value.code == "not_set_up"


async def test_multiple_warehouses_sum_and_physical_basis(erp, mem):
    e, fake = erp
    fake.stocks = [{"id": 1, "whouse": 1000, "stock": 10, "reserved": 2, "available": 8, "_changed": "2026-12-01"},
                   {"id": 1, "whouse": 1001, "stock": 4, "reserved": 1, "available": 3, "_changed": "2026-12-01"}]
    await e.configure(T, company=1001, branch=1000, whouses=[1000, 1001])
    await e.sync_tenant(T)
    p = await _prod(mem, "5200000000001")
    assert p["stock_qty"] == 11 and set(p["erp_wh"]) == {"1000", "1001"}
    await e.configure(T, company=1001, branch=1000, whouses=[1000, 1001], stock_basis="stock")
    await e.sync_tenant(T)
    assert (await _prod(mem, "5200000000001"))["stock_qty"] == 14
    # αφαίρεση αποθήκης → μετρά μόνο η 1000 (η 1001 βγαίνει από το άθροισμα)
    await e.configure(T, company=1001, branch=1000, whouses=[1000], stock_basis="stock")
    await e.sync_tenant(T)
    p = await _prod(mem, "5200000000001")
    assert p["stock_qty"] == 10 and set(p["erp_wh"]) == {"1000"}


async def test_stock_sync_off_gives_stock_back_to_pharmacist(erp, mem):
    e, fake = erp
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    await e.sync_tenant(T)
    await e.configure(T, company=1001, branch=1000, whouses=[1000], sync_stock=False)
    repo = PharmacyCatalogRepository(tenant_id=T)
    assert await repo.apply_stock("5200000000001", delta=2) == 10        # ο φαρμακοποιός κινεί απόθεμα
    await repo.upsert({"barcode": "5200000000001", "price_cents": 1, "stock_qty": 50, "source": "manual"})
    p = await _prod(mem, "5200000000001")
    assert p["stock_qty"] == 50 and p["price_cents"] == 350               # τιμή ακόμη του ERP
    fake.calls.clear()
    await e.sync_tenant(T)
    assert not [f for f, _ in fake.calls if f == "get_stocks"]
    await e.configure(T, company=1001, branch=1000, whouses=[1000], sync_stock=True)
    assert await repo.apply_stock("5200000000001", delta=2) is None


async def test_password_never_returned(erp):
    e, fake = erp
    conns = await e.list_connections()
    assert conns and "password" not in conns[0] and conns[0]["has_password"] is True
    assert conns[0]["tenants"] == 1


# ── get_sales (docs/softone-get-sales-spec.md) ───────────────────────────────────────────────────
def sale(i, trndate, **kw):
    base = {"id": i, "fincode": f"ΑΛΠ-Α {i:06d}", "doc_kind": "sale", "trndate": trndate,
            "insdate": f"{trndate} 11:42:05", "cancelled": False, "customer": None, "payment": "Κάρτα",
            "total_value": 14.0, "_changed": trndate,
            "lines": [{"line": 1, "mtrl": 1, "code1": "5200000000001", "qty": 2, "price": 7.0,
                       "discount_value": 0, "vat_percent": 24, "line_value": 14.0}]}
    base.update(kw)
    return base


def test_sale_mapping_return_is_negative_and_kind_from_product():
    from app.services.softone_erp import sale_of
    s = sale_of(sale(5, "2026-12-10", doc_kind="return", total_value=7.0,
                     lines=[{"mtrl": 9, "code1": "X", "qty": 1, "price": 7.0, "line_value": 7.0}]), {9: "otc"})
    assert s["external_id"] == "softone:5" and s["doc_kind"] == "return"
    assert s["total_cents"] == -700 and s["lines"][0]["quantity"] == -1 and s["lines"][0]["kind"] == "otc"
    assert s["sold_at"].hour == 9            # 11:42 ώρα Ελλάδας (χειμώνας) = 09:42 UTC


def _window(monkeypatch, start):
    """Σταθερή αρχή παραθύρου δεδομένων (αλλιώς εξαρτάται από τη σημερινή χρονιά)."""
    from app.services import pos_sales

    async def ws(_tid):
        return start
    monkeypatch.setattr(pos_sales, "window_start", ws)


async def test_sales_backfill_by_month_then_timestamp_update_and_cancel(erp, mem, monkeypatch):
    e, fake = erp
    from datetime import datetime, timezone
    monkeypatch.setattr(e, "_now", lambda: datetime(2026, 12, 10, 12, tzinfo=timezone.utc))
    _window(monkeypatch, datetime(2024, 1, 1, tzinfo=timezone.utc))
    monkeypatch.setattr(e, "SALES_BACKFILL_MONTHS", 40)
    fake.sales = [sale(1, "2025-03-04"), sale(2, "2026-12-09")]
    r = await e.sync_tenant(T)
    assert r["sales"]["ok"] and r["sales"]["accepted"] == 2 and r["sales"]["backfill"] == "done"
    st = await e.state(T)
    assert st["sales_last_sync"] == "2026-12-10 10:00:00" and not st.get("sales_backfill_next")
    # διόρθωση + ακύρωση έρχονται με timestamp → αντικατάσταση, όχι δεύτερη πώληση
    fake.sales = [sale(2, "2026-12-09", total_value=21.0, _changed="2026-12-11",
                       lines=[{"mtrl": 1, "code1": "5200000000001", "qty": 3, "price": 7.0, "line_value": 21.0}]),
                  sale(1, "2025-03-04", cancelled=True, _changed="2026-12-11")]
    r = await e.sync_tenant(T)
    assert r["sales"]["updated"] == 2 and r["sales"]["accepted"] == 0
    assert await mem["pos_sales"].count_documents({"tenant_id": T}) == 2
    s2 = await mem["pos_sales"].find_one({"tenant_id": T, "external_id": "softone:2"})
    assert s2["total_cents"] == 2100 and s2["revision"] == 2 and s2["source"] == "softone"
    s1 = await mem["pos_sales"].find_one({"tenant_id": T, "external_id": "softone:1"})
    assert s1["cancelled"] is True


async def test_sales_backfill_resumes_where_it_stopped(erp, mem, monkeypatch):
    e, fake = erp
    from datetime import datetime, timezone
    monkeypatch.setattr(e, "_now", lambda: datetime(2026, 12, 10, 12, tzinfo=timezone.utc))
    _window(monkeypatch, datetime(2024, 1, 1, tzinfo=timezone.utc))
    fake.sales = [sale(1, "2024-01-15")]
    r = await e.sync_tenant(T)                       # 3 μήνες ανά κύκλο, από την αρχή του παραθύρου ΗΔΥΚΑ
    assert r["sales"]["backfill"] == "2024-04"
    assert (await e.state(T)).get("sales_last_sync") is None
    months = [b["from_date"] for f, b in fake.calls if f == "get_sales"]
    assert months == ["2024-01-01", "2024-02-01", "2024-03-01"]
    fake.calls.clear()
    await e.sync_tenant(T)
    assert [b["from_date"] for f, b in fake.calls if f == "get_sales"][0] == "2024-04-01"


async def test_sales_history_starts_at_the_hdika_window_and_skips_older(erp, mem, monkeypatch):
    """Ίδια περίοδος με τις συνταγές ΗΔΥΚΑ: η λήψη ξεκινά από την αρχή του παραθύρου του φαρμακείου
    και ό,τι παλαιότερο στείλει το ERP δεν αποθηκεύεται."""
    e, fake = erp
    from datetime import datetime, timezone
    monkeypatch.setattr(e, "_now", lambda: datetime(2026, 12, 10, 12, tzinfo=timezone.utc))
    _window(monkeypatch, datetime(2026, 11, 1, tzinfo=timezone.utc))
    fake.sales = [sale(1, "2026-10-31"), sale(2, "2026-11-02")]
    r = await e.sync_tenant(T)
    assert [b["from_date"] for f, b in fake.calls if f == "get_sales"][0] == "2026-11-01"
    assert r["sales"]["accepted"] == 1
    # παλιό παραστατικό που άλλαξε στο ERP → έρχεται με timestamp, αλλά είναι εκτός παραθύρου
    fake.sales = [sale(1, "2026-10-31", _changed="2026-12-11")]
    r = await e.sync_tenant(T)
    assert r["sales"]["out_of_window"] == 1 and r["sales"]["accepted"] == 0
    assert [d["external_id"] async for d in mem["pos_sales"].find({"tenant_id": T})] == ["softone:2"]


async def test_missing_get_sales_never_breaks_items_sync(erp, mem):
    e, fake = erp
    fake.sales = None                                # το ERP δεν έχει ακόμη τη get_sales
    r = await e.sync_tenant(T)
    assert r["ok"] and r["items"]["added"] == 3 and r["sales"]["ok"] is False


async def test_nightly_reconcile_marks_erp_deleted_sales(erp, mem, monkeypatch):
    e, fake = erp
    from datetime import datetime, timezone
    monkeypatch.setattr(e, "_now", lambda: datetime(2026, 12, 10, 12, tzinfo=timezone.utc))
    _window(monkeypatch, datetime(2024, 1, 1, tzinfo=timezone.utc))
    monkeypatch.setattr(e, "SALES_BACKFILL_MONTHS", 40)
    fake.sales = [sale(1, "2026-12-08"), sale(2, "2026-12-09")]
    await e.sync_tenant(T)
    fake.sales = [sale(2, "2026-12-09")]             # το 1 διαγράφηκε φυσικά στο ERP
    r = await e.sync_tenant(T, nightly=True)
    assert r["sales"]["removed"] == 1
    s1 = await mem["pos_sales"].find_one({"tenant_id": T, "external_id": "softone:1"})
    assert s1["cancelled"] is True and s1["deleted_in_erp"] is True


# ── μία πηγή αλήθειας (10/12/2026) ─────────────────────────────────────────────────────────────
async def test_full_sync_retires_items_not_in_erp_and_they_come_back_when_erp_has_them(erp, mem):
    e, fake = erp
    await mem["pharmacy_products"].insert_many([
        {"tenant_id": T, "barcode": "5299999999999", "name": "Μόνο Profarm", "source": "profarm", "active": True,
         "price_cents": 500, "image_id": "img1"},
        {"tenant_id": T, "barcode": "5299999999998", "name": "Ήδη ανενεργό", "active": False}])
    r = await e.sync_tenant(T)
    assert r["items"]["retired"] == 1
    p = await _prod(mem, "5299999999999")
    assert p["active"] is False and p["erp_retired"] is True and p["image_id"] == "img1"   # τίποτα δεν χάνεται
    assert "erp_retired" not in await _prod(mem, "5299999999998")                         # δεν ήταν δικό μας
    # χειροκίνητη επεξεργασία δεν το ξαναζωντανεύει
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    await PharmacyCatalogRepository(tenant_id=T).upsert({"barcode": "5299999999999", "name": "Χ", "active": True})
    assert (await _prod(mem, "5299999999999"))["active"] is False
    # μπήκε στο ERP με το ίδιο barcode → ξαναζωντανεύει, με το ERP ως πηγή
    fake.items.append(item(9, code1="5299999999999", barcodes=[], _changed="2026-12-11"))
    await e.sync_tenant(T)
    p = await _prod(mem, "5299999999999")
    assert p["active"] is True and p["erp_mtrl"] == 9 and "erp_retired" not in p and p["image_id"] == "img1"


async def test_unlink_and_items_off_bring_retired_items_back(erp, mem):
    e, fake = erp
    await mem["pharmacy_products"].insert_one({"tenant_id": T, "barcode": "5299999999999", "active": True})
    await e.sync_tenant(T)
    assert (await _prod(mem, "5299999999999"))["active"] is False
    await e.configure(T, company=1001, branch=1000, whouses=[1000], sync_items=False, sync_stock=False)
    p = await _prod(mem, "5299999999999")
    assert p["active"] is True and "erp_retired" not in p
    await e.configure(T, company=1001, branch=1000, whouses=[1000])
    await e.sync_tenant(T, full=True)
    assert (await _prod(mem, "5299999999999"))["active"] is False
    assert (await e.unlink(T))["restored"] == 1
    assert (await _prod(mem, "5299999999999"))["active"] is True


async def test_no_new_items_from_other_sources_when_erp_owns_the_catalog(erp, mem):
    e, fake = erp
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    from app.services.commercial_systems import owns_catalog
    assert await owns_catalog(T)
    repo = PharmacyCatalogRepository(tenant_id=T)
    r = await repo.upsert({"barcode": "5211111111111", "name": "Νέο χειροκίνητο", "source": "manual"})
    assert r == {"ok": False, "error": "erp_managed_catalog"}
    assert await _prod(mem, "5211111111111") is None
    assert (await repo.copy_from("OTHER"))["error"] == "erp_managed_catalog"
    assert (await repo.load_sample("OTHER"))["error"] == "erp_managed_catalog"
    # «είδη» κλειστό στη ρύθμιση → ο κατάλογος είναι ξανά του φαρμακοποιού
    await e.configure(T, company=1001, branch=1000, whouses=[1000], sync_items=False, sync_stock=False)
    assert not await owns_catalog(T)
    assert (await repo.upsert({"barcode": "5211111111111", "name": "Νέο", "source": "manual"}))["ok"]


async def test_hdika_rx_prices_never_override_the_erp_but_flag_the_difference(erp, mem):
    e, fake = erp
    from app.services.ingestion.hdika_catalog import apply_rx_prices
    await e.sync_tenant(T)
    await mem["pharmacy_products"].update_one({"tenant_id": T, "barcode": "5200000000001"},
                                              {"$set": {"type": "rx_medicine"}})
    await mem["pharmacy_products"].insert_one({"tenant_id": T, "barcode": "2800000000001", "type": "rx_medicine",
                                               "price_cents": 100, "active": True})
    await mem["medicine_catalog"].insert_many([
        {"barcode": "5200000000001", "retail_cents": 410, "wholesale_cents": 300},
        {"barcode": "2800000000001", "retail_cents": 120, "wholesale_cents": 90}])
    await apply_rx_prices(mem)
    erp_item = await _prod(mem, "5200000000001")
    assert erp_item["price_cents"] == 350 and erp_item["wholesale_cents"] == 210      # ό,τι λέει το ERP
    assert erp_item["hdika_price_cents"] == 410                                        # μόνο ένδειξη
    assert (await _prod(mem, "2800000000001"))["price_cents"] == 120                   # όχι-ERP: ως πριν
    # το ERP διόρθωσε την τιμή → η ένδειξη φεύγει
    await mem["pharmacy_products"].update_one({"tenant_id": T, "barcode": "5200000000001"},
                                              {"$set": {"price_cents": 410}})
    await apply_rx_prices(mem)
    assert (await _prod(mem, "5200000000001"))["hdika_price_cents"] is None


# ── πλήρης λήψη που δεν χωρά σε έναν κύκλο (10/12/2026: 44.807 είδη, ~55′, όριο 25′) ────────────
async def test_full_items_and_stock_resume_from_the_same_page_across_cycles(erp, mem, monkeypatch):
    e, fake = erp
    from datetime import timedelta
    fake.items = [item(i) for i in range(1, 6)]                     # 5 είδη, PAGE=2 → σελίδες 0, 2, 4
    past = e._now() - timedelta(seconds=1)                          # ο χρόνος «τελείωσε» μετά από 1 σελίδα
    r = await e.sync_tenant(T, deadline=past)
    assert r["ok"] and r["paused"] == "items" and r["stocks"] is None
    st = await e.state(T)
    assert st["items_full_progress"]["offset"] == 2 and not st.get("items_last_sync")
    fake.calls.clear()
    r = await e.sync_tenant(T, deadline=past)                       # συνεχίζει — ΔΕΝ ξαναρχίζει από 0
    assert [b["offset"] for f, b in fake.calls if f == "get_items"] == [2]
    fake.calls.clear()
    r = await e.sync_tenant(T, deadline=past)
    assert [b["offset"] for f, b in fake.calls if f == "get_items"] == [4]
    st = await e.state(T)
    assert st["items_last_sync"] == "2026-12-10 10:00:00" and not st.get("items_full_progress")
    assert await mem["pharmacy_products"].count_documents({"tenant_id": T, "erp_mtrl": {"$exists": True}}) == 5
    assert r["paused"] == "stocks"                                  # το απόθεμα ξεκίνησε, 1 σελίδα
    assert (await e.state(T))["stocks_full_progress"]["1000"]["offset"] == 2
    fake.calls.clear()
    r = await e.sync_tenant(T)                                      # χρόνος αρκετός → ολοκληρώνεται
    assert [b["offset"] for f, b in fake.calls if f == "get_stocks"] == [2, 4]
    st = await e.state(T)
    assert st["stocks_last_syncs"] == {"1000": "2026-12-10 10:00:00"} and st["stocks_full_at"]
    assert not st.get("stocks_full_progress") and "paused" not in r
    assert (await _prod(mem, "5200000000005"))["stock_qty"] == 8


async def test_resumed_full_pass_deactivates_only_items_missing_from_the_whole_pass(erp, mem):
    e, fake = erp
    from datetime import timedelta
    fake.items = [item(i) for i in range(1, 6)]
    await e.sync_tenant(T)
    fake.items = [item(i) for i in range(1, 5)]                     # το 5 έφυγε από το ERP
    past = e._now() - timedelta(seconds=1)
    await e.sync_tenant(T, full=True, deadline=past)                # σελίδα 0 (είδη 1, 2)
    assert (await _prod(mem, "5200000000003"))["active"] is True    # καμία απενεργοποίηση στη μέση
    await e.sync_tenant(T)                                          # σελίδα 2 → τέλος
    assert (await _prod(mem, "5200000000005"))["active"] is False
    assert all([(await _prod(mem, f"52000000000{i:02d}"))["active"] for i in range(1, 5)])


async def test_interrupted_run_is_recorded_never_silent(erp, mem, monkeypatch):
    e, fake = erp

    class SoftTimeLimitExceeded(Exception):
        pass

    async def boom(*a, **k):
        raise SoftTimeLimitExceeded()
    monkeypatch.setattr(e, "sync_items", boom)
    with pytest.raises(SoftTimeLimitExceeded):
        await e.sync_tenant(T)
    st = await e.state(T)
    assert st["last_result"] == {"ok": False, "error": "timeout", "detail": "SoftTimeLimitExceeded"}
    assert st["running_since"] is None


async def test_longest_waiting_pharmacy_goes_first(erp, mem):
    e, fake = erp
    from datetime import datetime, timezone
    await mem["tenants"].insert_one({"_id": "T-OTHER", "softone_erp": {
        "enabled": True, "connection_id": "x", "company": 1, "last_run_at": datetime(2026, 1, 1, tzinfo=timezone.utc)}})
    await e._set_state(T, {"last_run_at": datetime(2026, 12, 10, tzinfo=timezone.utc)})
    assert await e.due_tenants() == ["T-OTHER", T]
