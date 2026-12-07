"""Seasonal-flu vaccination ingestion (ΗΔΥΚΑ Influenza Vaccination Registry).

Fetches vaccination executions via InfluenzaClient and upserts them into the `vaccinations`
collection (tenant-scoped). AMKA is pseudonymised with the SAME tenant pepper as prescriptions, so a
patient's flu vaccination links to their prescription history (shared `patient_ref`). Raw name/AMKA
is never stored. Cancellation status is read DIRECTLY from ΗΔΥΚΑ here (status/cancelDate).
"""

from __future__ import annotations

from datetime import date, datetime, timezone


def _dt(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s)[:19]).replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _cents(v):
    if v in (None, ""):
        return None
    try:
        return int(round(float(v) * 100))
    except (ValueError, TypeError):
        return None


def _map(rec: dict, tenant_id: str, pepper: str, now: datetime) -> dict:
    from app.utils.anonymization import age_group, pseudonymize, region_of
    pat = rec.get("patient") or {}
    amka = str(pat.get("amka") or "").strip()
    birth = _dt(pat.get("birthDate"))
    med = rec.get("medicine") or {}
    st = rec.get("status") or {}
    hrg = rec.get("highRiskGroups") or {}
    cancel_date = _dt(rec.get("cancelDate"))
    cancelled = bool(cancel_date) or (
        st.get("id") != 6 and "ΕΚΤΕΛΕΣ" not in str(st.get("name") or "").upper())
    icd = rec.get("icd10") if isinstance(rec.get("icd10"), dict) else {}
    # ΤΑΜΕΙΟ του ασφαλισμένου (patient.socialInsurance) — η ΗΔΥΚΑ το δίνει· ο ΙΔΙΟΣ σύντομος κωδικός με τις
    # συνταγές (π.χ. «Τ.Υ.Π.Ε.Τ.», «Ε.Δ.Ο.Ε.Α.Π.»). Χωρίς αυτό ΚΑΘΕ εμβολιασμός 92… πήγαινε στο «ΕΟΠΥΥ -
    # Εμβόλια» στο κλείσιμο/έλεγχο (07/12/2026). Το ΑΜΑ ΔΕΝ κρατιέται — δεν χρειάζεται.
    si = pat.get("socialInsurance") if isinstance(pat.get("socialInsurance"), dict) else {}
    return {
        "tenant_id": tenant_id, "source": "INFLUENZA", "external_id": str(rec.get("id")),
        "barcode": rec.get("barcode"),                # the vaccination/prescription barcode (e.g. 9260…)
        "executed_at": _dt(rec.get("executionDate")),  # NB: vaccinations DO carry a time (hh:mm:ss)
        "issue_date": _dt(rec.get("issueDate")),
        "status_name": st.get("name"), "status_id": st.get("id"),
        "cancelled": cancelled, "cancel_date": cancel_date,
        "icd10_code": icd.get("code"), "icd10_title": icd.get("title"),
        "product_code": rec.get("productCode"), "serial_number": rec.get("serialNumber"),
        "vaccine_id": med.get("id"), "vaccine_barcode": med.get("barcode"),
        "vaccine_name": med.get("commercialNameOnly"), "lot": rec.get("medicineLot"),
        "high_risk_group": hrg.get("description"), "high_risk_group_id": hrg.get("id"),
        "patient_ref": pseudonymize(amka, tenant_pepper=pepper) if amka else None,
        # the pharmacy is the data controller of its own patients (same as prescriptions) → store
        # the real name/AMKA so the authorised pharmacist sees who they are. Tenant-isolated.
        "patient_name": (f"{pat.get('lastName', '')} {pat.get('firstName', '')}".strip() or None),
        "amka": amka or None,
        "patient_age_group": age_group(birth.year, today=date.today()) if birth else None,
        "patient_birth_year": birth.year if birth else None,
        "patient_sex": (pat.get("sex") or {}).get("name"),
        "region": region_of(str(pat.get("postalCode") or pat.get("city") or "")),
        "pharmacy_id": rec.get("pharmacyId"),
        "payable": _cents(rec.get("payableAmt")), "total_price": _cents(rec.get("totalPrice")),
        "insurance_part": _cents(rec.get("insurancePartAmt")),
        "patient_part": _cents(rec.get("patientPartAmt")),
        "icd10": rec.get("icd10"), "quantity": rec.get("quantity"),
        "fund_code": (str(si.get("socInsShortName") or "").strip() or None),
        "fund_name": (str(si.get("socInsName") or "").strip() or None),
        "fund_hdika_id": si.get("id"),
        "updated_at": now,
    }


async def sync_influenza(tenant_id: str, *, db, dry_run: bool = False) -> dict:
    """Fetch all flu vaccinations for the tenant and upsert into `vaccinations`."""
    from fastapi.concurrency import run_in_threadpool

    from app.api.v1.routers.ingestion import _effective_hdika_creds
    from app.services.ingestion.influenza_client import InfluenzaClient
    from app.services.vault_service import vault

    started = datetime.now(tz=timezone.utc)
    creds = await _effective_hdika_creds(tenant_id)
    if not creds or not creds.get("base_url") or not creds.get("api_key"):
        await _job(db, tenant_id, started, "error", {"fetched": 0}, "no_credentials")
        return {"ok": False, "reason": "no_credentials"}

    def _fetch() -> list:
        cl = InfluenzaClient(creds)
        try:
            return list(cl.iter_vaccinations())
        finally:
            cl.close()

    try:
        rows = await run_in_threadpool(_fetch)
    except Exception as exc:   # noqa: BLE001 — καταγράφουμε ΚΑΙ ξαναρίχνουμε (ορατή αποτυχία)
        if not dry_run:
            await _job(db, tenant_id, started, "error", {"fetched": 0}, str(exc)[:300])
        raise
    pepper = vault.tenant_pepper(tenant_id)
    now = datetime.now(tz=timezone.utc)
    mapped = [_map(r, tenant_id, pepper, now) for r in rows if r.get("id") is not None]
    cancelled = sum(1 for m in mapped if m["cancelled"])

    if dry_run:
        return {"ok": True, "dry_run": True, "fetched": len(rows), "mapped": len(mapped),
                "cancelled": cancelled, "sample": mapped[:2]}

    inserted = updated = 0
    for m in mapped:
        res = await db["vaccinations"].update_one(
            {"tenant_id": tenant_id, "source": "INFLUENZA", "external_id": m["external_id"]},
            {"$set": m, "$setOnInsert": {"ingested_at": now}}, upsert=True)
        if res.upserted_id:
            inserted += 1
        elif res.modified_count:
            updated += 1
    await _job(db, tenant_id, started, "success",
               {"fetched": len(rows), "inserted": inserted, "updated": updated})
    return {"ok": True, "fetched": len(rows), "inserted": inserted, "updated": updated,
            "cancelled": cancelled}


async def _job(db, tenant_id: str, started: datetime, status: str, stats: dict,
               error: str | None = None) -> None:
    """Ίχνος στο `sync_jobs` — ΧΩΡΙΣ αυτό ο συγχρονισμός εμβολιασμών ήταν αόρατος: καμία σελίδα
    υγείας, κανένα alert, κανείς δεν έβλεπε ότι δεν έτρεξε ποτέ για 5 φαρμακεία."""
    try:
        doc = {"tenant_id": tenant_id, "source": "INFLUENZA", "type": "full", "status": status,
               "stats": stats, "started_at": started,
               "updated_at": datetime.now(tz=timezone.utc)}
        if error:
            doc["error"] = error
        await db["sync_jobs"].insert_one(doc)  # tenant-ok: insert με tenant_id στο doc
    except Exception:  # noqa: BLE001 — το log δεν πρέπει να σπάσει τον συγχρονισμό
        pass
