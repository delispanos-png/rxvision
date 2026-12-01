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
    assert ns.is_branch(sub) and not ns.is_branch({"network_count": 5})
    assert db is not None


def test_count_is_clamped():
    assert ns.clamp_count(0) == 1 and ns.clamp_count(999) == ns.MAX_PHARMACIES and ns.clamp_count("4") == 4


# ── Φάση 2: διαφορετικά ΑΦΜ ─────────────────────────────────────────────────────────────────────
def _afm(prefix: str) -> str:
    s = sum(int(prefix[i]) * (2 ** (8 - i)) for i in range(8))
    return prefix + str((s % 11) % 10)


A2, A3 = _afm("11111111"), _afm("22222222")


def test_per_pharmacy_needs_every_afm():
    try:
        ns.clean_members(3, "different", "per_pharmacy", [{"afm": A2}])
        raise AssertionError("expected network_afms_required")
    except ns.NetworkError as e:
        assert str(e) == "network_afms_required"
    try:
        ns.clean_members(2, "different", "single", [{"afm": "123456780"}])
        raise AssertionError("expected network_afm_invalid")
    except ns.NetworkError as e:
        assert str(e) == "network_afm_invalid"
    assert ns.clean_members(3, "different", "single", []) == [
        {k: "" for k in ns._MEMBER_KEYS}, {k: "" for k in ns._MEMBER_KEYS}]       # ένα παραστατικό: προαιρετικά


async def test_separate_invoice_per_pharmacy(monkeypatch):
    db = await _db(monkeypatch)
    await db["tenants"].insert_one({"_id": "head", "name": "Κεντρικό", "country": "GR", "status": "active",
                                    "company": {"afm": "123456789"}, "billing_profile": {"afm": "123456789",
                                                                                        "email": "a@b.gr"}})
    await db["subscriptions"].insert_one({"tenant_id": "head", "plan": "pro", "status": "active",
                                          "billing_cycle": "monthly", "price_per_pharmacy": 5900,
                                          "addons": [], "seats": 3,
                                          "current_period_end": NOW + timedelta(days=30)})
    await ns.create(db, head_tid="head", owner_user_id=ObjectId(), n=3, same_afm=False,
                    billing_mode="per_pharmacy",
                    members=[{"afm": A2, "title": "ΦΑΡΜΑΚΕΙΟ Β"}, {"afm": A3, "title": "ΦΑΡΜΑΚΕΙΟ Γ"}])
    gross = round(3 * 5900 * 1.24) + 1                     # 1 λεπτό υπόλοιπο → στο κεντρικό
    docs = await inv.create_subscription_invoices(tenant_id="head", kind="subscription", gross_cents=gross,
                                                  payment={"transaction_id": "t1"})
    assert [d["customer"]["afm"] for d in docs] == ["123456789", A2, A3]
    assert sum(d["total"] for d in docs) == gross               # άθροισμα = ΑΚΡΙΒΩΣ η χρέωση
    assert all(d["lines"][0]["qty"] == 1.0 and d["lines"][0]["net"] == 5900 for d in docs[1:])
    assert "ΦΑΡΜΑΚΕΙΟ Β" in docs[1]["description"]
    assert len({d["source_ref"] for d in docs}) == 3             # ένα ανά φαρμακείο, idempotent ανά θέση
    again = await inv.create_subscription_invoices(tenant_id="head", kind="subscription", gross_cents=gross,
                                                   payment={"transaction_id": "t1"})
    assert [d["_id"] for d in again] == [d["_id"] for d in docs]


async def test_branch_gets_its_own_afm(monkeypatch):
    db = await _db(monkeypatch)
    import app.services.rbac_seed as rs

    async def seed(tenant_id):
        return None
    monkeypatch.setattr(rs, "seed_rbac", seed)
    await db["tenants"].insert_one({"_id": "head", "name": "Κεντρικό", "country": "GR", "company": {"afm": "123456789"}})
    await db["subscriptions"].insert_one({"tenant_id": "head", "plan": "pro", "status": "active"})
    uid = ObjectId()
    await db["users"].insert_one({"_id": uid, "tenant_id": "head"})
    net = await ns.create(db, head_tid="head", owner_user_id=uid, n=2, same_afm=False, billing_mode="single",
                          members=[{"afm": A2, "title": "ΦΑΡΜΑΚΕΙΟ Β"}])
    r = await ns.activate_slot(db, net=net, n=2, user={"_id": uid, "tenant_id": "head"}, name="Φαρμακείο Β")
    b = await db["tenants"].find_one({"_id": r["tenant_id"]})
    assert b["company"]["afm"] == A2 and b["billing_profile"]["afm"] == A2   # ΟΧΙ το ΑΦΜ του κεντρικού
    assert await ns.invoice_parties(db, "head") is None                       # «ένα παραστατικό»


# ── Φάση 3: προσθήκη φαρμακείων / μετατροπή / μείωση ───────────────────────────────────────────────
async def _single(db, monkeypatch, days_left=15):
    await db["tenants"].insert_one({"_id": "solo", "name": "Μεμονωμένο", "country": "GR",
                                    "company": {"afm": "123456789"},
                                    "billing_profile": {"afm": "123456789", "email": "a@b.gr"}})
    await db["subscriptions"].insert_one({
        "tenant_id": "solo", "plan": "pro", "status": "active", "billing_cycle": "monthly",
        "price_per_pharmacy": 5900, "addons": ["connect"], "seats": 3, "payment_status": "card_saved",
        "viva_transaction_id": "tx", "payment_provider": "viva",
        "current_period_end": NOW + timedelta(days=days_left, hours=1)})
    role = ObjectId()
    await db["roles"].insert_one({"_id": role, "tenant_id": "solo", "key": "owner"})
    uid = ObjectId()
    await db["users"].insert_one({"_id": uid, "tenant_id": "solo", "role_ids": [role]})
    charged = []

    async def charge(sub, amount, tid):
        charged.append(amount)
        return {"ok": True, "order_id": f"o{len(charged)}", "provider": "viva"}
    monkeypatch.setattr(bs, "_charge_recurring", charge)

    async def proof(provider, txn, gross):          # επαλήθευση πληρωμής στον πάροχο: εκτός τεστ
        return {"verified": True}
    monkeypatch.setattr(inv, "payment_proof", proof)
    return {"_id": uid, "tenant_id": "solo", "role_ids": [role]}, charged


async def test_convert_single_to_network_prorated(monkeypatch):
    db = await _db(monkeypatch)
    user, charged = await _single(db, monkeypatch, days_left=15)
    q = await ns.expansion_quote(db, "solo", 2)
    assert q["per_pharmacy_net"] == 8900 and q["remaining_days"] == 15
    assert q["net_now"] == 2 * (round(5900 * 0.5) + round(3000 * 0.5))       # μισή περίοδος × 2 φαρμακεία
    r = await ns.expand(db, tenant_id="solo", user=user, add=2)
    assert r["count"] == 3 and charged == [q["gross_now"]]
    sub = await db["subscriptions"].find_one({"tenant_id": "solo"})
    assert sub["network_count"] == 3
    net = await db["pharmacy_networks"].find_one({"head_tenant_id": "solo"})
    assert [s["n"] for s in net["slots"]] == [1, 2, 3] and net["converted_from_single"]
    inv_doc = await db["invoices"].find_one({"tenant_id": "solo", "kind": "extra"})
    assert [(ln["item_key"], ln["qty"]) for ln in inv_doc["lines"]] == [("pkg:pro:monthly", 2.0),
                                                                        ("addon:connect:monthly", 2.0)]
    assert sum(ln["net"] for ln in inv_doc["lines"]) == inv_doc["net_amount"]
    assert (await bs.next_charge(db, sub))["net"] == 3 * 8900                 # ανανέωση: όλο το δίκτυο


async def test_expand_needs_owner_and_card(monkeypatch):
    db = await _db(monkeypatch)
    user, _ = await _single(db, monkeypatch)
    for u, code in (({**user, "role_ids": []}, "network_owner_only"),):
        try:
            await ns.expand(db, tenant_id="solo", user=u, add=1)
            raise AssertionError("expected " + code)
        except ns.NetworkError as e:
            assert str(e) == code
    await db["subscriptions"].update_one({"tenant_id": "solo"}, {"$set": {"viva_transaction_id": None}})
    try:
        await ns.expand(db, tenant_id="solo", user=user, add=1)
        raise AssertionError("expected card_required")
    except ns.NetworkError as e:
        assert str(e) == "card_required"


async def test_reduce_only_empty_slots_at_renewal(monkeypatch):
    db = await _db(monkeypatch)
    user, _ = await _single(db, monkeypatch)
    await ns.expand(db, tenant_id="solo", user=user, add=3)                    # 4 φαρμακεία, ενεργό μόνο το 1
    for bad in (0, 4, 5):                                                   # <1 ενεργό, ίδιο, περισσότερα
        try:
            await ns.schedule_reduce(db, tenant_id="solo", user=user, new_count=bad)
            raise AssertionError(f"expected invalid_count for {bad}")
        except ns.NetworkError as e:
            assert str(e) == "invalid_count"
    await ns.schedule_reduce(db, tenant_id="solo", user=user, new_count=2)
    assert (await db["subscriptions"].find_one({"tenant_id": "solo"}))["network_count"] == 4   # όχι ακόμη
    assert await ns.apply_due_reduction(db, "solo")
    assert (await db["subscriptions"].find_one({"tenant_id": "solo"}))["network_count"] == 2
    net = await db["pharmacy_networks"].find_one({"head_tenant_id": "solo"})
    assert [s["n"] for s in net["slots"]] == [1, 2] and "pending_count" not in net


async def test_expand_per_pharmacy_invoices(monkeypatch):
    db = await _db(monkeypatch)
    user, charged = await _single(db, monkeypatch)
    await ns.expand(db, tenant_id="solo", user=user, add=2, afm_mode="different", billing_mode="per_pharmacy",
                    members=[{"afm": A2, "title": "Β"}, {"afm": A3, "title": "Γ"}])
    docs = [d async for d in db["invoices"].find({"tenant_id": "solo", "kind": "extra"})]
    assert sorted(d["customer"]["afm"] for d in docs) == sorted([A2, A3])
    assert sum(d["total"] for d in docs) == charged[0]


async def test_network_addon_from_head_times_n_and_mirrored(monkeypatch):
    db = await _db(monkeypatch)
    user, charged = await _single(db, monkeypatch, days_left=15)
    import app.services.rbac_seed as rs

    async def seed(tenant_id):
        return None
    monkeypatch.setattr(rs, "seed_rbac", seed)
    await ns.expand(db, tenant_id="solo", user=user, add=2)
    net = await db["pharmacy_networks"].find_one({"head_tenant_id": "solo"})
    b = await ns.activate_slot(db, net=net, n=2, user=user, name="Υποκατάστημα")
    await db["addons"].insert_one({"_id": "coach", "name": "Σύμβουλος", "price_monthly": 2500, "active": True})
    import app.services.billable_gate as bg

    async def ok_gate(tid, what):
        return None
    monkeypatch.setattr(bg, "blocked_reason", ok_gate)

    async def quiet(*a, **k):
        return None
    monkeypatch.setattr(ads, "_on_addon_change", quiet)
    import app.services.receipts as rc
    monkeypatch.setattr(rc, "record", quiet)
    # από υποκατάστημα: όχι
    assert (await ads.activate(b["tenant_id"], "coach"))["error"] == "network_managed"
    r = await ads.activate("solo", "coach")
    one = round(2500 * 15 / 30)
    assert r["ok"] and charged[-1] == round(one * 3 * 1.24)                   # × 3 φαρμακεία
    d = await db["invoices"].find_one({"tenant_id": "solo", "kind": "extra", "lines.item_key": "addon:coach:monthly"})
    assert d["lines"][0]["qty"] == 3.0
    bt = await db["tenants"].find_one({"_id": b["tenant_id"]})
    assert bt["modules"].get("coach") == "enabled"                            # ανοίγει αμέσως και εδώ
    # αφαίρεση στο κεντρικό → κλείνει και στο υποκατάστημα με τον καθρέφτη
    await db["tenants"].update_one({"_id": "solo"}, {"$unset": {"modules.coach": ""}})
    await ns.sync_branches(db, "solo")
    assert "coach" not in (await db["tenants"].find_one({"_id": b["tenant_id"]}))["modules"]


# ── Φάση 3β: θέσεις χρηστών ΑΝΑ φαρμακείο ─────────────────────────────────────────────────────────────
async def test_seats_per_pharmacy_billed_to_head(monkeypatch):
    db = await _db(monkeypatch)
    user, charged = await _single(db, monkeypatch, days_left=15)
    import app.services.rbac_seed as rs
    import app.services.seats_service as ss
    monkeypatch.setattr(ss, "shared_db", lambda: db)

    async def seed(tenant_id):
        return None
    monkeypatch.setattr(rs, "seed_rbac", seed)
    import app.services.receipts as rc

    async def quiet(*a, **k):
        return None
    monkeypatch.setattr(rc, "record", quiet)
    import app.services.session_service as sess

    async def live(tid):
        return 0
    monkeypatch.setattr(sess, "live_count", live)
    await ns.expand(db, tenant_id="solo", user=user, add=2)               # 3 φαρμακεία
    net = await db["pharmacy_networks"].find_one({"head_tenant_id": "solo"})
    b = await ns.activate_slot(db, net=net, n=2, user=user, name="Υποκατάστημα")
    bsub = await db["subscriptions"].find_one({"tenant_id": b["tenant_id"]})
    assert bsub["seats"] == 3                                              # περιλαμβανόμενες του πακέτου
    before = len(charged)
    await ss.change_seats(b["tenant_id"], 5)                               # +2 ΜΟΝΟ σε αυτό το φαρμακείο
    assert len(charged) == before + 1 and charged[-1] == round(round(2 * 300 * 15 / 30) * 1.24)
    assert (await db["subscriptions"].find_one({"tenant_id": b["tenant_id"]}))["seats"] == 5
    assert (await db["subscriptions"].find_one({"tenant_id": "solo"}))["seats"] == 3   # το κεντρικό ίδιο
    await ns.sync_branches(db, "solo")
    assert (await db["subscriptions"].find_one({"tenant_id": b["tenant_id"]}))["seats"] == 5   # ο καθρέφτης δεν τις πειράζει
    head = await db["subscriptions"].find_one({"tenant_id": "solo"})
    nc = await bs.next_charge(db, head)
    assert nc["net"] == 3 * (5900 + 3000) + 2 * 300                        # N × (πακέτο+πρόσθετα) + θέσεις φαρμακείου
    d = await inv.create_for_payment(tenant_id="solo", kind="renewal", gross_cents=nc["gross"],
                                     payment={"transaction_id": "rn"})
    seats_line = [ln for ln in d["lines"] if ln["item_key"] == "seats"][0]
    assert seats_line["qty"] == 2.0 and seats_line["net"] == 600


async def test_network_upgrade_times_n_and_branches_follow(monkeypatch):
    db = await _db(monkeypatch)
    user, _ = await _single(db, monkeypatch, days_left=15)
    import app.services.plan_change_service as pcs
    import app.services.rbac_seed as rs
    monkeypatch.setattr(pcs, "shared_db", lambda: db)

    async def seed(tenant_id):
        return None
    monkeypatch.setattr(rs, "seed_rbac", seed)
    await db["packages"].insert_one({"_id": "adv", "name": "Advanced", "price_monthly": 8900,
                                     "included_users": 6, "modules": ["x"]})
    await ns.expand(db, tenant_id="solo", user=user, add=2)
    net = await db["pharmacy_networks"].find_one({"head_tenant_id": "solo"})
    b = await ns.activate_slot(db, net=net, n=2, user=user, name="Υποκατάστημα")
    try:                                                                   # από υποκατάστημα: όχι
        await pcs.request_change(b["tenant_id"], "adv", method="card")
        raise AssertionError("expected network_managed")
    except pcs.PlanChangeError as e:
        assert str(e) == "network_managed"
    # το «πληρώθηκε» αναβάθμισης: εκκρεμής αλλαγή όπως θα την άφηνε η πληρωμή
    unit = round((8900 - 5900) * 15 / 30)
    await db["subscriptions"].update_one({"tenant_id": "solo"}, {"$set": {"pending_change": {
        "plan": "adv", "plan_name": "Advanced", "kind": "upgrade", "billing_cycle": "monthly",
        "charge_amount": round(unit * 3 * 1.24), "unit_prorated_net": unit, "network_count": 3,
        "method": "viva", "viva_transaction_id": "up1"}}})
    import app.services.receipts as rc

    async def quiet(*a, **k):
        return None
    monkeypatch.setattr(rc, "record", quiet)
    assert (await pcs.apply_change("solo"))["ok"]
    bsub = await db["subscriptions"].find_one({"tenant_id": b["tenant_id"]})
    assert bsub["plan"] == "adv" and bsub["seats"] == 6                   # νέο πακέτο + χρήστες του σε ΟΛΑ
    d = await db["invoices"].find_one({"tenant_id": "solo", "kind": "upgrade"})
    assert d["lines"][0]["qty"] == 3.0 and d["lines"][0]["item_key"] == "pkg:adv:monthly"


# ── Φάση 3γ: ένταξη υπάρχοντος · αφαίρεση ενεργού ───────────────────────────────────────────────────
async def test_join_existing_pharmacy_at_its_period_end(monkeypatch):
    db = await _db(monkeypatch)
    user, charged = await _single(db, monkeypatch, days_left=15)
    await ns.expand(db, tenant_id="solo", user=user, add=1)                     # δίκτυο 2
    net = await db["pharmacy_networks"].find_one({"head_tenant_id": "solo"})
    await db["tenants"].insert_one({"_id": "other", "name": "Ξεχωριστό", "company": {"afm": A2}})
    await db["subscriptions"].insert_one({"tenant_id": "other", "plan": "pro", "status": "active", "seats": 4,
                                          "viva_transaction_id": "own-card", "payment_status": "card_saved",
                                          "current_period_end": NOW + timedelta(days=5)})
    r = await ns.schedule_join(db, net=net, tenant_id="other")
    assert r["effective_at"].date() == (NOW + timedelta(days=5)).date()       # στη ΔΙΚΗ του λήξη
    assert await ns.apply_due_joins(db, NOW) == 0                              # όχι ακόμη
    n_before = len(charged)
    assert await ns.apply_due_joins(db, NOW + timedelta(days=6)) == 1
    assert len(charged) == n_before + 1                                        # πληρώνει το κεντρικό, αναλογικά
    osub = await db["subscriptions"].find_one({"tenant_id": "other"})
    assert osub["network_head"] == "solo" and not osub.get("viva_transaction_id") and osub["seats"] == 4
    assert (await db["subscriptions"].find_one({"tenant_id": "solo"}))["network_count"] == 3
    u = await db["users"].find_one({"_id": user["_id"]})
    assert "other" in u.get("tenant_ids", [])
    try:
        await ns.schedule_join(db, net=await db["pharmacy_networks"].find_one(), tenant_id="other")
        raise AssertionError("expected already_in_network")
    except ns.NetworkError as e:
        assert str(e) == "already_in_network"


async def test_remove_active_branch_at_renewal(monkeypatch):
    db = await _db(monkeypatch)
    user, _ = await _single(db, monkeypatch)
    import app.services.rbac_seed as rs

    async def seed(tenant_id):
        return None
    monkeypatch.setattr(rs, "seed_rbac", seed)
    await ns.expand(db, tenant_id="solo", user=user, add=2)
    net = await db["pharmacy_networks"].find_one({"head_tenant_id": "solo"})
    b = await ns.activate_slot(db, net=net, n=2, user=user, name="Να φύγει")
    await ns.schedule_remove(db, tenant_id="solo", user=user, branch_tid=b["tenant_id"])
    assert (await db["subscriptions"].find_one({"tenant_id": b["tenant_id"]}))["network_head"] == "solo"  # ως την ανανέωση
    assert await ns.apply_due_reduction(db, "solo")
    bsub = await db["subscriptions"].find_one({"tenant_id": b["tenant_id"]})
    assert bsub["status"] == "expired" and "network_head" not in bsub
    assert (await db["subscriptions"].find_one({"tenant_id": "solo"}))["network_count"] == 2
    u = await db["users"].find_one({"_id": user["_id"]})
    assert b["tenant_id"] not in (u.get("tenant_ids") or [])
