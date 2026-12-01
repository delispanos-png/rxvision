"""ΚΑΝΟΝΑΣ (01/12/2026): ό,τι αγόρασε ο πελάτης φαίνεται ΣΩΣΤΑ στο τιμολόγιο. Πραγματική περίπτωση:
Growth 59 € + Connect 30 € + Σύμβουλος 25 € = 114 € καθαρά → έβγαινε ΜΙΑ γραμμή «Συνδρομή Growth 114 €»."""

from __future__ import annotations

import app.services.invoice_service as inv
from mongomock_motor import AsyncMongoMockClient

MM = {"pkg:pro:monthly": "9605", "addon:connect:monthly": "9701", "addon:daily_coach": "9702",
      "seats": "9800"}


async def _db(monkeypatch, *, addons=("connect", "daily_coach"), seats=3, mm=MM):
    db = AsyncMongoMockClient()["inv_items"]
    monkeypatch.setattr(inv, "shared_db", lambda: db)
    import app.services.billing_service as bs
    monkeypatch.setattr(bs, "shared_db", lambda: db)

    async def cfg():
        return {"series": "7002", "mtrl_map": mm}
    monkeypatch.setattr(inv.softone_service, "platform_config", cfg)
    await db["tenants"].insert_one({"_id": "t", "name": "Φαρμακείο",
                                    "billing_profile": {"afm": "123456789", "email": "a@b.gr"}})
    await db["packages"].insert_one({"_id": "pro", "name": "RxVision Growth", "price_monthly": 5900,
                                     "included_users": 3, "extra_user_price": 300, "modules": []})
    await db["addons"].insert_many([{"_id": "connect", "name": "RxVision Connect", "price_monthly": 3000},
                                    {"_id": "daily_coach", "name": "Ο Σύμβουλός σου", "price_monthly": 2500}])
    await db["subscriptions"].insert_one({"tenant_id": "t", "plan": "pro", "billing_cycle": "monthly",
                                          "price_per_pharmacy": 5900, "addons": list(addons), "seats": seats})
    return db


async def test_signup_invoice_shows_package_and_each_addon(monkeypatch):
    await _db(monkeypatch)
    d = await inv.create_for_payment(tenant_id="t", kind="subscription", gross_cents=14136,
                                     description="Συνδρομή RxVision «RxVision Growth» (μηνιαία) — πρώτη περίοδος",
                                     payment={"transaction_id": "tx1"})
    got = [(ln["description"], ln["net"], ln["mtrl"]) for ln in d["lines"]]
    assert got == [("Συνδρομή RxVision «RxVision Growth» (μηνιαία)", 5900, "9605"),
                   ("Πρόσθετο RxVision «RxVision Connect» (μηνιαία)", 3000, "9701"),
                   ("Πρόσθετο RxVision «Ο Σύμβουλός σου» (μηνιαία)", 2500, "9702")]   # παλιό κλειδί χωρίς κύκλο
    assert d["subtotal_net"] == 11400 and not d.get("discount")
    assert d["net_amount"] == 11400 and d["total"] == 14136                 # ίδιο με τη χρέωση


async def test_payload_sends_every_line(monkeypatch):
    await _db(monkeypatch)
    d = await inv.create_for_payment(tenant_id="t", kind="renewal", gross_cents=14136,
                                     payment={"transaction_id": "tx2"})
    p = inv._build_payload(d)
    assert [ln["net"] for ln in p["lines"]] == [59.0, 30.0, 25.0]
    assert [ln["mtrl"] for ln in p["lines"]] == ["9605", "9701", "9702"]


async def test_extra_users_get_their_own_line(monkeypatch):
    await _db(monkeypatch, addons=(), seats=5)
    gross = round((5900 + 2 * 300) * 1.24)
    d = await inv.create_for_payment(tenant_id="t", kind="renewal", gross_cents=gross,
                                     payment={"transaction_id": "tx3"})
    seats = d["lines"][1]
    assert seats["item_key"] == "seats" and seats["qty"] == 2 and seats["net"] == 600 and seats["unit_net"] == 300


async def test_charged_less_becomes_discount(monkeypatch):
    await _db(monkeypatch)
    gross = round(10000 * 1.24)                       # π.χ. προσφορά/χορηγός: πλήρωσε 100 € αντί 114 €
    d = await inv.create_for_payment(tenant_id="t", kind="subscription", gross_cents=gross,
                                     payment={"transaction_id": "tx4"})
    assert d["subtotal_net"] == 11400 and d["discount"]["amount"] == 1400 and d["net_amount"] == 10000


async def test_charged_more_than_lines_keeps_single_line(monkeypatch):
    await _db(monkeypatch)
    d = await inv.create_for_payment(tenant_id="t", kind="subscription", gross_cents=round(20000 * 1.24),
                                     payment={"transaction_id": "tx5"})
    assert not d.get("lines")                         # ποτέ γραμμές που δεν αθροίζουν στη χρέωση


async def test_missing_addon_item_waits(monkeypatch):
    db = await _db(monkeypatch, mm={"pkg:pro:monthly": "9605"})
    d = await inv.create_for_payment(tenant_id="t", kind="subscription", gross_cents=14136,
                                     payment={"transaction_id": "tx6"})
    assert d["lines"][1]["mtrl"] is None
    assert await inv._issue_one(db, d) is False
    row = await db["invoices"].find_one({"_id": d["_id"]})
    assert "addon:connect:monthly" in row["last_error"] and row["status"] == "pending"


async def test_reitemize_unissued_single_line(monkeypatch):
    db = await _db(monkeypatch)
    await db["invoices"].insert_one({"_id": "i1", "tenant_id": "t", "kind": "subscription", "total": 14136,
                                     "vat_rate": 24.0, "status": "failed", "mtrl": "9605"})
    r = await inv.reitemize(db, "i1")
    assert r["ok"] and [x[1] for x in r["lines"]] == [5900, 3000, 2500]
    await db["invoices"].insert_one({"_id": "i2", "tenant_id": "t", "kind": "subscription", "total": 14136,
                                     "status": "issued", "softone_findoc": 5})
    assert (await inv.reitemize(db, "i2"))["reason"] == "already_issued"
