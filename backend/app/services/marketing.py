"""Στοχευμένη Προώθηση (Marketing) — ανεξάρτητο εμπορικό κύκλωμα του φαρμακείου.

Καρδιά: ένα dashboard με (α) ΑΠΟΔΟΤΙΚΟΤΗΤΑ (τι έστειλες, σε πόσους, ανά κανάλι) και (β) ΠΡΟΤΑΣΕΙΣ
ΕΝΕΡΓΕΙΩΝ — έτοιμες στοχευμένες καμπάνιες ανά θεραπευτική κατηγορία / segment, με ένα κλικ.

Πατάει σε υπάρχοντα: Patient Intelligence (θεραπευτικές κατηγορίες/winback/risk), comms (campaigns +
consent + wallet), push_service (δωρεάν κανάλι), future_prescriptions (επερχόμενες επαναλήψεις).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.db import shared_db

# Θεραπευτικές κατηγορίες ανά ATC prefix (επεκτεταμένες σε σχέση με το Patient Intelligence).
THERAPY_CATEGORIES = [
    {"key": "diabetes", "label": "Διαβήτης", "atc": ["A10"], "icon": "🩸",
     "offer": "ταινίες μέτρησης, βελόνες, συμπληρώματα"},
    {"key": "hypertension", "label": "Υπέρταση", "atc": ["C03", "C07", "C08", "C09"], "icon": "❤️",
     "offer": "πιεσόμετρο, έλεγχος πίεσης, ω-3"},
    {"key": "cardio", "label": "Καρδιολογικά", "atc": ["C01", "B01"], "icon": "🫀",
     "offer": "συνέπεια αγωγής, ω-3, έλεγχος"},
    {"key": "cholesterol", "label": "Χοληστερίνη", "atc": ["C10"], "icon": "🧈",
     "offer": "ω-3, διατροφικά, έλεγχος λιπιδίων"},
    {"key": "thyroid", "label": "Θυρεοειδής", "atc": ["H03"], "icon": "🦋",
     "offer": "σελήνιο, έλεγχος, συνέπεια"},
    {"key": "respiratory", "label": "Αναπνευστικά", "atc": ["R03"], "icon": "🫁",
     "offer": "spacer, αντιγριπικά, βιταμίνες"},
    {"key": "allergy", "label": "Αλλεργίες", "atc": ["R06", "R01"], "icon": "🤧",
     "offer": "αντιισταμινικά, ρινικά sprays (εποχικά)"},
    {"key": "psych", "label": "Νευρο/Ψυχ.", "atc": ["N05", "N06"], "icon": "🧠",
     "offer": "συνέπεια, ύπνος, μαγνήσιο"},
    {"key": "osteo", "label": "Οστεοπόρωση", "atc": ["M05"], "icon": "🦴",
     "offer": "ασβέστιο, βιταμίνη D"},
    {"key": "gastro", "label": "Γαστρεντερικά", "atc": ["A02", "A03"], "icon": "🩹",
     "offer": "προβιοτικά, διατροφικές οδηγίες"},
]
THERAPY_ATC = {c["key"]: c["atc"] for c in THERAPY_CATEGORIES}


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


_TB_CACHE: dict[str, tuple[float, dict]] = {}
_TB_TTL = 300.0   # 5′: αρκετό για πλοήγηση Segments ↔ Προώθηση ↔ καμπάνια· ο συγχρονισμός είναι ανά 15′+
_TB_SHARED_TTL = 900   # 15′ στο Redis — ο συγχρονισμός ΗΔΥΚΑ είναι ανά 15′+


async def therapy_breakdown(tenant_id: str) -> dict[str, dict]:
    """Δύο επίπεδα αποθήκευσης (08/12/2026): μνήμη διεργασίας 5′ + ΚΟΙΝΟ Redis 15′.

    Η μνήμη ανά διεργασία μόνη της δεν έφτανε: 3 servers × N διεργασίες, ο LB μοιράζει τα αιτήματα →
    σχεδόν πάντα αστοχία. Μετρημένο στην παραγωγή: 69 πλήρεις υπολογισμοί σε μία μέρα, 14″ μέσος
    όρος, έως 50″ (σάρωση 431 χιλ. ειδών + $lookup). Τώρα ο υπολογισμός γίνεται μία φορά ανά 15′ για
    όλους. Redis κάτω → υπολογισμός όπως πριν (fail open)."""
    import time

    from app.core import shared_cache
    hit = _TB_CACHE.get(tenant_id)
    if hit and time.monotonic() - hit[0] < _TB_TTL:
        return hit[1]
    k = shared_cache.key(tenant_id, "therapy_breakdown", 1)
    raw = await shared_cache.get(k)
    if raw is None:
        res = await _therapy_breakdown(tenant_id)
        await shared_cache.put(k, {c: {"patients": sorted(map(str, v["patients"])), "value": v["value"]}
                                   for c, v in res.items()}, _TB_SHARED_TTL)
    else:
        res = {c: {"patients": set(v.get("patients") or []), "value": int(v.get("value") or 0)}
               for c, v in raw.items()}
    _TB_CACHE[tenant_id] = (time.monotonic(), res)
    return res


async def _therapy_breakdown(tenant_id: str) -> dict[str, dict]:
    """ΕΝΑΣ υπολογισμός θεραπευτικών κατηγοριών για Segments, Στοχευμένη Προώθηση ΚΑΙ κοινό καμπάνιας:
    {κατηγορία → {"patients": set(patient_ref), "value": λεπτά}}.

    - Ασθενής ανήκει σε κατηγορία αν του ΔΟΘΗΚΕ φάρμακό της (`executed_qty > 0`), σε εκτέλεση που
      μετρά στα στατιστικά. Θανόντες εκτός.
    - Αξία = λιανική × τεμάχια των φαρμάκων ΤΗΣ κατηγορίας, ΜΙΑ φορά ανά συνταγή (η ΗΔΥΚΑ δίνει
      μία συνταγή ως πολλές εγγραφές `barcode:N`, καθεμία με όλα τα είδη).

    Πριν (έως 30/09/2026): 7 πλήρεις σαρώσεις όλου του ιστορικού (εκτελέσεις × είδη × προϊόντα), μία
    ανά κατηγορία — 11″ έως 21″+ ανά φαρμακείο — και η αξία ήταν ΟΛΟ το ποσό κάθε συνταγής που είχε
    ένα φάρμακο της κατηγορίας (και μετρούσε σε κάθε κατηγορία της συνταγής, ×N εγγραφές)."""
    from app.services.stats_exclusion import COUNTABLE_EXEC
    db = shared_db()
    cat_of: dict = {}
    async for p in db["products"].find(
            {"tenant_id": tenant_id, "atc": {"$nin": [None, ""]}}, {"atc": 1}):
        a = str(p.get("atc") or "").upper()
        for c in THERAPY_CATEGORIES:
            if any(a.startswith(x) for x in c["atc"]):
                cat_of[p["_id"]] = c["key"]
                break
    out: dict[str, dict] = {c["key"]: {"patients": set(), "value": 0} for c in THERAPY_CATEGORIES}
    if not cat_of:
        return out
    rows = await db["prescription_items"].aggregate([
        {"$match": {"tenant_id": tenant_id, "product_id": {"$in": list(cat_of)},
                    "executed_qty": {"$gt": 0}, "cancelled": {"$ne": True}}},
        {"$project": {"execution_id": 1, "product_id": 1, "executed_qty": 1, "retail_price": 1}},
        {"$lookup": {"from": "prescription_executions", "localField": "execution_id",
                     "foreignField": "_id", "as": "e",
                     "pipeline": [{"$match": COUNTABLE_EXEC},
                                  {"$project": {"external_id": 1, "patient_ref": 1}}]}},
        {"$unwind": "$e"},
        {"$group": {"_id": {"rx": {"$arrayElemAt": [{"$split": ["$e.external_id", ":"]}, 0]},
                            "p": "$product_id"},
                    "pt": {"$first": "$e.patient_ref"}, "qty": {"$max": "$executed_qty"},
                    "price": {"$max": {"$ifNull": ["$retail_price", 0]}}}},
        {"$group": {"_id": {"p": "$_id.p", "pt": "$pt"},
                    "v": {"$sum": {"$multiply": ["$qty", "$price"]}}}},
    ], allowDiskUse=True).to_list(length=None)
    dead = set(await db["patients_anonymized"].distinct(
        "_id", {"tenant_id": tenant_id, "deceased": True}))
    for r in rows:
        pt = r["_id"].get("pt")
        key = cat_of.get(r["_id"].get("p"))
        if not pt or not key or pt in dead:
            continue
        out[key]["patients"].add(pt)
        out[key]["value"] += int(r.get("v") or 0)
    return out


async def category_sizes(tenant_id: str) -> list[dict]:
    """Πλήθος & αξία ασθενών ανά θεραπευτική κατηγορία — από τον ΚΟΙΝΟ `therapy_breakdown`."""
    db = shared_db()
    br = await therapy_breakdown(tenant_id)
    # Προσεγγίσιμοι = ασθενείς με συγκατάθεση επικοινωνίας + τουλάχιστον ένα κανάλι (email ή κινητό).
    consented = set(await db["patient_contacts"].distinct("_id", {
        "tenant_id": tenant_id, "marketing_consent": True,
        "$or": [{"email": {"$nin": [None, ""]}}, {"mobile": {"$nin": [None, ""]}}]}))
    res = [{"key": c["key"], "label": c["label"], "icon": c["icon"], "offer": c["offer"],
            "patients": len(br[c["key"]]["patients"]),
            "reachable": len(br[c["key"]]["patients"] & consented),
            "value": round(br[c["key"]]["value"])} for c in THERAPY_CATEGORIES]
    res.sort(key=lambda x: x["patients"], reverse=True)
    return res


async def _campaign_performance(tenant_id: str, days: int = 30) -> dict:
    db = shared_db()
    cutoff = _now() - timedelta(days=days)
    rows = await db["comms_campaigns"].aggregate([
        {"$match": {"tenant_id": tenant_id, "created_at": {"$gte": cutoff}}},
        {"$group": {"_id": "$channel", "campaigns": {"$sum": 1},
                    "recipients": {"$sum": "$recipients"}, "sent": {"$sum": "$sent"},
                    "failed": {"$sum": "$failed"}}},
    ]).to_list(length=None)
    by_channel = {r["_id"]: {"campaigns": r["campaigns"], "recipients": r["recipients"],
                             "sent": r["sent"], "failed": r["failed"]} for r in rows}
    tot = {"campaigns": sum(r["campaigns"] for r in rows), "recipients": sum(r["recipients"] for r in rows),
           "sent": sum(r["sent"] for r in rows), "failed": sum(r["failed"] for r in rows)}
    return {"days": days, "total": tot, "by_channel": by_channel}


async def dashboard(tenant_id: str, *, demo: bool = False) -> dict:
    """Το βασικό dashboard του κυκλώματος: αποδοτικότητα + προτάσεις στοχευμένων ενεργειών."""
    from app.repositories.patient_intelligence import PatientIntelligenceRepository
    db = shared_db()
    pi = PatientIntelligenceRepository(tenant_id=tenant_id, demo=demo)

    perf = await _campaign_performance(tenant_id)
    cats = await category_sizes(tenant_id)

    # winback (ανενεργοί) + at-risk (συμμόρφωση) + upcoming (επερχόμενη επανάληψη) — για προτάσεις
    async def _safe(coro, default):
        try:
            return await coro
        except Exception:  # noqa: BLE001
            return default
    from app.services.comms import segment_patient_ids
    risk = await _safe(pi.risk(), {})
    risk_n = len(risk.get("items", []) or []) if isinstance(risk, dict) else 0
    deceased_ids = set(await db["patients_anonymized"].distinct(
        "_id", {"tenant_id": tenant_id, "deceased": True}))
    # Win-back = ΑΚΡΙΒΩΣ το κοινό που θα πάρει η καμπάνια της κάρτας (segment «inactive», 180 ημ.).
    # Πριν: `pi.winback()` επιστρέφει `buckets`, όχι `items` → πάντα 0 και η κάρτα δεν φαινόταν ποτέ.
    wb_ids = (await _safe(segment_patient_ids(tenant_id, "inactive", "180"), set()) or set()) - deceased_ids
    winback_n = len(wb_ids)
    horizon = _now() + timedelta(days=30)
    upcoming_refs = await db["future_prescriptions"].distinct(
        "patient_ref", {"tenant_id": tenant_id, "status": "pending",
                        "expected_open_date": {"$gte": _now(), "$lt": horizon}})
    # Θανόντες εκτός της κάρτας «υπενθύμιση επανάληψης» — δεν στοχεύουμε νεκρούς.
    upcoming_ids = {r for r in upcoming_refs if r not in deceased_ids}
    upcoming_n = len(upcoming_ids)

    async def _reach(ids: set) -> int:
        """Σε πόσους ΦΤΑΝΕΙ πραγματικά: συγκατάθεση + email ή κινητό + δεν ζήτησαν να σταματήσουν.
        Η κάρτα έλεγε «1.244 ασθενείς» όταν το μήνυμα θα έφτανε σε 2 — ο φαρμακοποιός πρέπει να
        βλέπει και τα δύο νούμερα πριν πατήσει «στείλε»."""
        if not ids:
            return 0
        return await db["patient_contacts"].count_documents({
            "tenant_id": tenant_id, "_id": {"$in": list(ids)}, "marketing_consent": True,
            "unsubscribed_at": None,
            "$or": [{"email": {"$nin": [None, ""]}}, {"mobile": {"$nin": [None, ""]}}]})

    # ── ΠΡΟΤΑΣΕΙΣ ΕΝΕΡΓΕΙΩΝ (action cards) — κάθε μία ανοίγει καμπάνια με προ-επιλεγμένο κοινό ──
    cards: list[dict] = []
    if upcoming_n:
        cards.append({"id": "refill", "icon": "⏰", "urgency": "high",
                      "title": f"{upcoming_n} ασθενείς με επερχόμενη επανάληψη",
                      "why": "Θύμισέ τους πριν τους τελειώσει η αγωγή — καλύτερη συμμόρφωση & σίγουρη πώληση.",
                      "count": upcoming_n, "reachable": await _reach(upcoming_ids),
                      "cta": "Υπενθύμιση επανάληψης",
                      "segment": "upcoming", "value": "30"})
    for c in cats[:4]:
        if c["patients"] >= 3:
            seg = (await _safe(segment_patient_ids(tenant_id, "therapy", c["key"]), set()) or set())
            cards.append({"id": f"cat:{c['key']}", "icon": c["icon"], "urgency": "medium",
                          "title": f"{c['patients']} ασθενείς — {c['label']}",
                          "why": f"Στοχευμένη προσφορά: {c['offer']}.",
                          "count": c["patients"], "reachable": await _reach(seg - deceased_ids),
                          "cta": "Στοχευμένη προσφορά",
                          "segment": "therapy", "value": c["key"]})
    if winback_n:
        cards.append({"id": "winback", "icon": "🔄", "urgency": "medium",
                      "title": f"{winback_n} ανενεργοί πελάτες",
                      "why": "Δεν έχουν εκτελέσει τίποτα εδώ τους τελευταίους 6 μήνες — φέρ' τους πίσω με μια προσφορά win-back.",
                      "count": winback_n, "reachable": await _reach(wb_ids),
                      "cta": "Καμπάνια win-back",
                      "segment": "inactive", "value": "180"})
    # Push ΤΟΥ ΦΑΡΜΑΚΕΙΟΥ: λογαριασμοί πύλης συνδεδεμένοι μαζί του που έχουν ενεργό push.
    # Πριν μετρούσε τις συσκευές ΟΛΗΣ της πλατφόρμας (ίδιος αριθμός σε κάθε φαρμακείο).
    acc_ids = await db["patient_links"].distinct("account_id", {"tenant_id": tenant_id})
    push_reach = len(await db["patient_push_subs"].distinct(
        "account_id", {"account_id": {"$in": acc_ids}})) if acc_ids else 0

    return {
        "performance": perf,
        "categories": cats,
        "suggestions": cards,
        "campaigns": await campaigns_with_roi(tenant_id),
        "totals": {"upcoming": upcoming_n, "winback": winback_n, "at_risk": risk_n,
                   "push_reach": int(push_reach)},
        "generated_at": _now().isoformat(),
    }


# ── Κουπόνια ανά καμπάνια + μέτρηση απόδοσης (κλείσιμο κύκλου: στάλθηκε → εξαργυρώθηκε → αξία) ──────
import secrets  # noqa: E402


def _gen_code() -> str:
    return "RX" + secrets.token_hex(3).upper()   # π.χ. RX3F9A1C


def _reward_fields(*, reward_type: str, discount_type: str, discount_value: int,
                   service_id: str | None, service_name: str | None, service_free: bool) -> dict:
    """Πεδία «ανταμοιβής» κουπονιού: είτε ΕΚΠΤΩΣΗ σε € (pct/fixed) είτε ΥΠΗΡΕΣΙΑ (δωρεάν ή εκπτωτική)."""
    if reward_type == "service" and (service_id or service_name):
        return {
            "reward_type": "service",
            "service_id": str(service_id) if service_id else None,
            "service_name": (service_name or "").strip()[:120] or None,
            "service_free": bool(service_free),
            # για εκπτωτική υπηρεσία κρατάμε το % στο discount_value (pct)
            "discount_type": "pct",
            "discount_value": 0 if service_free else max(0, int(discount_value)),
        }
    return {
        "reward_type": "discount",
        "discount_type": "fixed" if discount_type == "fixed" else "pct",
        "discount_value": max(0, int(discount_value)),
    }


async def _fresh_code(db) -> str:
    code = _gen_code()
    for _ in range(5):                                   # σπάνιο collision → ξαναδοκίμασε
        if not await db["campaign_coupons"].find_one({"_id": code}):
            break
        code = _gen_code()
    return code


async def create_coupon(tenant_id: str, *, campaign_id: str, discount_type: str = "pct",
                        discount_value: int = 0, valid_days: int = 30, max_redemptions: int = 0,
                        reward_type: str = "discount", service_id: str | None = None,
                        service_name: str | None = None, service_free: bool = False) -> dict:
    """Κουπόνι συνδεδεμένο με καμπάνια. Ανταμοιβή: έκπτωση (pct/fixed cents) Ή υπηρεσία (δωρεάν/εκπτωτική)."""
    db = shared_db()
    code = await _fresh_code(db)
    doc = {
        "_id": code, "tenant_id": tenant_id, "campaign_id": campaign_id,
        **_reward_fields(reward_type=reward_type, discount_type=discount_type, discount_value=discount_value,
                         service_id=service_id, service_name=service_name, service_free=service_free),
        "valid_until": _now() + timedelta(days=max(1, int(valid_days))),
        "max_redemptions": max(0, int(max_redemptions)),
        "redemptions": 0, "redeemed_value_cents": 0, "status": "active", "created_at": _now(),
    }
    await db["campaign_coupons"].insert_one(doc)
    return {"code": code, "discount_type": doc["discount_type"], "discount_value": doc["discount_value"],
            "valid_until": doc["valid_until"].isoformat()}


async def redeem_coupon(tenant_id: str, code: str, *, amount_cents: int = 0, by: str | None = None) -> dict:
    """Εξαργύρωση στο ταμείο (ή e-shop): επιβεβαιώνει ισχύ, αυξάνει μετρητές, καταγράφει το event & αξία."""
    db = shared_db()
    code = (code or "").strip().upper()
    c = await db["campaign_coupons"].find_one({"_id": code, "tenant_id": tenant_id})
    if not c:
        return {"ok": False, "error": "not_found"}
    if c.get("status") != "active":
        return {"ok": False, "error": "inactive"}
    if c.get("valid_until") and c["valid_until"] < _now():
        return {"ok": False, "error": "expired"}
    if c.get("max_redemptions") and c.get("redemptions", 0) >= c["max_redemptions"]:
        return {"ok": False, "error": "max_reached"}
    # υπολογισμός έκπτωσης (ενημερωτικά για το ταμείο)
    amt = max(0, int(amount_cents or 0))
    disc = round(amt * c["discount_value"] / 100) if c["discount_type"] == "pct" else min(amt, c["discount_value"])
    upd = await db["campaign_coupons"].find_one_and_update(
        {"_id": code, "tenant_id": tenant_id,
         **({"redemptions": {"$lt": c["max_redemptions"]}} if c.get("max_redemptions") else {})},
        {"$inc": {"redemptions": 1, "redeemed_value_cents": amt}, "$set": {"updated_at": _now()}})
    if not upd:
        return {"ok": False, "error": "max_reached"}
    await db["coupon_redemptions"].insert_one({
        "code": code, "tenant_id": tenant_id, "campaign_id": c.get("campaign_id"),
        "amount_cents": amt, "discount_cents": disc, "by": by, "at": _now()})
    return {"ok": True, "code": code, "discount_type": c["discount_type"],
            "discount_value": c["discount_value"], "discount_cents": disc, "amount_cents": amt}


# ── Διαχείριση κουπονιών (κεντρική λίστα μέσα στην Προώθηση) ──────────────────────────────────
def _coupon_status(c: dict) -> str:
    """Πραγματική κατάσταση: inactive (χειροκίνητα) / expired (λήξη) / exhausted (όριο) / active."""
    if c.get("status") != "active":
        return "inactive"
    if c.get("valid_until") and c["valid_until"] < _now():
        return "expired"
    if c.get("max_redemptions") and c.get("redemptions", 0) >= c["max_redemptions"]:
        return "exhausted"
    return "active"


def _iso(d):
    return d.isoformat() if d else None


async def list_coupons(tenant_id: str, limit: int = 300) -> list[dict]:
    """Όλα τα κουπόνια του φαρμακείου (νεότερα πρώτα) + κατάσταση + στοιχεία καμπάνιας."""
    from bson import ObjectId
    db = shared_db()
    rows = await db["campaign_coupons"].find({"tenant_id": tenant_id}) \
        .sort("created_at", -1).limit(limit).to_list(length=limit)
    oids = []
    for c in rows:
        try:
            if c.get("campaign_id"):
                oids.append(ObjectId(str(c["campaign_id"])))
        except Exception:  # noqa: BLE001
            pass
    camps: dict = {}
    if oids:
        async for cm in db["comms_campaigns"].find({"_id": {"$in": oids}}):
            camps[str(cm["_id"])] = {"channel": cm.get("channel"), "segment": cm.get("segment"),
                                     "recipients": cm.get("recipients", 0)}
    out = []
    for c in rows:
        cm = camps.get(str(c.get("campaign_id"))) or {}
        out.append({
            "code": c["_id"], "reward_type": c.get("reward_type", "discount"),
            "discount_type": c.get("discount_type"), "discount_value": c.get("discount_value", 0),
            "service_name": c.get("service_name"), "service_free": bool(c.get("service_free")),
            "valid_until": _iso(c.get("valid_until")), "created_at": _iso(c.get("created_at")),
            "max_redemptions": c.get("max_redemptions", 0), "redemptions": c.get("redemptions", 0),
            "redeemed_value_cents": c.get("redeemed_value_cents", 0),
            "status": _coupon_status(c), "standalone": bool(c.get("standalone")),
            "note": c.get("note"), "channel": cm.get("channel"), "segment": cm.get("segment"),
            "recipients": cm.get("recipients"),
        })
    return out


async def set_coupon_status(tenant_id: str, code: str, active: bool) -> dict:
    """Χειροκίνητη ενεργοποίηση/απενεργοποίηση κουπονιού."""
    code = (code or "").strip().upper()
    r = await shared_db()["campaign_coupons"].update_one(
        {"_id": code, "tenant_id": tenant_id},
        {"$set": {"status": "active" if active else "inactive", "updated_at": _now()}})
    return {"ok": r.matched_count > 0, "code": code, "active": bool(active)}


async def create_standalone_coupon(tenant_id: str, *, discount_type: str = "pct", discount_value: int = 0,
                                   valid_days: int = 30, max_redemptions: int = 0, note: str | None = None,
                                   reward_type: str = "discount", service_id: str | None = None,
                                   service_name: str | None = None, service_free: bool = False) -> dict:
    """Αυτόνομο κουπόνι (χωρίς αποστολή μηνύματος) — π.χ. για βιτρίνα/έντυπο. Έκπτωση Ή υπηρεσία."""
    db = shared_db()
    code = await _fresh_code(db)
    doc = {
        "_id": code, "tenant_id": tenant_id, "campaign_id": None, "standalone": True,
        "note": (note or "").strip()[:120] or None,
        **_reward_fields(reward_type=reward_type, discount_type=discount_type, discount_value=discount_value,
                         service_id=service_id, service_name=service_name, service_free=service_free),
        "valid_until": _now() + timedelta(days=max(1, int(valid_days))),
        "max_redemptions": max(0, int(max_redemptions)),
        "redemptions": 0, "redeemed_value_cents": 0, "status": "active", "created_at": _now(),
    }
    await db["campaign_coupons"].insert_one(doc)
    return {"code": code, "valid_until": doc["valid_until"].isoformat()}


async def campaigns_with_roi(tenant_id: str, days: int = 90, limit: int = 60) -> list[dict]:
    """Λίστα καμπανιών με απόδοση: στάλθηκε → εξαργυρώθηκε → αξία (conversion %). Join με τα κουπόνια."""
    db = shared_db()
    cutoff = _now() - timedelta(days=days)
    rows = [c async for c in db["campaign_coupons"].find({"tenant_id": tenant_id})]
    coupons = {c["campaign_id"]: c for c in rows}
    by_code = {c["_id"]: c for c in rows}           # και με τον κωδικό της καμπάνιας (ανθεκτικό)
    out = []
    async for c in db["comms_campaigns"].find(
            {"tenant_id": tenant_id, "created_at": {"$gte": cutoff}}).sort("created_at", -1).limit(limit):
        cid = str(c["_id"])
        cp = coupons.get(cid) or by_code.get(c.get("coupon_code"))
        sent = int(c.get("sent", 0) or 0)
        red = int(cp.get("redemptions", 0)) if cp else 0
        out.append({
            "id": cid, "channel": c.get("channel"), "subject": c.get("subject"),
            "recipients": int(c.get("recipients", 0) or 0), "sent": sent,
            "created_at": c.get("created_at").isoformat() if c.get("created_at") else None,
            "coupon": cp["_id"] if cp else None,
            "redemptions": red,
            "redeemed_value_cents": int(cp.get("redeemed_value_cents", 0)) if cp else 0,
            "conversion_pct": round(red / sent * 100, 1) if sent else 0.0,
        })
    return out


# ── Ρυθμίσεις κυκλώματος (anti-fatigue frequency cap) ─────────────────────────
async def get_settings(tenant_id: str) -> dict:
    t = await shared_db()["tenants"].find_one({"_id": tenant_id}, {"marketing_frequency_cap": 1})
    return {"frequency_cap": int((t or {}).get("marketing_frequency_cap") or 0)}


async def set_settings(tenant_id: str, *, frequency_cap: int) -> dict:
    cap = max(0, min(int(frequency_cap), 60))
    await shared_db()["tenants"].update_one(
        {"_id": tenant_id}, {"$set": {"marketing_frequency_cap": cap, "updated_at": _now()}})
    return {"ok": True, "frequency_cap": cap}
