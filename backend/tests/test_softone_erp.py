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

    def __init__(self, items, stocks=None):
        self.items = items
        self.stocks = stocks if stocks is not None else []
        self.logins = 0
        self.expire_next = False
        self.fail_on_offset = None
        self.calls: list[tuple[str, dict]] = []
        self.server_time = "2026-12-10 10:00:00"

    def handler(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        path = req.url.path
        if path.endswith("/s1services"):
            self.logins += 1
            return httpx.Response(200, json={"success": True, "clientID": f"cid-{self.logins}"})
        fn = path.rsplit("/", 1)[-1]
        self.calls.append((fn, body))
        if self.expire_next:
            self.expire_next = False
            return httpx.Response(200, json={"success": False, "error": "Invalid clientID / session expired"})
        if fn == "get_params":
            return httpx.Response(200, json={"success": True, "data": [
                {"company": 1001, "name": "Φαρμακείο", "branches": [{"branch": 1000, "name": "Κεντρικό"}],
                 "whouses": [{"whouse": 1000, "name": "Κύρια αποθήκη"}]}]})
        rows = self.items if fn == "get_items" else self.stocks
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
                                 "app_id": "1", "refid": "9", "setup_company": 1000, "setup_branch": 1000})
    await e.link(T, connection_id=c["id"], company=1001, branch=1000, whouse=1000)
    return e, fake


async def _prod(db, bc):
    return await db["pharmacy_products"].find_one({"tenant_id": T, "barcode": bc})


def test_mapping_cents_barcode_and_available_stock():
    from app.services.softone_erp import barcodes_of, to_fields
    it = item(7, code1="", barcodes=["111", "222"], retail_price="3,49",
               stock={"stock": 1, "reserved": 4, "available": -3})
    assert barcodes_of(it) == ("111", ["222"])
    assert barcodes_of({"id": 1, "code": "X9", "barcodes": []}) == ("X9", [])
    f = to_fields(it)
    assert f["price_cents"] == 349 and f["wholesale_cents"] == 210 and f["vat_rate"] == 24
    assert f["stock_qty"] == 0 and f["erp_stock"]["available"] == -3   # αρνητικό διαθέσιμο → 0
    assert f["erp_mtrl"] == 7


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
    assert st["stocks_last_sync"] == "2026-12-10 10:00:00" and st["stocks_full_at"]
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


async def test_link_rejects_unknown_whouse(erp):
    e, fake = erp
    st = await e.state(T)
    with pytest.raises(e.ErpError) as ex:
        await e.link(T, connection_id=st["connection_id"], company=1001, branch=1000, whouse=1005)
    assert ex.value.code == "setup_whouse"


async def test_password_never_returned(erp):
    e, fake = erp
    conns = await e.list_connections()
    assert conns and "password" not in conns[0] and conns[0]["has_password"] is True
    assert conns[0]["tenants"] == 1
