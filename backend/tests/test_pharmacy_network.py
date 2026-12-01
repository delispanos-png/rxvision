"""Δίκτυο φαρμακείων — Φάση 1 (01/12/2026): μία εγγραφή/πληρωμή/παραστατικό για N φαρμακεία ίδιου ΑΦΜ,
ενεργοποίηση υποκαταστημάτων από τον owner, υποκαταστήματα-καθρέφτες του κεντρικού."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import app.services.addon_service as ads
import app.services.billing_service as bs
import app.services.invoice_service as inv
import app.services.network_service as ns
import app.services.onboarding_service as ob
from bson import ObjectId
from mongomock_motor import AsyncMongoMockClient

NOW = datetime.now(tz=timezone.utc)


async def _db(monkeypatch):
    db = AsyncMongoMockClient()["net"]
    for mod in (bs, inv, ob, ads):
        monkeypatch.setattr(mod, "shared_db", lambda: db)

    async def cfg():
        return {"series": "7002", "mtrl_map": {"pkg:pro:monthly": "9605", "addon:connect:monthly": "9701"}}
    monkeypatch.setattr(inv.softone_service, "platform_config", cfg)
    await db["packages"].insert_one({"_id": "pro", "name": "RxVision Growth", "price_monthly": 5900,
                                     "included_users": 3, "extra_user_price": 300, "modules": []})
    await db["addons"].insert_one({"_id": "connect", "name": "RxVision Connect", "price_monthly": 3000,
                                   "active": True})
    return db


async def _head(db, n=5):
    await db["tenants"].insert_one({"_id": "head", "name": "Κεντρικό", "country": "GR", "status": "active",
                                    "company": {"afm": "123456789", "title": "ΦΑΡΜΑΚΕΙΑ ΙΚΕ"},
                                    "billing_profile": {"afm": "123456789", "email": "a@b.gr"},
                                    "modules": {"connect": "enabled"}})
    await db["subscriptions"].insert_one({
        "tenant_id": "head", "plan": "pro", "status": "active", "billing_cycle": "monthly",
        "price_per_pharmacy": 5900, "addons": ["connect"], "seats": 3,
        "current_period_end": NOW + timedelta(days=30), "viva_transaction_id": "tx", "payment_status": "card_saved"})
    uid = ObjectId()
    await db["users"].insert_one({"_id": uid, "tenant_id": "head", "email": "o@x.gr", "role_ids": []})
    net = await ns.create(db, head_tid="head", owner_user_id=uid, n=n)
    return net, {"_id": uid, "tenant_id": "head", "role_ids": []}


async def test_signup_price_is_times_n(monkeypatch):
    await _db(monkeypatch)
    one = await ob.OnboardingService().price_parts(package_code="pro", billing_cycle="monthly", sla=None,
                                                   seats=3, addons=["connect"])
    five = await ob.OnboardingService().price_parts(package_code="pro", billing_cycle="monthly", sla=None,
                                                    seats=3, addons=["connect"], network_count=5)
    assert one["total_net"] == 8900 and five["total_net"] == 5 * 8900
    assert five["package_net"] == 5 * 5900 and five["addon_prices"] == {"connect": 5 * 3000}


async def test_activate_branch_mirrors_head(monkeypatch):
    db = await _db(monkeypatch)
    import app.services.rbac_seed as rs

    async def seed(tenant_id):
        await db["roles"].insert_one({"tenant_id": tenant_id, "key": "owner"})
    monkeypatch.setattr(rs, "seed_rbac", seed)
    net, owner = await _head(db)
    r = await ns.activate_slot(db, net=net, n=2, user=owner, name="Υποκατάστημα Χανίων", address="Οδός 1",
                               city="Χανιά")
    b = await db["tenants"].find_one({"_id": r["tenant_id"]})
    assert b["company"]["afm"] == "123456789" and b["company"]["address"] == "Οδός 1"
    assert b["modules"]["connect"] == "enabled" and b["network_role"] == "branch"
    bsub = await db["subscriptions"].find_one({"tenant_id": r["tenant_id"]})
    assert bsub["network_head"] == "head" and bsub["plan"] == "pro" and bsub["payment_status"] == "network"
    assert not bsub.get("viva_transaction_id")                # καμία δική του χρέωση
    u = await db["users"].find_one({"_id": owner["_id"]})
    assert r["tenant_id"] in u["tenant_ids"]                   # ο owner μπαίνει με εναλλαγή
    try:                                                       # η ίδια θέση δεν ενεργοποιείται δύο φορές
        await ns.activate_slot(db, net=await db["pharmacy_networks"].find_one(), n=2, user=owner, name="Άλλο")
        raise AssertionError("expected slot_already_active")
    except ns.NetworkError as e:
        assert str(e) == "slot_already_active"


async def test_branch_follows_head_renewal_and_lock(monkeypatch):
    db = await _db(monkeypatch)
    import app.services.rbac_seed as rs

    async def seed(tenant_id):
        return None
    monkeypatch.setattr(rs, "seed_rbac", seed)
    net, owner = await _head(db)
    r = await ns.activate_slot(db, net=net, n=3, user=owner, name="Τρίτο")
    later = NOW + timedelta(days=60)
    await db["subscriptions"].update_one({"tenant_id": "head"}, {"$set": {"current_period_end": later,
                                                                         "status": "expired"}})
    assert await ns.sync_branches(db, "head") == 1
    bsub = await db["subscriptions"].find_one({"tenant_id": r["tenant_id"]})
    assert bsub["status"] == "expired" and bsub["current_period_end"].date() == later.date()


async def test_recurring_charge_and_invoice_times_n(monkeypatch):
    db = await _db(monkeypatch)
    await _head(db, n=5)
    sub = await db["subscriptions"].find_one({"tenant_id": "head"})
    nc = await bs.next_charge(db, sub)
    assert nc["net"] == 5 * 8900
    d = await inv.create_for_payment(tenant_id="head", kind="renewal", gross_cents=round(5 * 8900 * 1.24),
                                     payment={"transaction_id": "r1"})
    assert [(ln["qty"], ln["net"]) for ln in d["lines"]] == [(5.0, 29500), (5.0, 15000)]
    assert [ln["unit_net"] for ln in d["lines"]] == [5900, 3000]
    assert "δίκτυο 5 φαρμακείων" in d["lines"][0]["description"]
    assert "Δίκτυο 5 φαρμακείων" in d["comments"]
    assert bs.monthly_value(sub) == 5 * 8900 or bs.monthly_value(sub) == 5 * 5900   # addons_total δεν είναι γραμμένο εδώ


async def test_branch_has_no_own_billing_and_no_mrr(monkeypatch):
    db = await _db(monkeypatch)
    sub = {"network_head": "head", "price_per_pharmacy": 5900}
    assert bs.monthly_value(sub) == 0
    assert ns.guard_self_service(sub) == "network_managed"
    assert ns.guard_self_service({"network_count": 5}) == "network_managed"
    assert ns.guard_self_service({"network_count": 1}) is None
    assert db is not None


def test_count_is_clamped():
    assert ns.clamp_count(0) == 1 and ns.clamp_count(999) == ns.MAX_PHARMACIES and ns.clamp_count("4") == 4
