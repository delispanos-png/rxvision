"""Βελτιστοποιήσεις από τον τεχνικό έλεγχο ταχύτητας (08/12/2026): ίδιο αποτέλεσμα, φθηνότερο ερώτημα."""
from datetime import timedelta

import pytest

T = "T-PERF"


@pytest.fixture
async def mem(monkeypatch):
    from mongomock_motor import AsyncMongoMockClient

    from app.core import db as core_db
    mock = AsyncMongoMockClient(tz_aware=True)
    monkeypatch.setattr(core_db, "get_client", lambda: mock)
    return core_db.shared_db()


async def test_new_today_counts_only_first_ever_execution(mem, monkeypatch):
    from app.repositories import patient_intelligence as pi
    now = pi._now()
    t0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    await mem["prescription_executions"].insert_many([
        # Α: πρώτη φορά σήμερα → νέος (δύο εκτελέσεις σήμερα, μετρά μία φορά)
        {"tenant_id": T, "patient_ref": "A", "executed_at": t0 + timedelta(minutes=5)},
        {"tenant_id": T, "patient_ref": "A", "executed_at": t0 + timedelta(minutes=9)},
        # Β: ήρθε και πέρσι → ΟΧΙ νέος
        {"tenant_id": T, "patient_ref": "B", "executed_at": t0 + timedelta(minutes=7)},
        {"tenant_id": T, "patient_ref": "B", "executed_at": t0 - timedelta(days=300)},
        # Γ: μόνο παλιά → δεν αφορά το σήμερα
        {"tenant_id": T, "patient_ref": "C", "executed_at": t0 - timedelta(days=3)},
        # άλλο φαρμακείο: ο Α εκεί δεν κάνει τον Α «παλιό» και δεν μετρά εδώ
        {"tenant_id": "OTHER", "patient_ref": "A", "executed_at": t0 - timedelta(days=30)},
    ])
    td = await pi.PatientIntelligenceRepository(tenant_id=T).today()
    assert td["new_patients"] == 1


def test_perf_indexes_declared():
    from app.core.db import INDEXES
    keys = {(c, tuple(k)) for c, k, _ in INDEXES}
    assert ("sync_jobs", (("status", 1), ("updated_at", 1))) in keys
    assert ("pharmacy_products", (("tenant_id", 1), ("profarm_pid", 1))) in keys
    assert ("prescription_executions", (("tenant_id", 1), ("patient_ref", 1), ("executed_at", -1))) in keys
