"""Loyalty v3 Φάση 2 — πλήρης ροή πάνω σε mongomock: πώληση → απονομή → ledger → υπόλοιπο, ιδεμποτεντικότητα,
απομόνωση φαρμακείων, γεγονότα μέλους, προσομοιωτής, διακόπτης λειτουργίας."""

from __future__ import annotations

from datetime import datetime, timezone

import app.repositories.base as base
import app.services.loyalty_program as lp
from app.repositories.loyalty import LoyaltyRepository
from app.repositories.loyalty_offers import LoyaltyEventsRepository, LoyaltyOffersRepository, OfferError, clean_offer
from mongomock_motor import AsyncMongoMockClient

NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)


async def _db(monkeypatch):
    db = AsyncMongoMockClient()["loy"]
    monkeypatch.setattr(base.db_resolver, "resolve", lambda **kw: db)
    return db


async def _setup(db, tenant="A", *, mode="executions_and_sales", rx=False):
    await db["loyalty_config"].insert_one({"tenant_id": tenant, "enabled": True, "source_mode": mode,
                                           "rx_earning_enabled": rx, "cents_per_point": 5})
    await db["loyalty_members"].insert_one({"tenant_id": tenant, "patient_ref": "P1", "enrolled_at": NOW})
    await db["pharmacy_products"].insert_many([
        {"tenant_id": tenant, "barcode": "111", "category": "Πρόσωπο", "brand": "Vichy"},
        {"tenant_id": tenant, "barcode": "222", "category": "Συμπληρώματα", "brand": "Solgar"}])
    repo = LoyaltyOffersRepository(tenant_id=tenant)
    return await repo.create({"type": "products_discount", "name": "4% καλλυντικά", "status": "active",
                              "award": {"type": "percentage", "value": 4, "applied_on": "targeted"},
                              "conditions": {"product_rules": [{"field": "category", "values": ["Πρόσωπο"]}]},
                              "redemption": {"expiry_months": 12}}, by="u1")


SALE = {"external_id": "R-1", "sold_at": NOW, "lines": [
    {"barcode": "111", "quantity": 2, "unit_price_cents": 1000, "kind": "para", "line_total_cents": 2000},
    {"barcode": "222", "quantity": 1, "unit_price_cents": 800, "kind": "otc", "line_total_cents": 800},
    {"barcode": "280", "quantity": 1, "unit_price_cents": 300, "kind": "rx", "line_total_cents": 300}]}


async def test_sale_awards_once_and_counts_in_balance(monkeypatch):
    db = await _db(monkeypatch)
    o = await _setup(db)
    r = await lp.process_sale("A", SALE, "P1", dedup_key="pos:earn:R-1")
    assert r["credited"] and r["cents"] == 80                          # 4% × 2000 (μόνο «Πρόσωπο»)
    again = await lp.process_sale("A", SALE, "P1", dedup_key="pos:earn:R-1")
    assert again["reason"] == "already_processed"
    led = [x async for x in db["loyalty_ledger"].find({"kind": "award"})]
    assert len(led) == 1 and led[0]["offer_id"] == str(o["_id"]) and led[0]["expires_at"] is not None
    ev = await LoyaltyEventsRepository(tenant_id="A").by_ref("sale:pos:earn:R-1")
    rx_line = [ln for ln in ev["lines"] if ln["kind"] == "rx"][0]
    assert rx_line["barcode"] is None and rx_line["category"] is None   # κανένα στοιχείο φαρμάκου
    sums = await LoyaltyRepository(tenant_id="A")._ledger_sums()
    assert sums["P1"]["adjust_cents"] == 80                            # μετράει στο υπόλοιπο


async def test_executions_only_mode_and_other_tenant_untouched(monkeypatch):
    db = await _db(monkeypatch)
    await _setup(db, "A", mode="executions")
    await _setup(db, "B")
    r = await lp.process_sale("A", SALE, "P1", dedup_key="pos:earn:R-1")
    assert r["credited"] is False                                     # παλιό «% ταμείου» κλειστό εξ ορισμού
    assert await db["loyalty_events"].count_documents({}) == 0
    rb = await lp.process_sale("B", SALE, "P1", dedup_key="pos:earn:R-1")
    assert rb["cents"] == 80
    assert await LoyaltyEventsRepository(tenant_id="A").by_ref("sale:pos:earn:R-1") is None   # απομόνωση


async def test_rx_only_with_pharmacist_choice(monkeypatch):
    db = await _db(monkeypatch)
    await _setup(db, rx=True)
    await LoyaltyOffersRepository(tenant_id="A").create(
        {"type": "monetary_discount", "name": "1% και στα φάρμακα", "status": "active",
         "award": {"type": "percentage", "value": 10}, "conditions": {"include_rx": True}}, by="u1")
    sim = await lp.simulate("A", SALE["lines"], patient_ref="P1")
    whole = [a for a in sim["awards"] if a["name"] == "1% και στα φάρμακα"][0]
    assert whole["cents"] == 310                                       # 10% × (2000+800+300)


async def test_member_events_and_simulator_reasons(monkeypatch):
    db = await _db(monkeypatch)
    await _setup(db)
    await LoyaltyOffersRepository(tenant_id="A").create(
        {"type": "sign_up", "name": "Καλωσόρισμα", "status": "active", "award": {"type": "amount", "value": 500}}, by="u")
    assert (await lp.process_member_event("A", "P2", "sign_up"))["cents"] == 500
    assert (await lp.process_member_event("A", "P2", "sign_up"))["cents"] == 0     # μία φορά
    sim = await lp.simulate("A", [{"barcode": "222", "quantity": 1, "unit_price_cents": 500, "kind": "otc"}])
    assert sim["total_cents"] == 0 and sim["skipped"][0]["reason_el"] == "κανένα προϊόν δεν ταιριάζει"
    assert await db["loyalty_ledger"].count_documents({"kind": "award"}) == 1      # ο προσομοιωτής δεν γράφει


def test_clean_offer_validation():
    for bad, code in (({"type": "x", "name": "a"}, "invalid_type"),
                      ({"type": "monetary_discount", "name": ""}, "name_required"),
                      ({"type": "monetary_discount", "name": "a", "award": {"type": "percentage", "value": 150}},
                       "percentage_range"),
                      ({"type": "products_discount", "name": "a", "award": {"type": "amount", "value": 100}},
                       "products_discount_needs_rules")):
        try:
            clean_offer(bad)
            raise AssertionError(code)
        except OfferError as e:
            assert str(e) == code
    ok = clean_offer({"type": "monetary_discount", "name": "a", "valid_from": "01/12/2026",
                      "award": {"type": "amount", "value": 100}})
    assert ok["valid_from"].day == 1 and ok["redemption"]["instant"] is False


async def test_events_list_names_and_greek_reasons_tenant_scoped(monkeypatch):
    db = await _db(monkeypatch)
    await _setup(db, "A")
    await _setup(db, "B")
    from bson import ObjectId
    pid = ObjectId()
    await db["patients_anonymized"].insert_many([{"_id": pid, "tenant_id": "A", "full_name": "ΔΟΚΙΜΗ ΠΕΛΑΤΗΣ"}])
    await db["loyalty_members"].insert_one({"tenant_id": "A", "patient_ref": str(pid), "enrolled_at": NOW})
    sale = {**SALE, "lines": [{"barcode": "222", "quantity": 1, "unit_price_cents": 500, "kind": "otc"}]}
    await lp.process_sale("A", sale, str(pid), dedup_key="pos:earn:R-9")
    rows = await LoyaltyEventsRepository(tenant_id="A").list_events()
    assert rows[0]["patient_name"] == "ΔΟΚΙΜΗ ΠΕΛΑΤΗΣ"
    assert rows[0]["skipped"][0]["reason_el"] == "κανένα προϊόν δεν ταιριάζει"
    assert await LoyaltyEventsRepository(tenant_id="B").list_events() == []        # απομόνωση
