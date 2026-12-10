"""Κουτιά Αποθήκης «Λήγοντα» / «Χαμηλό απόθεμα» (10/12/2026).

Πριν: είδος ΧΩΡΙΣ πεδίο λήξης μετρούσε «λήγον» (στο aggregation το απόν πεδίο ταξινομείται κάτω
από κάθε ημερομηνία) και είδος ΧΩΡΙΣ σημείο αναπαραγγελίας με απόθεμα 0 μετρούσε «χαμηλό»
→ 58.347 «λήγοντα» / 55.217 «χαμηλά» σε φαρμακείο χωρίς καμία λήξη και κανένα όριο.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import app.core.db as core_db
from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
from mongomock_motor import AsyncMongoMockClient

T = "ph-kpi"


def _d(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).date().isoformat()


async def _repo(monkeypatch):
    db = AsyncMongoMockClient(tz_aware=True)["wh_kpi"]
    monkeypatch.setattr(core_db.db_resolver, "resolve", lambda **k: db)
    await db["pharmacy_products"].insert_many([
        {"tenant_id": T, "name": "χωρίς λήξη, απόθεμα 0", "stock_qty": 0},          # τίποτα
        {"tenant_id": T, "name": "λήξη null", "stock_qty": 3, "expiry": None},       # τίποτα
        {"tenant_id": T, "name": "λήξη κενή", "stock_qty": 3, "expiry": ""},         # τίποτα
        {"tenant_id": T, "name": "λήγει σύντομα", "stock_qty": 2, "expiry": _d(30)},  # λήγον
        {"tenant_id": T, "name": "λήγει μακριά", "stock_qty": 2, "expiry": _d(400)},
        {"tenant_id": T, "name": "κάτω από όριο", "stock_qty": 1, "min_stock": 5},    # χαμηλό
        {"tenant_id": T, "name": "πάνω από όριο", "stock_qty": 9, "min_stock": 5},
        {"tenant_id": T, "name": "όριο 0", "stock_qty": 0, "min_stock": 0},           # τίποτα
    ])
    return PharmacyCatalogRepository(tenant_id=T)


async def test_kpis_count_only_real_expiry_and_real_reorder_point(monkeypatch):
    repo = await _repo(monkeypatch)
    s = await repo.warehouse_summary()
    assert s["skus"] == 8
    assert s["expiring"] == 1
    assert s["low"] == 1


async def test_list_filters_match_the_kpis(monkeypatch):
    repo = await _repo(monkeypatch)
    low = await repo.count(repo.warehouse_query(low_stock=True))
    exp = await repo.count(repo.warehouse_query(expiring=True))
    assert (low, exp) == (1, 1)
