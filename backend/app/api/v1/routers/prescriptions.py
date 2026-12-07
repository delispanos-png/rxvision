"""Prescription Analytics router."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query

from fastapi import HTTPException, status
from pydantic import BaseModel

from app.core.deps import TenantContext, require
from app.repositories.prescriptions import PrescriptionRepository

router = APIRouter()


async def _flu_vaccination_rows(tenant_id: str, date_from, date_to, barcode, page, page_size,
                                demo: bool = False):
    """Flu vaccinations mapped into the prescriptions-list row shape (separate `vaccinations` coll)."""
    from app.core.db import shared_db
    from app.repositories.base import jsonsafe
    from app.repositories.prescriptions import PrescriptionRepository
    db = shared_db()
    # Ίδιος ορισμός με τον αριθμό των Δεικτών/Dashboard (`_PV_MATCH`), αλλιώς η κάρτα και η λίστα διαφωνούν.
    q = {"tenant_id": tenant_id, **PrescriptionRepository._PV_MATCH}
    if barcode and barcode.strip():
        q["barcode"] = barcode.strip()
    else:
        q["executed_at"] = {"$gte": date_from, "$lt": date_to}
    rows = []
    async for v in (db["vaccinations"].find(q).sort("executed_at", -1)
                    .skip((page - 1) * page_size).limit(page_size)):
        rows.append(_vacc_row(v, demo))
    return {"page": page, "page_size": page_size, "items": jsonsafe(rows)}


def _vacc_row(v: dict, demo: bool = False) -> dict:
    """Συνταγή εμβολίου του φαρμακείου (Μητρώο Εμβολιασμών ΗΔΥΚΑ) σε μορφή γραμμής της λίστας Συνταγών."""
    from app.utils.masking import mask_amka, mask_name
    return {
        "external_id": v.get("barcode") or v.get("external_id"), "is_vaccination": True,
        "executed_at": v.get("executed_at"), "source": "INFLUENZA",
        "patient_name": v.get("patient_name"), "amka": v.get("amka"),
        # ταμείο του ασφαλισμένου (από 07/12/2026)· παλιές εγγραφές χωρίς ταμείο → το εμβόλιο, όπως πριν
        "fund_name": v.get("fund_code") or v.get("vaccine_name") or "Εμβόλιο Γρίπης",
        "fund_general": v.get("vaccine_name") or "Εμβόλιο Γρίπης",
        "status": "cancelled" if v.get("cancelled") else "executed",
        "has_unexecuted_substances": False,
        "amount_total": v.get("total_price") or v.get("payable") or 0,
        "amount_claimed": v.get("insurance_part") or 0,
        "patient_share": v.get("patient_part") or 0,
        "icd10": [v["icd10_code"]] if v.get("icd10_code") else [],
        "icd10_named": ([f"{v['icd10_code']} — {v['icd10_title']}"] if v.get("icd10_code") and v.get("icd10_title")
                        else ([v["icd10_code"]] if v.get("icd10_code") else [])),
        "details": {"vaccine": v.get("vaccine_name"), "age": v.get("patient_age_group"),
                    "risk": v.get("high_risk_group"), "lot": v.get("lot")},
    } | ({"patient_name": mask_name(v.get("patient_name"), True), "amka": mask_amka(v.get("amka"), True)}
         if demo else {})


async def _vaccination_rows_for_list(tenant_id: str, *, date_from, date_to, barcode, amka, patient,
                                     icd10, limit: int, sort: str, direction: int, demo: bool) -> list[dict]:
    """Συνταγές εμβολίων για την ΚΑΝΟΝΙΚΗ λίστα (14/10/2026): ίδια λογική φίλτρων με τις εκτελέσεις —
    αριθμός/ΑΜΚΑ/όνομα αγνοούν την περίοδο, αλλιώς περίοδος. Ακυρωμένες εκτός."""
    from app.core.db import shared_db
    from app.repositories.prescriptions import PrescriptionRepository
    q: dict = {"tenant_id": tenant_id, **PrescriptionRepository._PV_MATCH}
    if barcode and barcode.strip():
        rx = {"$regex": "^" + re.escape(barcode.strip())}
        q["$or"] = [{"barcode": rx}, {"external_id": rx}]
    elif (amka and amka.strip()) or (patient and patient.strip()):
        if amka and amka.strip():
            q["amka"] = amka.strip()
        if patient and patient.strip():
            q["patient_name"] = {"$regex": re.escape(patient.strip()), "$options": "i"}
    else:
        q["executed_at"] = {"$gte": date_from, "$lt": date_to}
    if icd10:
        q["icd10_code"] = icd10
    field = {"executed_at": "executed_at", "amount_total": "total_price",
             "amount_claimed": "insurance_part", "external_id": "barcode"}[sort]
    return [_vacc_row(v, demo) async for v in shared_db()["vaccinations"].find(q)
            .sort(field, 1 if direction >= 0 else -1).limit(limit)]


@router.get("/by-coupon")
async def by_coupon(
    code: str,
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    """«Σε ποιον δώσαμε αυτό το κουτί;» — σαρώνεις το QR ή την ταινία ΕΟΦ και βρίσκεις τον πελάτη."""
    repo = PrescriptionRepository(tenant_id=ctx.tenant_id, demo=ctx.demo)
    res = await repo.by_coupon(code)
    # Ο ίδιος σαρωτής απαντά ΚΑΙ στο «ποιο κουτί» ΚΑΙ στο «ποιοι πήραν το ίδιο σκεύασμα».
    res["product"] = await repo.by_product(code)
    return res


@router.get("/detail/{external_id}")
async def execution_detail(
    external_id: str,
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    repo = PrescriptionRepository(tenant_id=ctx.tenant_id, demo=ctx.demo)
    detail = await repo.execution_detail(external_id)
    if detail is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "execution_not_found")
    return detail


@router.get("/checks/{external_id}")
async def closing_checks(
    external_id: str,
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    """Έλεγχος κλεισίματος: έλεγχοι υπερδοσολογίας + ειδικών φαρμάκων ανά γραμμή της συνταγής."""
    res = await PrescriptionRepository(tenant_id=ctx.tenant_id, demo=ctx.demo).closing_checks(external_id)
    if res is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "execution_not_found")
    return res


@router.get("/check-settings")
async def get_check_settings(
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    from app.core.db import shared_db
    s = await shared_db()["rx_check_settings"].find_one({"tenant_id": ctx.tenant_id}) or {}
    return {"ultra_levure_check": s.get("ultra_levure_check", True)}


class CheckSettingsIn(BaseModel):
    ultra_levure_check: bool = True


@router.post("/check-settings")
async def set_check_settings(
    body: CheckSettingsIn,
    ctx: TenantContext = Depends(require("prescriptions:write", module="prescription_analytics")),
):
    from app.core.db import shared_db
    from datetime import datetime as _dt, timezone as _tz
    await shared_db()["rx_check_settings"].update_one(
        {"tenant_id": ctx.tenant_id},
        {"$set": {"tenant_id": ctx.tenant_id, "ultra_levure_check": body.ultra_levure_check,
                  "updated_at": _dt.now(tz=_tz.utc)}}, upsert=True)
    return {"ok": True}


@router.get("/idika-print/{external_id}")
async def idika_printout(
    external_id: str,
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    """The official ΗΔΥΚΑ prescription form (PDF) for this execution, fetched live from
    ΗΔΥΚΑ (/api/v1/prescriptions/print/{barcode}?executionNo=N) and streamed back to the UI."""
    from fastapi import Response
    from app.api.v1.routers.ingestion import _effective_hdika_creds
    from app.services.ingestion.hdika_client import HdikaClient
    bc, _, execno = str(external_id).partition(":")
    creds = await _effective_hdika_creds(ctx.tenant_id)
    if not creds.get("base_url") or not creds.get("api_key"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "ΗΔΥΚΑ δεν είναι ρυθμισμένο.")
    client = HdikaClient(creds)
    try:
        params = {"executionNo": int(execno or 1)}
        if creds.get("pharmacy_id"):
            params["pharmacyId"] = creds["pharmacy_id"]
        r = client.get_pdf(f"/api/v1/prescriptions/print/{bc}", params)
    except Exception as exc:  # noqa: BLE001 — surface a clean error to the UI
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Αποτυχία λήψης εντύπου ΗΔΥΚΑ: {exc}")
    finally:
        client.close()
    if r.status_code != 200 or "pdf" not in (r.headers.get("content-type") or ""):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Το έντυπο ΗΔΥΚΑ δεν είναι διαθέσιμο.")
    return Response(content=r.content, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{bc}.pdf"'})


@router.get("/repeats/{external_id}")
async def prescription_repeats(
    external_id: str,
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    """The repeat tree — all executions of this prescription's barcode + next expected."""
    repo = PrescriptionRepository(tenant_id=ctx.tenant_id, demo=ctx.demo)
    return await repo.repeats(external_id)


@router.get("/idika/{barcode}")
async def idika_full_detail(
    barcode: str,
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    """Live, portal-equivalent detail straight from the ΗΔΥΚΑ CDA (on-demand): issue/
    deadline dates, exemption/opinion/surcharge flags, per-line lot/prices/dosage."""
    from fastapi.concurrency import run_in_threadpool
    from app.api.v1.routers.ingestion import _effective_hdika_creds
    from app.services.ingestion.hdika_client import HdikaClient

    creds = await _effective_hdika_creds(ctx.tenant_id)
    if not creds:
        raise HTTPException(status.HTTP_409_CONFLICT, "no_idika_credentials")

    bc = barcode.split(":")[0]  # external_id is "barcode:executionNo" → ΗΔΥΚΑ wants the bare barcode
    def _fetch() -> dict:
        client = HdikaClient(creds)
        try:
            return client.fetch_cda_full(bc)
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    data = await run_in_threadpool(_fetch)
    if not data:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "idika_fetch_failed")
    return data


@router.get("")
async def list_prescriptions(
    date_from: datetime = Query(...),
    date_to: datetime = Query(...),
    fund_id: str | None = None,
    doctor_id: str | None = None,
    icd10: str | None = None,
    barcode: str | None = None,
    amka: str | None = None,
    patient: str | None = None,
    status: str | None = None,            # "executed" | "partial"
    characteristic: str | None = None,    # χαρακτηριστικό συνταγής (βλ. _CHARACTERISTICS)
    # Από κάρτα στατιστικών: ΜΟΝΟ ό,τι μετρά στα στατιστικά (όχι εξαιρεμένες) — ίδιος κανόνας με
    # την κάρτα, ώστε «Ν συνταγές» στην κάρτα = Ν γραμμές στη λίστα.
    countable: bool = False,
    sort: str = "executed_at",
    dir: int = -1,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    repo = PrescriptionRepository(tenant_id=ctx.tenant_id, demo=ctx.demo)
    # Special category: flu vaccinations live in the separate `vaccinations` collection — when the
    # «Εμβολιασμοί Γρίπης» characteristic is picked, return those mapped into the same list row shape.
    if "flu_vaccination" in {x.strip() for x in (characteristic or "").split(",")}:
        return await _flu_vaccination_rows(ctx.tenant_id, date_from, date_to, barcode, page, page_size,
                                           demo=ctx.demo)
    query: dict = {"executed_at": {"$gte": date_from, "$lt": date_to}}
    if fund_id:
        query["fund_id"] = fund_id
    if doctor_id:
        query["doctor_id"] = doctor_id
    if icd10:
        query["icd10"] = icd10
    if barcode and barcode.strip():
        # search by prescription barcode (prefix match); ignore the date window so a
        # known barcode is found regardless of the selected period.
        query.pop("executed_at", None)
        query["external_id"] = {"$regex": "^" + re.escape(barcode.strip())}
    # ΑΜΚΑ ή/και όνομα ασθενή → περιορισμός σε ασθενείς που ταιριάζουν (αγνοεί την περίοδο)
    if (amka and amka.strip()) or (patient and patient.strip()):
        refs = await repo.find_patient_refs(amka=amka, name=patient)
        query.pop("executed_at", None)
        query["patient_ref"] = {"$in": refs}   # κενό → 0 αποτελέσματα (σωστό)
    # κατάσταση εκτέλεσης
    if status == "executed":
        query["has_unexecuted_substances"] = False
    elif status == "partial":
        query["has_unexecuted_substances"] = True
    # χαρακτηριστικά συνταγής — πολλαπλά (comma-separated), συνδυάζονται με AND
    for tok in (characteristic or "").split(","):
        tok = tok.strip()
        if not tok:
            continue
        if tok == "repeat":
            query["repeat_total"] = {"$gt": 1}
        elif tok == "simple":
            # όπως η κάρτα: και όσες δεν έχουν καταγεγραμμένο πλήθος επαναλήψεων (null ≤ 1)
            query["repeat_total"] = {"$not": {"$gt": 1}}
        elif tok in ("3", "4", "5", "6"):
            query["repeat_total"] = int(tok)
        elif tok == "monthly":
            query["details.interval_months"] = 1
        elif tok == "bimonthly":
            query["details.interval_months"] = 2
        elif tok == "galenic":   # not an execution flag — filter by executions with a γαληνικό item
            query["_id"] = {"$in": await repo.galenic_exec_ids(date_from, date_to)}
        elif tok == "cancelled":  # show ONLY cancelled (ακυρωμένες) — they're hidden by default
            query["status"] = "cancelled"
        elif tok in _CHARACTERISTICS:
            query[f"details.{tok}"] = True
    # ακυρωμένες συνταγές εξαιρούνται από προεπιλογή (φαίνονται μόνο με το φίλτρο «cancelled»)
    if query.get("status") != "cancelled":
        query["status"] = {"$ne": "cancelled"}
    if countable:
        query["excluded_from_stats"] = {"$ne": True}
    # Συνταγές ΕΜΒΟΛΙΩΝ του φαρμακείου (ζουν στο `vaccinations`) ΜΕΣΑ στην κανονική λίστα — εκτός αν
    # τα φίλτρα δεν τις αφορούν (ταμείο/ιατρός/χαρακτηριστικό/μερικές/κάρτα στατιστικών).
    vacc_ok = (not fund_id and not doctor_id and not countable and status != "partial"
               and not (characteristic or "").strip() and sort in _MERGE_SORTS)
    if not vacc_ok:
        items = await repo.list_executions(query, skip=(page - 1) * page_size, limit=page_size,
                                           sort=sort, direction=dir)
        return {"page": page, "page_size": page_size, "items": items}
    upto = page * page_size     # συγχώνευση: οι πρώτες `upto` από κάθε πηγή, ταξινόμηση, κομμάτι σελίδας
    ex_rows = await repo.list_executions(query, skip=0, limit=upto, sort=sort, direction=dir)
    from app.repositories.base import jsonsafe
    vac_rows = jsonsafe(await _vaccination_rows_for_list(
        ctx.tenant_id, date_from=date_from, date_to=date_to, barcode=barcode, amka=amka,
        patient=patient, icd10=icd10, limit=upto, sort=sort, direction=dir, demo=ctx.demo))
    merged = sorted(ex_rows + vac_rows, key=lambda r: (r.get(sort) is None, r.get(sort) or 0)
                    if sort != "executed_at" else str(r.get("executed_at") or ""),
                    reverse=dir < 0)
    return {"page": page, "page_size": page_size, "items": merged[(page - 1) * page_size: upto]}


_MERGE_SORTS = {"executed_at", "amount_total", "amount_claimed", "external_id"}


# Επιτρεπτά χαρακτηριστικά συνταγής για φιλτράρισμα (πεδία στο details, βλ. hdika_cda).
_CHARACTERISTICS = {"chronic", "narcotic", "antibiotic", "special_antibiotic", "high_cost",
                    "vaccines", "desensitization", "n3816", "ifet", "ifet_import", "heparin",
                    "home_delivery", "negative_list", "single_dose", "intangible", "by_brand",
                    "ekas", "eopyy_only", "hospital_only", "eopyy_preapproval", "outside_eopyy",
                    "consumables", "supplementary_cover"}


@router.get("/by-fund")
async def by_fund(
    date_from: datetime = Query(...),
    date_to: datetime = Query(...),
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    repo = PrescriptionRepository(tenant_id=ctx.tenant_id, demo=ctx.demo)
    return {"items": await repo.by_fund(date_from, date_to)}


@router.get("/characteristics")
async def characteristics(
    date_from: datetime = Query(...),
    date_to: datetime = Query(...),
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    """Πλήθος + αξία εκτελέσεων ανά χαρακτηριστικό συνταγής (για την ανάλυση «ανά είδος»)."""
    repo = PrescriptionRepository(tenant_id=ctx.tenant_id, demo=ctx.demo)
    return await repo.characteristics_breakdown(date_from, date_to)


@router.get("/aggregate")
async def aggregate(
    group_by: Literal["fund", "doctor", "icd10", "product"] = "fund",
    date_from: datetime = Query(...),
    date_to: datetime = Query(...),
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    repo = PrescriptionRepository(tenant_id=ctx.tenant_id, demo=ctx.demo)
    dim = {"fund": "doctors", "doctor": "doctors", "icd10": "icd10", "product": "products"}
    # reuse top() shape for fund/doctor/icd10/product groupings
    return await repo.top(dim=dim.get(group_by, "doctors"), limit=100,
                          date_from=date_from, date_to=date_to)


@router.get("/unexecuted")
async def unexecuted(
    limit: int = Query(50, ge=1, le=2000),
    date_from: datetime = Query(...),
    date_to: datetime = Query(...),
    open_only: bool = Query(False, description="μόνο συνταγές που μπορούν ακόμη να εκτελεστούν"),
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    """Concept doc §9 — ανεκτέλεστες δραστικές: μη-εκτελεσμένες γραμμές + χαμένη αξία."""
    repo = PrescriptionRepository(tenant_id=ctx.tenant_id, demo=ctx.demo)
    return await repo.unexecuted_substances(date_from=date_from, date_to=date_to, limit=limit,
                                            open_only=open_only)


# ── Εξαίρεση από τα στατιστικά ───────────────────────────────────────────────────────────────
class ExcludeIn(BaseModel):
    excluded: bool = True
    reason: str = ""


@router.post("/{external_id}/exclude")
async def exclude_from_stats(
    external_id: str, body: ExcludeIn,
    ctx: TenantContext = Depends(require("prescriptions:read", module="prescription_analytics")),
):
    """«Αυτή η εκτέλεση δεν μετράει στα στατιστικά μου.»

    Η ΗΔΥΚΑ καταχωρεί λάθη και δεν μπαίνει πάντα στη διαδικασία να τα ακυρώσει — ο ΕΟΠΥΥ τα
    βγάζει από τα δικά του κλεισίματα αλλά τα αφήνει στο κύκλωμα. Χωρίς αυτό, μία λάθος
    εγγραφή μπορεί να είναι το 94% του τζίρου ενός φαρμακείου (πραγματικό περιστατικό).

    ΔΕΝ αλλάζει κανένα ποσό — αλλάζει μόνο το ΑΝ μετρώνται· άρα είναι πάντα αναστρέψιμο.
    Η αιτιολογία είναι υποχρεωτική ώστε σε έξι μήνες να ξέρεις γιατί το έκανες.
    """
    from app.core.db import shared_db
    from app.services import stats_exclusion

    if body.excluded and not (body.reason or "").strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            detail={"error": "reason_required",
                                    "message": "Γράψε γιατί εξαιρείται — θα το χρειαστείς αργότερα."})
    n = await stats_exclusion.set_excluded(
        shared_db(), ctx.tenant_id, external_id,
        excluded=body.excluded, reason=body.reason, by=ctx.user_id)
    if not n:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail={"error": "not_found"})
    return {"ok": True, "excluded": body.excluded, "external_id": external_id}
