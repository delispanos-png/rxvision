"""Εμβολιασμοί φαρμακείου (92…, `vaccinations`) στην ημερήσια συμφωνία & στην αναλυτική κατάθεση
(27/10/2026): εμφανίζονταν μόνο στον έλεγχο barcode. Μία πηγή (`_pharmacy_vacc`) για όλα —
χωρίς ακυρωμένους, χωρίς άλλα φαρμακεία. ΜΙΑ υποβολή με τα εκτελεσμένα εμβόλια: «ΕΟΠΥΥ - Εμβόλια»."""

from __future__ import annotations

from datetime import datetime, timezone

from mongomock_motor import AsyncMongoMockClient

from app.repositories import base as base_mod
from app.repositories.reimbursement import EOPYY_VAC, ReimbursementRepository

AT = datetime(2026, 10, 19, 9, 30, tzinfo=timezone.utc)


async def _repo(monkeypatch):
    db = AsyncMongoMockClient()["pv_closing"]
    monkeypatch.setattr(base_mod.db_resolver, "resolve", lambda **_: db)
    await db.prescription_executions.insert_one({
        "tenant_id": "t1", "external_id": "2610191234567:1", "executed_at": AT, "status": "executed",
        "fund_id": "F1", "amount_total": 1000, "amount_claimed": 750, "patient_share": 250, "details": {}})
    base = {"source": "INFLUENZA", "executed_at": AT, "total_price": 600, "insurance_part": 600,
            "patient_part": 0, "vaccine_name": "VAXIGRIP", "patient_name": "ΠΑΠΑΔΟΠΟΥΛΟΣ ΓΙΑΝΝΗΣ"}
    await db.vaccinations.insert_many([
        {**base, "tenant_id": "t1", "barcode": "9210190000001"},
        {**base, "tenant_id": "t1", "barcode": "9210190000002", "cancelled": True},   # ακυρωμένος
        {**base, "tenant_id": "t2", "barcode": "9210190000003"},                       # άλλο φαρμακείο
        # «διενέργεια εμβολιασμού» πάνω σε συνταγή γιατρού: χωρίς barcode, μηδενικά ποσά → ΔΕΝ είναι συνταγή
        {"tenant_id": "t1", "source": "INFLUENZA", "executed_at": AT, "barcode": None, "total_price": None,
         "insurance_part": None, "patient_part": None, "vaccine_name": "VAXIGRIP"},
    ])
    return ReimbursementRepository(tenant_id="t1")


async def test_daily_reconciliation_counts_pharmacy_vaccinations(monkeypatch):
    repo = await _repo(monkeypatch)
    d = await repo.daily_reconciliation("2026-10")
    assert EOPYY_VAC in d["groups"]
    assert d["totals"]["executions"] == 2 and d["totals"]["rx"] == 2
    assert d["totals"]["claim"] == 750 + 600
    only = await repo.daily_reconciliation("2026-10", group=EOPYY_VAC)
    assert only["totals"]["executions"] == 1 and only["totals"]["claim"] == 600
    picked = await repo.daily_reconciliation("2026-10", group=EOPYY_VAC, day_ids="2026-10-19")
    assert picked["ids"] == [] and [v["barcode"] for v in picked["vaccinations"]] == ["9210190000001"]


async def test_closing_report_has_pharmacy_vaccination_fund(monkeypatch):
    repo = await _repo(monkeypatch)
    rep = await repo.closing_report("2026-10")
    pv = next(f for f in rep["funds"] if f["fund"] == EOPYY_VAC)
    assert pv["rx"] == 1 and pv["claim"] == 600 and pv["invoice"]["issue"]
    assert pv["days"] == [{"date": "2026-10-19", "rx": 1, "claim": 600, "retail": 600, "patient": 0}]
    assert rep["grand"]["claim"] == 750 + 600
    assert rep["totals"]["rx"] == 2 and rep["totals"]["claim"] == 750 + 600


async def test_merges_with_executed_vaccines_into_one_submission(monkeypatch):
    repo = await _repo(monkeypatch)
    db = repo._db
    await db.fund_groups.insert_one({"name": "ΕΟΠΥΥ", "codes": ["EOPYY"]})
    await db.insurance_funds.insert_one({"_id": "F2", "tenant_id": "t1", "code": "EOPYY", "name": "ΕΟΠΥΥ"})
    await db.prescription_executions.insert_one({
        "tenant_id": "t1", "external_id": "2610197654321:1", "executed_at": AT, "status": "executed",
        "fund_id": "F2", "amount_total": 2000, "amount_claimed": 2000, "patient_share": 0,
        "details": {"vaccines": True}})
    rep = await repo.closing_report("2026-10")
    vac = [f for f in rep["funds"] if f["is_vaccine"]]
    assert [f["fund"] for f in vac] == [EOPYY_VAC]                    # ΜΙΑ γραμμή, όχι δύο
    assert vac[0]["rx"] == 2 and vac[0]["claim"] == 2000 + 600
    assert vac[0]["days"] == [{"date": "2026-10-19", "rx": 2, "claim": 2600, "retail": 2600, "patient": 0}]
    d = await repo.daily_reconciliation("2026-10", group=EOPYY_VAC)
    assert d["totals"]["executions"] == 2 and d["totals"]["claim"] == 2600
    assert d["groups"].count(EOPYY_VAC) == 1


async def test_non_eopyy_fund_goes_to_its_own_submission(monkeypatch):
    """07/12/2026: εμβολιασμοί 92… ασφαλισμένων Τ.Υ.Π.Ε.Τ. / Ε.Δ.Ο.Ε.Α.Π. πήγαιναν στο «ΕΟΠΥΥ - Εμβόλια».
    Το ταμείο έρχεται από την ΗΔΥΚΑ (patient.socialInsurance) — ίδια ομάδα με τις συνταγές του ταμείου."""
    repo = await _repo(monkeypatch)
    db = repo._db
    await db.fund_groups.insert_one({"name": "ΕΟΠΥΥ", "codes": ["Ο.Α.Ε.Ε."]})
    await db.vaccinations.insert_many([
        {"tenant_id": "t1", "source": "INFLUENZA", "executed_at": AT, "barcode": "9210190000010",
         "total_price": 1654, "insurance_part": 1654, "patient_part": 0, "fund_code": "Τ.Υ.Π.Ε.Τ."},
        {"tenant_id": "t1", "source": "INFLUENZA", "executed_at": AT, "barcode": "9210190000011",
         "total_price": 1654, "insurance_part": 1654, "patient_part": 0, "fund_code": "Ο.Α.Ε.Ε."}])
    rep = await repo.closing_report("2026-10")
    funds = {f["fund"]: f for f in rep["funds"]}
    assert funds["Τ.Υ.Π.Ε.Τ."]["claim"] == 1654 and funds["Τ.Υ.Π.Ε.Τ."]["is_eopyy"] is False
    assert funds[EOPYY_VAC]["rx"] == 2 and funds[EOPYY_VAC]["claim"] == 600 + 1654   # χωρίς ταμείο + ΕΟΠΥΥ
    d = await repo.daily_reconciliation("2026-10", group="Τ.Υ.Π.Ε.Τ.")
    assert "Τ.Υ.Π.Ε.Τ." in d["groups"] and d["totals"]["claim"] == 1654
    scan = await repo.physical_scan("2026-10", "9210190000010")
    assert scan["flags"]["fund"] == "Τ.Υ.Π.Ε.Τ." and scan["flags"]["is_eopyy"] is False


def test_influenza_map_keeps_fund_not_member_number():
    from app.services.ingestion.influenza import _map
    rec = {"id": 1, "barcode": "9261105964917", "status": {"id": 6, "name": "ΕΚΤΕΛΕΣΜΕΝΗ"},
           "executionDate": "2026-11-05T10:23:04", "patient": {"amka": "", "socialInsurance": {
               "id": 37, "ama": "123", "socInsShortName": "Τ.Υ.Π.Ε.Τ.",
               "socInsName": "Ταμείο Υγείας Προσωπικού Εθνικής Τράπεζας"}}}
    m = _map(rec, "t1", "pepper", AT)
    assert m["fund_code"] == "Τ.Υ.Π.Ε.Τ." and m["fund_hdika_id"] == 37
    assert "123" not in str(m)
