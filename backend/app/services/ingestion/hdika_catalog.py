"""ΗΔΥΚΑ medicine price catalog (Δελτίο Τιμών) — global, shared by all tenants.

masterdata/medicines (~14k items) carries the real retail / wholesale / reference
prices + participation + ATC + narcotic flag per medicine, keyed by `eofCode` — the
same code the prescription CDA puts on each <manufacturedMaterial>. We load it once
into the global `medicine_catalog` collection and look up per-medicine prices/cost
from there, which is what powers serious per-medicine profitability (retail−wholesale).
"""
from __future__ import annotations

from datetime import datetime, timezone

from pymongo import UpdateOne

from app.services.catalog_taxonomy import medicine_category
from app.services.ingestion.hdika_client import HdikaAuthError, _to_dict

_PAGE = 150


def _cents(v) -> int:
    try:
        return round(float(v) * 100)
    except (TypeError, ValueError):
        return 0


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _full_name(commercial, content) -> str:
    """Full pharmacist-facing name = brand + strength/content, e.g. 'DEPON 500MG/TAB' (the bare
    commercialName 'DEPON' can't distinguish 500 vs 1000 — content carries the differentiator)."""
    c = str(commercial or "").strip()
    ct = str(content or "").strip()
    return f"{c} {ct}".strip() if ct else c


def _substance_name(active_substances) -> str:
    """Pull the human substance name(s) out of the nested activeSubstances structure:
    {activeSubstance:{activeSubstance:{description: 'ATORVASTATIN…'}}} (dict or list)."""
    names: list[str] = []

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            desc = node.get("description")
            if desc and "activeSubstance" not in node:
                names.append(str(desc).strip())
            for k in ("activeSubstance", "activeSubstances"):
                if k in node:
                    walk(node[k])

    walk(active_substances)
    seen, out = set(), []
    for n in names:
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return ", ".join(out)


async def refresh_catalog(db, client) -> int:
    """Page masterdata/medicines → upsert into global `medicine_catalog` (keyed by eofCode).
    Logs every retail-price change vs the previous snapshot into `price_changes` (powers the
    price-change module). Returns the number of medicines loaded. Idempotent."""
    coll = db["medicine_catalog"]
    prev = {d["_id"]: d.get("retail_cents", 0) async for d in coll.find({}, {"retail_cents": 1})}
    now = datetime.now(tz=timezone.utc)
    page = 0
    total = 0
    changes = []
    while True:
        try:
            data = _to_dict(client._get_xml("/api/v1/masterdata/medicines", {"size": _PAGE, "page": page}))
        except HdikaAuthError:
            raise                      # λάθος/ληγμένος κωδικός → ο καλών ΠΑΥΕΙ το φαρμακείο (όχι σιωπηλό «0 φάρμακα»)
        except Exception:  # noqa: BLE001
            break
        rows = client._rows(data)
        ops = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            eof = str(r.get("eofCode") or "")
            if not eof:
                continue
            retail = _cents(r.get("retailPrice"))
            old = prev.get(eof)
            if old is not None and old != retail and retail > 0 and old > 0:
                changes.append(UpdateOne(
                    {"eofCode": eof, "changed_at": now},
                    {"$set": {"eofCode": eof, "name": r.get("commercialName"),
                              "barcode": r.get("barcode"), "atc": r.get("atcCode"),
                              "old_cents": old, "new_cents": retail,
                              "delta_cents": retail - old,
                              "direction": "up" if retail > old else "down",
                              "changed_at": now}}, upsert=True))
            ops.append(UpdateOne({"_id": eof}, {"$set": {
                "_id": eof, "eofCode": eof, "barcode": r.get("barcode"),
                "name": r.get("commercialName"),
                "full_name": _full_name(r.get("commercialName"), r.get("content")),
                "content": r.get("content"),
                "form_code": r.get("formCode"),
                "package_form": r.get("packageForm"),
                "retail_cents": retail,
                "wholesale_cents": _cents(r.get("wholesalePrice")),
                "reference_cents": _cents(r.get("referencePrice")),
                "participation": _num(r.get("participationPercentage")),
                "narcotic": str(r.get("drug", "")).lower() == "true",
                # αντιγριπικό εμβόλιο (ΗΔΥΚΑ MasterData isFluantiviral) → συνταγή = εμβολιασμός γρίπης
                "flu_vaccine": str(r.get("isFluantiviral", "")).lower() == "true",
                "high_cost": str(r.get("highCost", "")).lower() == "true",
                "requires_opinion": (str(r.get("highCost", "")).lower() == "true"
                                     or str(r.get("eopyyPreapproval", "")).lower() == "true"
                                     or str(r.get("onlyByProtocol", "")).lower() == "true"),
                "atc": r.get("atcCode"),
                "drug_category": r.get("drugCategoryId"),
                # Θεραπευτική κατηγορία e-shop (ATC→κατηγορία) — για το «προς πώληση» μενού φαρμάκων.
                "sale_category": medicine_category(r.get("atcCode")),
                # ── πεδία για τον έλεγχο κλεισίματος συνταγών (υπερδοσολογία + ειδικά φάρμακα) ──
                "overdose_message_type": (r.get("overdoseMessageType") or "").strip() or None,
                "val_overdose_thres": _num(r.get("valOverdoseThres")),
                "pieces_per_package": _num(r.get("piecesPerPackage")),
                "dose_per_package": _num(r.get("dosePerPackage")),
                "daily_dose": _num(r.get("dailyDose")),
                "dose_unit": r.get("doseUnit"),
                "desensitization_vaccine": str(r.get("desensitizationVaccine", "")).lower() == "true",
                "group_info": (r.get("groupInfo") or "").strip() or None,
                "is_antibiotic": str(r.get("isAntibiotic", "")).lower() == "true",
                "only_by_protocol": str(r.get("onlyByProtocol", "")).lower() == "true",
                # ── επίσημα μηνύματα ΗΔΥΚΑ + κατάσταση κυκλοφορίας/περιορισμοί (έλεγχος κλεισίματος) ──
                "info_popup": (r.get("infoPopUp") or "").strip() or None,
                "pharmacist_popup": (r.get("pharmacistPopUp") or "").strip() or None,
                "withdrawn": str(r.get("withdrawn", "")).lower() == "true",
                "in_circulation": str(r.get("inCirculation", "")).lower() == "true",
                "limited_execution": str(r.get("limitedExecution", "")).lower() == "true",
                "execution_unit": ((r.get("executionUnit") or {}).get("name")
                                   if isinstance(r.get("executionUnit"), dict) else None),
                "hospital_medicine": str(r.get("hospitalMedicine", "")).lower() == "true",
                "ifet": str(r.get("ifet", "")).lower() == "true",
                "is_heparin": str(r.get("isHeparin", "")).lower() == "true",
                "active_substances": r.get("activeSubstances"),
                "substance_name": _substance_name(r.get("activeSubstances")),
                "vendor_update_date": r.get("updateDate"),
                "updated_at": now,
            }}, upsert=True))
        if ops:
            await coll.bulk_write(ops, ordered=False)
            total += len(ops)
        if client._is_last(data, len(rows)):
            break
        page += 1
    if changes:
        await db["price_changes"].bulk_write(changes, ordered=False)
    await enrich_product_categories(db)
    return total


def categorize(atc, narcotic, high_cost, name: str = "") -> str:
    """ΗΔΥΚΑ medicine class: narcotic / vaccine (ATC J07) / allergen (ATC V01) / ΦΥΚ
    (high-cost) / normal. ATC code is the primary signal, with name fallbacks."""
    a = (atc or "").upper()
    n = (name or "").upper()
    if narcotic is True or str(narcotic).lower() == "true":
        return "narcotic"
    if a.startswith("J07") or "ΕΜΒΟΛΙ" in n or "VACCINE" in n:
        return "vaccine"
    if a.startswith("V01") or "ΑΛΛΕΡΓΙΟΓΟΝ" in n or "ALLERGEN" in n:
        return "allergen"
    if high_cost is True or str(high_cost).lower() == "true":
        return "fyk"
    return "normal"


async def enrich_product_categories(db) -> int:
    """Tag every product (all tenants — shared collection) with category/atc/substance
    from the catalog, keyed by eofCode (== product.barcode). Idempotent; run after each
    catalog refresh so new medicines get classified."""
    from pymongo import UpdateOne

    import re
    by_id: dict = {}
    by_bc: dict = {}
    async for d in db["medicine_catalog"].find(
            {}, {"atc": 1, "narcotic": 1, "high_cost": 1, "substance_name": 1,
                 "barcode": 1, "full_name": 1, "name": 1}):
        by_id[d["_id"]] = d                        # eofCode
        if d.get("barcode"):
            by_bc[d["barcode"]] = d                # full EAN-13
    ops = []
    async for p in db["products"].find({}, {"barcode": 1, "name": 1, "substance": 1}):  # tenant-ok: platform catalog enrichment (shared, tenant-agnostic)
        # product.barcode is inconsistent (sometimes eofCode, sometimes full EAN) → try both
        c = by_id.get(p.get("barcode")) or by_bc.get(p.get("barcode"))
        if not c:
            continue
        cls = categorize(c.get("atc"), c.get("narcotic"), c.get("high_cost"),
                         c.get("substance_name") or p.get("name"))
        set_fields = {"category": cls, "atc": c.get("atc"),
                      "substance": c.get("substance_name") or p.get("substance")}
        # Backfill the FULL drug name (brand + strength + pack) when the product carries a
        # brand-only name (no strength/digit) — so LOSEC 20 vs LOSEC 40 are never confused.
        cur = p.get("name") or ""
        full = c.get("full_name") or c.get("name")
        if full and not re.search(r"\d", cur) and re.search(r"\d", full):
            set_fields["name"] = full
        ops.append(UpdateOne({"_id": p["_id"]}, {"$set": set_fields}))
    if ops:
        await db["products"].bulk_write(ops, ordered=False)  # tenant-ok: enrichment writes by _id
    return len(ops)


async def refresh_icd10(db, client) -> int:
    """Page masterdata/icd10s → global `icd10_codes` (_id=code → Greek title). Powers
    ICD-10 names in the diagnosis analytics. Idempotent."""
    coll = db["icd10_codes"]
    page = 0
    total = 0
    while True:
        try:
            data = _to_dict(client._get_xml("/api/v1/masterdata/icd10s", {"size": _PAGE, "page": page}))
        except Exception:  # noqa: BLE001
            break
        rows = client._rows(data)
        ops = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            code = str(r.get("code") or "")
            if not code:
                continue
            ops.append(UpdateOne({"_id": code}, {"$set": {
                "_id": code, "title_el": r.get("title"),
                "description": r.get("description")}}, upsert=True))
        if ops:
            await coll.bulk_write(ops, ordered=False)
            total += len(ops)
        if client._is_last(data, len(rows)):
            break
        page += 1
    return total


#: Cache ανά διεργασία. Ο καθημερινός συγχρονισμός τρέχει ΣΥΧΝΑ και για ΚΑΘΕ φαρμακείο· χωρίς cache θα
#: διάβαζε ~14.000 φάρμακα κάθε φορά. Ο κατάλογος αλλάζει μία φορά τη μέρα (νυχτερινός συγχρονισμός),
#: οπότε 15΄ είναι αρκετά φρέσκο.
_CACHE: dict = {"at": 0.0, "data": None}
_TTL = 900


async def load_catalog_map(db) -> dict:
    """eofCode → {retail_cents, wholesale_cents, name, barcode, narcotic, atc} for fast
    in-memory lookups during ingestion.

    ⚠ ΚΑΘΕ άντληση ΗΔΥΚΑ πρέπει να το περνά στο `HdikaAdapter(creds, catalog=…)`. Χωρίς αυτό η
    συνταγή δεν «βρίσκει» το φάρμακο: barcode γίνεται ο σκέτος ΕΟΦ αντί για το EAN `280…` (→ ΔΕΥΤΕΡΟ
    προϊόν για το ίδιο φάρμακο), η χονδρική γίνεται ΕΚΤΙΜΗΣΗ και χάνεται η σήμανση «ναρκωτικό».
    Έτσι έτρεχε ο καθημερινός συγχρονισμός από 06/06/2026 έως 28/09/2026 (βλ. test_ingestion_catalog)."""
    import time
    if _CACHE["data"] is not None and time.monotonic() - _CACHE["at"] < _TTL:
        return _CACHE["data"]
    out: dict = {}
    cur = db["medicine_catalog"].find({}, {
        "eofCode": 1, "retail_cents": 1, "wholesale_cents": 1, "name": 1, "full_name": 1,
        "barcode": 1, "narcotic": 1, "atc": 1})
    async for d in cur:
        out[str(d["_id"])] = d
    if out:                        # άδειο (π.χ. πρόσκαιρη αποτυχία) → μην το «κλειδώσεις» για 15΄
        _CACHE.update(at=time.monotonic(), data=out)
    return out


# ── ΚΑΘΗΜΕΡΙΝΗ ΕΝΗΜΕΡΩΣΗ ΣΥΝΤΑΓΟΓΡΑΦΟΥΜΕΝΩΝ (απόφαση ιδιοκτήτη 20/10/2026) ───────────────────────────
# Ως τότε ο κατάλογος είχε ανανεωθεί ΜΙΑ φορά (26/06/2026) — κανείς δεν καλούσε το refresh_catalog.
# Κανόνας: συνταγογραφούμενα → τιμές ΜΟΝΟ από ΗΔΥΚΑ (κρατική διατίμηση)· ΜΗ.ΣΥ.ΦΑ./παραφάρμακα → Profarm.
_MIN_EXPECTED = 10_000      # ο κατάλογος έχει ~14.000· λιγότερα = μισή/αποτυχημένη λήψη, ΟΧΙ «επιτυχία»


async def apply_rx_prices(db) -> int:
    """Κρατική λιανική + χονδρική από τον κατάλογο ΗΔΥΚΑ σε ΚΑΘΕ αποθήκη, μόνο σε συνταγογραφούμενα
    (rx_medicine)· η τιμή τους δεν είναι επιλογή του φαρμακείου. Επιστρέφει πόσα είδη άλλαξαν."""
    prices = {d["barcode"]: (int(d.get("retail_cents") or 0), int(d.get("wholesale_cents") or 0))
              async for d in db["medicine_catalog"].find(
                  {"barcode": {"$nin": [None, ""]}}, {"barcode": 1, "retail_cents": 1, "wholesale_cents": 1})}
    now = datetime.now(tz=timezone.utc)
    changed = 0
    tids = await db["pharmacy_products"].distinct("tenant_id", {"type": "rx_medicine"})  # tenant-ok: όλες οι αποθήκες
    # ΜΟΝΟ ελληνικές: οι κρατικές τιμές της ΗΔΥΚΑ δεν ισχύουν στην Κύπρο (εκεί: PharmacyOne/ΟΑΥ)
    cy = {t["_id"] async for t in db["tenants"].find({"country": "CY"}, {"_id": 1})}
    tids = [t for t in tids if t not in cy]
    from app.repositories.pharmacy_catalog import is_erp
    for tid in tids:
        ops: list[tuple] = []
        async for p in db["pharmacy_products"].find(
                {"tenant_id": tid, "type": "rx_medicine"},
                {"barcode": 1, "price_cents": 1, "wholesale_cents": 1, "erp_mtrl": 1, "erp_source": 1,
                 "hdika_price_cents": 1}):
            retail, wholesale = prices.get(p.get("barcode"), (0, 0))
            if retail <= 0:
                continue
            if is_erp(p):
                # ΜΙΑ ΠΗΓΗ ΑΛΗΘΕΙΑΣ: την τιμή την ορίζει το εμπορικό πρόγραμμα. Δεν τη διορθώνουμε· κρατάμε την
                # κρατική όταν διαφέρει (`hdika_price_cents`), ώστε η Αποθήκη να δείξει «το ERP έχει άλλη τιμή».
                want = retail if p.get("price_cents") != retail else None
                if p.get("hdika_price_cents") != want:
                    ops.append((p["_id"], {"hdika_price_cents": want, "hdika_price_at": now}))
                continue
            upd = {}
            if p.get("price_cents") != retail:
                upd["price_cents"] = retail
            if wholesale > 0 and p.get("wholesale_cents") != wholesale:
                upd["wholesale_cents"] = wholesale
            if upd:
                upd.update({"updated_at": now, "hdika_price_at": now})
                ops.append((p["_id"], upd))
        for _id, upd in ops:   # λίγες αλλαγές τη μέρα· ένα-ένα (τη νύχτα, χωρίς βιασύνη)
            await db["pharmacy_products"].update_one({"tenant_id": tid, "_id": _id}, {"$set": upd})
        changed += len(ops)
    return changed


async def record_catalog_health(db, *, ok: bool, total: int = 0, changed: int = 0,
                                error: str | None = None, source_tenant: str | None = None) -> None:
    """Κατάσταση καθημερινής ενημέρωσης (platform_settings/hdika_catalog_health) → μπάρα adminpanel."""
    now = datetime.now(tz=timezone.utc)
    if ok:
        await db["platform_settings"].update_one({"_id": "hdika_catalog_health"}, {
            "$set": {"ok": True, "last_ok_at": now, "total": total, "changed": changed,
                     "source_tenant": source_tenant},
            "$unset": {"error": "", "failing_since": ""}}, upsert=True)
        return
    cur = await db["platform_settings"].find_one({"_id": "hdika_catalog_health"}) or {}
    since = cur.get("failing_since") if cur.get("ok") is False and cur.get("failing_since") else now
    await db["platform_settings"].update_one({"_id": "hdika_catalog_health"}, {"$set": {
        "ok": False, "error": (error or "άγνωστο σφάλμα")[:300], "failing_since": since,
        "last_failure_at": now}}, upsert=True)
