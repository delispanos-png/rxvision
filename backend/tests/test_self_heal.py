"""Αυτοδιόρθωση (08/12/2026): κανόνες ευρετηρίων, φρένα, και ότι ΠΟΤΕ δεν κρατάμε τιμές ερωτημάτων."""
from datetime import datetime, timedelta, timezone

import pytest

from app.services import self_heal as sh


@pytest.fixture
async def mem(monkeypatch):
    from mongomock_motor import AsyncMongoMockClient

    from app.core import db as core_db
    mock = AsyncMongoMockClient(tz_aware=True)
    monkeypatch.setattr(core_db, "get_client", lambda: mock)
    sent: list = []

    async def _notify(db, sig, severity, text, *, throttle_h=6):
        sent.append((sig, severity, text))
        return True
    monkeypatch.setattr(sh, "notify", _notify)
    db = core_db.shared_db()
    db._sent = sent
    return db


def _prof(coll, flt, *, ms=900, docs=41565, ret=1, plan="IXSCAN { tenant_id: 1, barcode: 1 }", op="update"):
    e = {"ns": f"rxvision.{coll}", "op": op, "millis": ms, "docsExamined": docs, "nreturned": ret,
         "planSummary": plan, "ts": datetime.now(tz=timezone.utc)}
    if op == "update":
        e["command"] = {"q": flt, "u": {"$set": {"x": 1}}}
    elif op == "query":
        e["command"] = {"find": coll, "filter": flt}
    else:
        e["op"] = "command"          # έτσι τα γράφει ο profiler της MongoDB
        e["command"] = {"aggregate": coll, "pipeline": [{"$match": flt}]}
    return e


def test_shape_keeps_fields_never_values():
    x = sh.extract(_prof("pharmacy_products", {"tenant_id": "T-SECRET", "profarm_pid": "16375"}))
    assert x["fields"] == {"tenant_id": "eq", "profarm_pid": "eq"}
    assert "T-SECRET" not in repr(x) and "16375" not in repr(x), "ΠΟΤΕ τιμές (PII) στα στατιστικά"


def test_propose_keys_equality_then_range_tenant_first():
    f = {"status": "eq", "tenant_id": "eq", "executed_at": "range", "x": "other"}
    assert sh.propose_keys(f) == [("tenant_id", 1), ("status", 1), ("executed_at", 1)]


def test_complex_and_system_queries_are_ignored():
    assert sh.extract(_prof("system.profile", {"a": 1})) is None
    x = sh.extract(_prof("sync_jobs", {"$or": [{"a": 1}, {"b": 2}]}, op="query"))
    assert x["complex"] is True
    assert not sh.is_candidate({**x, "n": 999, "ms": 99999, "docs": 10**7, "ret": 1, "complex": True})


def test_covered_by_existing_prefix():
    assert sh.covered([("tenant_id", 1), ("product_id", 1)],
                      [[("tenant_id", 1), ("product_id", 1), ("executed_at", -1)]])
    assert not sh.covered([("tenant_id", 1), ("profarm_pid", 1)], [[("tenant_id", 1), ("barcode", 1)]])


async def test_repeated_slow_update_gets_one_auto_index(mem):
    for _ in range(25):
        await mem["system.profile"].insert_one(_prof("pharmacy_products", {"tenant_id": "T1", "profarm_pid": "1"}))
    await mem[sh.STATE].insert_one({"_id": "profile_cursor", "ts": datetime.now(tz=timezone.utc) - timedelta(hours=1)})
    assert await sh.collect_slow(mem) == 25
    made = await sh.auto_index(mem)
    assert made == ["auto_tenant_id_1_profarm_pid_1"]
    info = await mem["pharmacy_products"].index_information()
    assert "auto_tenant_id_1_profarm_pid_1" in info
    assert await mem[sh.AUTO_IDX].count_documents({"status": "active"}) == 1
    # δεύτερος κύκλος: ήδη καλυμμένο → κανένα νέο, καμία διπλή δημιουργία
    assert await sh.auto_index(mem) == []


async def test_brakes_one_per_collection_per_day(mem):
    now = datetime.now(tz=timezone.utc)
    for f in ("a", "b"):
        for _ in range(25):
            await mem["system.profile"].insert_one(_prof("pharmacy_products", {"tenant_id": "T1", f: "v"}))
    await mem[sh.STATE].insert_one({"_id": "profile_cursor", "ts": now - timedelta(hours=1)})
    await sh.collect_slow(mem)
    assert len(await sh.auto_index(mem)) == 1, "το πολύ ένα ανά πίνακα την ημέρα"


async def test_fast_or_rare_queries_do_not_trigger(mem):
    for _ in range(5):   # λίγες φορές
        await mem["system.profile"].insert_one(_prof("orders", {"tenant_id": "T1", "z": "v"}))
    await mem[sh.STATE].insert_one({"_id": "profile_cursor",
                                    "ts": datetime.now(tz=timezone.utc) - timedelta(hours=1)})
    await sh.collect_slow(mem)
    assert await sh.auto_index(mem) == []


async def test_slow_despite_index_is_reported_not_indexed(mem):
    await mem["prescription_items"].create_index([("tenant_id", 1), ("product_id", 1), ("executed_at", -1)])
    for _ in range(30):
        await mem["system.profile"].insert_one(_prof("prescription_items", {"tenant_id": "T1", "product_id": {"$in": [1]}},
                                                     op="aggregate", ms=14000, docs=431015, ret=101))
    await mem[sh.STATE].insert_one({"_id": "profile_cursor",
                                    "ts": datetime.now(tz=timezone.utc) - timedelta(hours=1)})
    await sh.collect_slow(mem)
    assert await sh.auto_index(mem) == []
    assert any(s[0].startswith("slow-covered-") for s in mem._sent), "θέλει κώδικα → ειδοποίηση"


async def test_full_disk_on_app_node_queues_prune_once(mem):
    await mem["node_metrics"].insert_many([{"_id": "RxVisionSRV01", "disk_pct": 91},
                                           {"_id": "RxVisionDB01", "disk_pct": 95},
                                           {"_id": "RxVisionSRV02", "disk_pct": 40}])
    await sh.check_disks(mem)
    await sh.check_disks(mem)
    cmds = [c async for c in mem["ops_commands"].find({})]
    assert [(c["node"], c["type"]) for c in cmds] == [("RxVisionSRV01", "prune")], "μία φορά, ποτέ σε DB κόμβο"
    assert any(s[0] == "disk-RxVisionDB01" and s[1] == "critical" for s in mem._sent)
