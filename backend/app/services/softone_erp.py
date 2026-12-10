"""Ελληνικό φαρμακείο ↔ SoftOne ERP του φαρμακείου (μόνο ανάγνωση: είδη + απόθεμα).

ΔΕΝ είναι το `softone_service.py` — εκείνο είναι το ΔΙΚΟ ΜΑΣ SoftOne (τιμολόγηση συνδρομών/myDATA).
Εδώ κάθε φαρμακείο (ή ομάδα φαρμακείων) έχει τη ΔΙΚΗ του εγκατάσταση `https://<domain>.oncloud.gr`,
με custom JS `RxVision/get_params|get_items|get_stocks` (προδιαγραφή «RxVision ↔ SoftOne ERP API»,
10/12/2026). Τίποτα δεν γράφεται ποτέ στο ERP.

ΔΟΜΗ
- `erp_connections` (πλατφόρμα, χωρίς tenant_id): μία εγκατάσταση ERP = domain + στοιχεία εισόδου
  (ίδια για όλα τα φαρμακεία της). Ο κωδικός κρυπτογραφείται (Κλειδί Μυστικών), δεν επιστρέφεται ποτέ.
- `tenants.softone_erp`: ποια σύνδεση + εταιρεία/υποκατάστημα/αποθήκη διάλεξε ο admin για το
  φαρμακείο, και η κατάσταση των συγχρονισμών (`items_last_sync`/`stocks_last_sync` = ώρα του ERP).

ΚΥΡΙΟΤΗΤΑ (απόφαση ιδιοκτήτη 10/12/2026): για όσα είδη έρχονται από το ERP (`erp_mtrl`), το ERP είναι
η ΜΟΝΗ πηγή για `ERP_OWNED` (όνομα, τιμές, ΦΠΑ, απόθεμα, ενεργό). Το κλείδωμα αυτών των πεδίων ζει
στο `PharmacyCatalogRepository` (ΕΝΑ σημείο) και στο `catalog_sync` (η νυχτερινή ενημέρωση δεν τα
πατά). Φωτογραφίες, περιγραφές, e-shop, εκπτώσεις, κατηγορίες μένουν του φαρμακοποιού.

ΚΑΝΟΝΕΣ ΤΟΥ API: μία σελίδα τη φορά ανά ERP (ποτέ παράλληλα — κλειδαριά ανά σύνδεση)· `last_sync`
= `server_time` της ΠΡΩΤΗΣ σελίδας, αποθηκεύεται μόνο αν τελείωσαν ΟΛΕΣ οι σελίδες· upsert με `id`·
ανενεργά → `active=False`, ποτέ διαγραφή· πλήρες απόθεμα μία φορά τη νύχτα (διαγραμμένα παραστατικά
δεν φαίνονται με timestamp)· σφάλμα συνεδρίας → νέα είσοδος + ΜΙΑ επανάληψη.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.core.db import shared_db

log = logging.getLogger(__name__)

CONNS = "erp_connections"
STATE = "softone_erp"            # υπο-έγγραφο στο tenants
PAGE = 1000                      # μέγιστο του API
TIMEOUT = 90
LOCK_TTL = 1800                  # κλειδαριά ανά σύνδεση ERP (μία δουλειά τη φορά)
_DOMAIN_RX = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
ORIGIN = "softone"

#: Πεδία που, για είδος από το ERP, ανήκουν ΜΟΝΟ στο ERP (κανείς άλλος δεν τα γράφει).
ERP_OWNED = frozenset({"name", "price_cents", "wholesale_cents", "vat_rate", "price_includes_vat",
                       "stock_qty", "active", "barcodes"})

# Μηνύματα σφάλματος του ERP → κωδικός για την οθόνη (σειρά: πρώτο ταίρισμα κερδίζει).
_SESSION_WORDS = ("login", "session", "clientid", "client id", "authenticate", "logged")
_ERR_RULES = (("company", "setup_company"), ("whouse", "setup_whouse"), ("timestamp", "bad_timestamp"))


class ErpError(Exception):
    """`code`: login · setup_company · setup_whouse · bad_timestamp · erp · network · server ·
    not_configured · not_linked · busy."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail[:300]


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


# ── συνδέσεις ERP (πλατφόρμα) ─────────────────────────────────────────────────────────────────
def valid_domain(v: str) -> bool:
    return bool(_DOMAIN_RX.match((v or "").strip().lower()))


def base_url(domain: str) -> str:
    """Το host χτίζεται ΜΟΝΟ από επικυρωμένο υποτομέα του oncloud.gr — ποτέ ελεύθερο URL (SSRF)."""
    d = (domain or "").strip().lower()
    if not valid_domain(d):
        raise ErpError("not_configured", "bad domain")
    return f"https://{d}.oncloud.gr/s1services"


def public(conn: dict | None) -> dict | None:
    """Ό,τι επιστρέφεται στην οθόνη: ΠΟΤΕ ο κωδικός."""
    if not conn:
        return None
    return {"id": conn["_id"], "name": conn.get("name"), "domain": conn.get("domain"),
            "username": conn.get("username"), "app_id": conn.get("app_id"), "refid": conn.get("refid"),
            "setup_company": conn.get("setup_company"), "setup_branch": conn.get("setup_branch"),
            "has_password": bool(conn.get("password")), "updated_at": conn.get("updated_at")}


async def list_connections() -> list[dict]:
    db = shared_db()
    out = []
    async for c in db[CONNS].find({}).sort("name", 1):
        p = public(c)
        p["tenants"] = await db["tenants"].count_documents({f"{STATE}.connection_id": c["_id"]})
        out.append(p)
    return out


async def get_connection(conn_id: str) -> dict | None:
    return await shared_db()[CONNS].find_one({"_id": conn_id})


async def save_connection(data: dict, conn_id: str | None = None) -> dict:
    """Δημιουργία/ενημέρωση. Κενός κωδικός στην ενημέρωση = «κράτα τον υπάρχοντα»."""
    from app.services.platform_secrets import penc
    domain = (data.get("domain") or "").strip().lower()
    if not valid_domain(domain):
        raise ValueError("bad_domain")
    try:
        company, branch = int(data.get("setup_company")), int(data.get("setup_branch"))
    except (TypeError, ValueError):
        raise ValueError("bad_setup") from None
    doc: dict[str, Any] = {
        "name": (data.get("name") or domain).strip()[:80], "domain": domain,
        "username": (data.get("username") or "").strip()[:80],
        "app_id": str(data.get("app_id") or "").strip()[:20],
        "refid": str(data.get("refid") or "").strip()[:20],
        "setup_company": company, "setup_branch": branch, "updated_at": _now()}
    if not doc["username"] or not doc["app_id"] or not doc["refid"]:
        raise ValueError("missing_fields")
    pw = (data.get("password") or "").strip()
    if pw:
        doc["password"] = penc(pw)
    db = shared_db()
    if conn_id:
        if not await get_connection(conn_id):
            raise LookupError("not_found")
        await db[CONNS].update_one({"_id": conn_id}, {"$set": doc})
    else:
        if not pw:
            raise ValueError("missing_fields")
        conn_id = uuid.uuid4().hex[:12]
        await db[CONNS].insert_one({"_id": conn_id, "created_at": _now(), **doc})
    _forget_sessions(conn_id)
    return public(await get_connection(conn_id))


async def delete_connection(conn_id: str) -> None:
    db = shared_db()
    if await db["tenants"].count_documents({f"{STATE}.connection_id": conn_id}):
        raise ValueError("in_use")
    await db[CONNS].delete_one({"_id": conn_id})
    _forget_sessions(conn_id)


# ── HTTP ─────────────────────────────────────────────────────────────────────────────────────
def _decode(r: httpx.Response) -> dict:
    """Το ERP απαντά συχνά σε windows-1253 και με χαρακτήρες ελέγχου μέσα σε κείμενα → χαλαρό JSON."""
    ctype = (r.headers.get("content-type") or "").lower()
    encs = ["windows-1253", "utf-8"] if "1253" in ctype else ["utf-8", "windows-1253"]
    for enc in encs:
        try:
            return json.loads(r.content.decode(enc), strict=False)
        except (UnicodeDecodeError, ValueError):
            continue
    return {"success": False, "error": "invalid_json"}


async def _post(client: httpx.AsyncClient, url: str, body: dict) -> dict:
    try:
        r = await client.post(url, content=json.dumps(body).encode("utf-8"),
                              headers={"Content-Type": "application/json"})
    except httpx.HTTPError as exc:
        raise ErpError("network", type(exc).__name__) from exc
    if r.status_code >= 500:
        raise ErpError("server", f"HTTP {r.status_code}")
    if r.status_code >= 400:
        raise ErpError("erp", f"HTTP {r.status_code}")
    return _decode(r)


def classify(msg: str) -> str:
    low = (msg or "").lower()
    if any(w in low for w in _SESSION_WORDS):
        return "session"
    for word, code in _ERR_RULES:
        if word in low:
            return code
    return "erp"


# clientID ανά (σύνδεση, εταιρεία, υποκατάστημα) — δεμένο σε COMPANY/BRANCH, ζει όσο η διεργασία.
# Είναι διαπιστευτήριο: μόνο στη μνήμη, ποτέ σε βάση/log/οθόνη.
_SESSIONS: dict[tuple[str, int, int], str] = {}


def _forget_sessions(conn_id: str) -> None:
    for k in [k for k in _SESSIONS if k[0] == conn_id]:
        _SESSIONS.pop(k, None)


async def _login(client: httpx.AsyncClient, conn: dict, company: int, branch: int) -> str:
    from app.services.platform_secrets import pdec
    r = await _post(client, base_url(conn["domain"]), {
        "service": "login", "username": conn.get("username"), "password": pdec(conn.get("password")),
        "appId": conn.get("app_id"), "COMPANY": str(company), "BRANCH": str(branch),
        "MODULE": "0", "REFID": conn.get("refid")})
    if not r.get("success") or not r.get("clientID"):
        raise ErpError("login", str(r.get("error") or "login failed"))
    _SESSIONS[(conn["_id"], company, branch)] = r["clientID"]
    return r["clientID"]


async def call(client: httpx.AsyncClient, conn: dict, company: int, branch: int,
               fn: str, body: dict | None = None) -> dict:
    """Κλήση `RxVision/<fn>`. Σφάλμα συνεδρίας → νέα είσοδος + ΜΙΑ επανάληψη."""
    url = f"{base_url(conn['domain'])}/JS/RxVision/{fn}"
    key = (conn["_id"], company, branch)
    for attempt in (0, 1):
        cid = _SESSIONS.get(key) or await _login(client, conn, company, branch)
        r = await _post(client, url, {"clientID": cid, **(body or {})})
        if r.get("success"):
            return r
        err = str(r.get("error") or "")
        code = classify(err)
        if code == "session" and attempt == 0:
            _SESSIONS.pop(key, None)
            continue
        raise ErpError("login" if code == "session" else code, err)
    raise ErpError("login", "session retry failed")


# ── ρύθμιση φαρμακείου ───────────────────────────────────────────────────────────────────────
async def get_params(conn_id: str) -> dict:
    """Εταιρείες → υποκαταστήματα/αποθήκες, με τα στοιχεία ΡΥΘΜΙΣΗΣ της σύνδεσης."""
    conn = await get_connection(conn_id)
    if not conn:
        raise ErpError("not_configured")
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        r = await call(client, conn, int(conn["setup_company"]), int(conn["setup_branch"]), "get_params")
    return {"companies": [{"company": c.get("company"), "name": c.get("name"),
                           "branches": c.get("branches") or [], "whouses": c.get("whouses") or []}
                          for c in r.get("data") or []]}


async def state(tenant_id: str) -> dict:
    t = await shared_db()["tenants"].find_one({"_id": tenant_id}, {STATE: 1}) or {}
    return t.get(STATE) or {}


async def _set_state(tenant_id: str, patch: dict) -> None:
    await shared_db()["tenants"].update_one(
        {"_id": tenant_id}, {"$set": {f"{STATE}.{k}": v for k, v in patch.items()}})


def _name_of(rows: list[dict], key: str, val: int) -> str | None:
    return next((r.get("name") for r in rows if r.get(key) == val), None)


async def link(tenant_id: str, *, connection_id: str, company: int, branch: int, whouse: int) -> dict:
    """Ο admin διάλεξε εταιρεία/υποκατάστημα/αποθήκη. Επικυρώνεται με το ΙΔΙΟ το ERP (get_params) και
    δοκιμάζεται είσοδος με την επιλογή. Αλλαγή επιλογής ⇒ μηδενισμός συγχρονισμών (πλήρης λήψη)."""
    params = await get_params(connection_id)
    comp = next((c for c in params["companies"] if c["company"] == company), None)
    if not comp:
        raise ErpError("setup_company", f"company {company}")
    if not any(b.get("branch") == branch for b in comp["branches"]):
        raise ErpError("setup_company", f"branch {branch}")
    if not any(w.get("whouse") == whouse for w in comp["whouses"]):
        raise ErpError("setup_whouse", f"whouse {whouse}")
    conn = await get_connection(connection_id)
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        await _login(client, conn, company, branch)
    cur = await state(tenant_id)
    same = (cur.get("connection_id"), cur.get("company"), cur.get("whouse")) == (connection_id, company, whouse)
    patch = {"connection_id": connection_id, "company": company, "branch": branch, "whouse": whouse,
             "company_name": comp.get("name"), "branch_name": _name_of(comp["branches"], "branch", branch),
             "whouse_name": _name_of(comp["whouses"], "whouse", whouse), "linked_at": _now(),
             "enabled": True if not same else cur.get("enabled", True)}
    if not same:
        patch.update({"items_last_sync": None, "stocks_last_sync": None, "stocks_full_at": None,
                      "sales_last_sync": None, "sales_backfill_next": None, "sales_backfill_started": None})
    await _set_state(tenant_id, patch)
    return await state(tenant_id)


async def unlink(tenant_id: str) -> dict:
    """Αποσύνδεση: τα είδη ΜΕΝΟΥΝ (με τις τελευταίες τιμές/απόθεμα) και ξεκλειδώνουν για τον φαρμακοποιό."""
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    res = await PharmacyCatalogRepository(tenant_id=tenant_id).update_many(
        {"erp_mtrl": {"$exists": True}}, {"$unset": {"erp_mtrl": "", "erp_stock": ""}})
    await shared_db()["tenants"].update_one({"_id": tenant_id}, {"$unset": {STATE: ""}})
    return {"ok": True, "released": getattr(res, "modified_count", 0)}


async def set_enabled(tenant_id: str, enabled: bool) -> None:
    await _set_state(tenant_id, {"enabled": bool(enabled)})


async def due_tenants() -> list[str]:
    return [t["_id"] async for t in shared_db()["tenants"].find(
        {f"{STATE}.enabled": True, f"{STATE}.connection_id": {"$exists": True}}, {"_id": 1})]


# ── είδος ERP → pharmacy_products ─────────────────────────────────────────────────────────────
def _cents(v: Any) -> int | None:
    try:
        return round(float(str(v).replace(",", ".")) * 100) if v not in (None, "") else None
    except ValueError:
        return None


def _bc(v: Any) -> str:
    return str(v).strip() if v not in (None, "") else ""


def barcodes_of(it: dict) -> tuple[str, list[str]]:
    """(κύριο barcode, εναλλακτικά). Κύριο: code1 → πρώτο barcode → κωδικός είδους (για να έχει
    κλειδί και ό,τι δεν έχει barcode — η Αποθήκη κλειδώνει ανά barcode)."""
    alls: list[str] = []
    for b in [it.get("code1"), *(it.get("barcodes") or [])]:
        b = _bc(b)
        if b and b not in alls:
            alls.append(b)
    primary = alls[0] if alls else _bc(it.get("code"))
    return primary, [b for b in alls if b != primary]


def default_type(vat_percent: Any) -> str:
    """Το ERP δεν λέει αν είναι φάρμακο. 6% = φάρμακο → συνταγογραφούμενο (καμία έκπτωση κατά λάθος·
    ο φαρμακοποιός το αλλάζει σε ΜΗ.ΣΥ.ΦΑ. όπου χρειάζεται). Αλλιώς παραφάρμακο."""
    try:
        return "rx_medicine" if int(round(float(vat_percent))) == 6 else "parapharmacy"
    except (TypeError, ValueError):
        return "parapharmacy"


def stock_fields(s: dict | None) -> dict:
    """Απόθεμα RxVision = ΔΙΑΘΕΣΙΜΟ (απόθεμα − δεσμευμένο σε ανοιχτές παραγγελίες), ποτέ αρνητικό·
    τα τρία νούμερα του ERP κρατιούνται αυτούσια για την οθόνη."""
    if not isinstance(s, dict):
        return {}
    def n(k: str) -> float:
        try:
            return float(s.get(k) or 0)
        except (TypeError, ValueError):
            return 0.0
    return {"stock_qty": max(0, int(n("available"))),
            "erp_stock": {"stock": n("stock"), "reserved": n("reserved"), "available": n("available")}}


def to_fields(it: dict) -> dict:
    """Τα πεδία που ελέγχει το ERP (ERP_OWNED + στοιχεία αναφοράς). Τιμή που λείπει δεν σβήνει τίποτα."""
    primary, alts = barcodes_of(it)
    out: dict[str, Any] = {"erp_mtrl": int(it["id"]), "erp_code": _bc(it.get("code")) or None,
                           "erp_unit": it.get("mtrunit_shortcut") or it.get("mtrunit_name") or None,
                           "name": (str(it.get("name") or "").strip() or primary)[:200],
                           "barcodes": alts, "active": bool(it.get("active", True)),
                           "price_includes_vat": True, "erp_synced_at": _now()}
    for src, dst in (("retail_price", "price_cents"), ("wholesale_price", "wholesale_cents")):
        c = _cents(it.get(src))
        if c is not None:
            out[dst] = max(0, c)
    try:
        out["vat_rate"] = int(round(float(it["vat_percent"])))
    except (KeyError, TypeError, ValueError):
        pass
    out.update(stock_fields(it.get("stock")))
    return out


async def apply_items(tenant_id: str, rows: list[dict]) -> dict:
    """Upsert μιας σελίδας ειδών. Ταίριασμα: `erp_mtrl` → αλλιώς barcode (κύριο/εναλλακτικό) ενός
    υπάρχοντος είδους που ΔΕΝ ανήκει ήδη σε άλλο είδος του ERP (τότε: σύγκρουση, παραλείπεται)."""
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    from app.services.catalog_sync import master_tenant
    repo = PharmacyCatalogRepository(tenant_id=tenant_id)
    rows = [r for r in rows if r.get("id") is not None]
    ids = [int(r["id"]) for r in rows]
    keyed = {int(r["id"]): barcodes_of(r) for r in rows}
    all_bcs = sorted({b for p, a in keyed.values() for b in [p, *a] if b})
    existing = await repo.find_all({"$or": [{"erp_mtrl": {"$in": ids}}, {"barcode": {"$in": all_bcs}}]})
    by_mtrl = {d["erp_mtrl"]: d for d in existing if isinstance(d.get("erp_mtrl"), int)}
    by_bc = {d["barcode"]: d for d in existing if d.get("barcode")}
    # Εμπλουτισμός ΝΕΩΝ ειδών από τον κύριο κατάλογο (τύπος/κατηγορία/φωτογραφία) — ποτέ πάνω σε υπάρχον.
    master = await master_tenant(shared_db())
    enrich: dict[str, dict] = {}
    if master and master != tenant_id:
        for d in await PharmacyCatalogRepository(tenant_id=master).find_all({"barcode": {"$in": all_bcs}}):
            enrich[d["barcode"]] = d
    stats = {"added": 0, "updated": 0, "conflicts": 0, "skipped": 0}
    jobs = []
    for it in rows:
        mtrl = int(it["id"])
        primary, alts = keyed[mtrl]
        if not primary:
            stats["skipped"] += 1
            continue
        fields = to_fields(it)
        cur = by_mtrl.get(mtrl) or next((by_bc[b] for b in [primary, *alts] if b in by_bc), None)
        if cur is not None:
            owner = cur.get("erp_mtrl")
            if isinstance(owner, int) and owner != mtrl:
                stats["conflicts"] += 1      # το barcode το έχει ήδη άλλο είδος του ERP
                continue
            if "_id" not in cur:             # το ίδιο είδος δύο φορές στην ίδια σελίδα
                stats["skipped"] += 1
                continue
            # Το υπάρχον barcode του είδους μένει κλειδί· ό,τι άλλο έχει το ERP γίνεται εναλλακτικό.
            fields["barcodes"] = [b for b in [primary, *alts] if b != cur["barcode"]]
            fields["updated_at"] = _now()
            jobs.append(repo.update_one({"barcode": cur["barcode"]}, {"$set": fields}))
            stats["updated"] += 1
            continue
        if not fields["active"]:
            stats["skipped"] += 1           # ανενεργό που δεν είχαμε ποτέ: δεν φέρνουμε «νεκρά» είδη
            continue
        src = next((enrich[b] for b in [primary, *alts] if b in enrich), {})
        doc = {**{k: src[k] for k in ("type", "category", "photo_url", "description_short", "brand")
                  if src.get(k)},
               **fields, "barcode": primary, "source": ORIGIN, "origin": ORIGIN, "for_sale": False,
               "created_at": _now(), "updated_at": _now()}
        doc.setdefault("type", default_type(it.get("vat_percent")))
        doc.setdefault("stock_qty", 0)
        jobs.append(repo.update_one({"barcode": primary}, {"$setOnInsert": doc}, upsert=True))
        for b in [primary, *alts]:       # διπλό barcode στην ίδια σελίδα → σύγκρουση, όχι δεύτερο είδος
            by_bc.setdefault(b, {"barcode": primary, "erp_mtrl": mtrl})
        stats["added"] += 1
    for i in range(0, len(jobs), 100):
        await asyncio.gather(*jobs[i:i + 100])
    return stats


async def apply_stocks(tenant_id: str, rows: list[dict]) -> int:
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    repo = PharmacyCatalogRepository(tenant_id=tenant_id)
    jobs = []
    for r in rows:
        if r.get("id") is None:
            continue
        jobs.append(repo.update_one({"erp_mtrl": int(r["id"])},
                                    {"$set": {**stock_fields(r), "erp_synced_at": _now()}}))
    n = 0
    for i in range(0, len(jobs), 100):
        res = await asyncio.gather(*jobs[i:i + 100])
        n += sum(getattr(x, "matched_count", 0) for x in res)
    return n


# ── συγχρονισμός ─────────────────────────────────────────────────────────────────────────────
async def _pages(client, conn, st: dict, fn: str, body: dict, on_page) -> str | None:
    """Όλες οι σελίδες, σειριακά. Επιστρέφει το `server_time` της ΠΡΩΤΗΣ σελίδας."""
    offset, started = 0, None
    while True:
        r = await call(client, conn, int(st["company"]), int(st["branch"]), fn,
                       {**body, "company": int(st["company"]), "offset": offset, "limit": PAGE})
        if started is None:
            started = r.get("server_time")
        await on_page(r.get("data") or [])
        if not r.get("has_more"):
            return started
        nxt = int(r.get("offset") or 0)
        if nxt <= offset:                # φρένο: ποτέ ατέρμονος βρόχος σε λάθος offset
            raise ErpError("erp", f"offset did not advance ({offset}→{nxt})")
        offset = nxt


async def sync_items(tenant_id: str, client: httpx.AsyncClient, conn: dict, st: dict, *, full: bool) -> dict:
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    since = None if full else st.get("items_last_sync")
    tot = {"added": 0, "updated": 0, "conflicts": 0, "skipped": 0, "fetched": 0}
    seen: set[int] = set()

    async def page(rows: list[dict]) -> None:
        tot["fetched"] += len(rows)
        seen.update(int(r["id"]) for r in rows if r.get("id") is not None)
        for k, v in (await apply_items(tenant_id, rows)).items():
            tot[k] += v

    body = {"stock": True, "whouse": int(st["whouse"]), **({"timestamp": since} if since else {})}
    started = await _pages(client, conn, st, "get_items", body, page)
    if not since and seen:
        # Πλήρης λίστα = όλα τα ενεργά. Ό,τι είχαμε από το ERP και δεν ήρθε, απενεργοποιήθηκε όσο λείπαμε.
        # (Άδεια λίστα δεν απενεργοποιεί ΤΙΠΟΤΑ: είναι πιθανότερα λάθος ρύθμισης παρά «όλα σβήστηκαν».)
        res = await PharmacyCatalogRepository(tenant_id=tenant_id).update_many(
            {"erp_mtrl": {"$type": "int", "$nin": sorted(seen)}, "active": {"$ne": False}},
            {"$set": {"active": False, "updated_at": _now()}})
        tot["deactivated"] = getattr(res, "modified_count", 0)
    await _set_state(tenant_id, {"items_last_sync": started})
    return {**tot, "full": not since}


async def sync_stocks(tenant_id: str, client: httpx.AsyncClient, conn: dict, st: dict, *, full: bool) -> dict:
    since = None if full else st.get("stocks_last_sync")
    tot = {"fetched": 0, "matched": 0}

    async def page(rows: list[dict]) -> None:
        tot["fetched"] += len(rows)
        tot["matched"] += await apply_stocks(tenant_id, rows)

    body = {"whouse": int(st["whouse"]), **({"timestamp": since} if since else {})}
    started = await _pages(client, conn, st, "get_stocks", body, page)
    await _set_state(tenant_id, {"stocks_last_sync": started, **({"stocks_full_at": _now()} if not since else {})})
    return {**tot, "full": not since}


# ── πωλήσεις (get_sales, docs/softone-get-sales-spec.md) ─────────────────────────────────────
_ATHENS = ZoneInfo("Europe/Athens")
SALES_BACKFILL_MONTHS = 3       # μήνες ιστορικού ανά κύκλο (πρώτη λήψη)
SALES_WINDOW_DAYS = 7            # νυχτερινός έλεγχος: ό,τι λείπει από αυτές τις ημέρες = διαγράφηκε
_KIND_BY_TYPE = {"rx_medicine": "rx", "otc_medicine": "otc", "parapharmacy": "para", "service": "service"}


def _erp_time(v: Any) -> datetime | None:
    """Ώρα του ERP («YYYY-MM-DD HH:MM:SS», ώρα Ελλάδας) → UTC."""
    if not v:
        return None
    s = str(v).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19], fmt).replace(tzinfo=_ATHENS).astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def sale_of(row: dict, kinds: dict[int, str]) -> dict | None:
    """Παραστατικό ERP → πώληση `services/pos_sales`. Επιστροφή = αρνητικές ποσότητες/ποσά."""
    if row.get("id") is None:
        return None
    sign = -1 if str(row.get("doc_kind") or "sale").lower() == "return" else 1
    lines = []
    for ln in row.get("lines") or []:
        try:
            qty = abs(float(ln.get("qty") or 0))
        except (TypeError, ValueError):
            continue
        q = int(round(qty)) or 1
        unit = _cents(ln.get("price")) or 0
        total = _cents(ln.get("line_value"))
        disc = _cents(ln.get("discount_value")) or 0
        if total is not None:                     # η αξία του ERP υπερισχύει (στρογγυλοποιήσεις/κλάσματα)
            disc = q * unit - total
        mtrl = ln.get("mtrl")
        lines.append({"barcode": _bc(ln.get("code1")) or _bc(ln.get("code")), "quantity": sign * q,
                      "unit_price_cents": unit, "discount_cents": sign * disc,
                      "vat_pct": ln.get("vat_percent"),
                      "kind": kinds.get(int(mtrl), "para") if mtrl is not None else "para",
                      **({"erp_ref": str(mtrl)} if mtrl is not None else {})})
    cust = row.get("customer") or {}
    total = _cents(row.get("total_value"))
    return {"external_id": f"softone:{row['id']}",
            "sold_at": _erp_time(row.get("insdate")) or _erp_time(row.get("trndate")) or _now(),
            "lines": lines, "total_cents": sign * total if total is not None else None,
            "payment_method": row.get("payment"), "operator": row.get("operator"), "till": row.get("till"),
            "customer_ref": f"softone:{cust['id']}" if cust.get("id") is not None else None,
            "cancelled": bool(row.get("cancelled")), "doc_no": row.get("fincode"),
            "doc_kind": "return" if sign < 0 else "sale"}


async def _kinds(tenant_id: str, rows: list[dict]) -> dict[int, str]:
    from app.repositories.pharmacy_catalog import PharmacyCatalogRepository
    mtrls = sorted({int(ln["mtrl"]) for r in rows for ln in r.get("lines") or [] if ln.get("mtrl") is not None})
    if not mtrls:
        return {}
    docs = await PharmacyCatalogRepository(tenant_id=tenant_id).find_all({"erp_mtrl": {"$in": mtrls}})
    return {d["erp_mtrl"]: _KIND_BY_TYPE.get(d.get("type") or "", "para") for d in docs}


async def sync_sales(tenant_id: str, client: httpx.AsyncClient, conn: dict, st: dict, *,
                     nightly: bool = False) -> dict:
    """Παραστατικά πώλησης → `pos_sales` (ίδιο σημείο εγγραφής με το Partner API).
    Πρώτη φορά: ιστορικό από 1/1 του προηγούμενου έτους. Μετά: `timestamp`. Νύχτα: + έλεγχος 7 ημερών."""
    from app.services import pos_sales
    since = st.get("sales_last_sync")
    tot = {"fetched": 0, "accepted": 0, "updated": 0, "duplicate": 0}

    async def page(rows: list[dict]) -> None:
        tot["fetched"] += len(rows)
        kinds = await _kinds(tenant_id, rows)
        for r in rows:
            sale = sale_of(r, kinds)
            if sale is None:
                continue
            res = await pos_sales.upsert(tenant_id, sale, source=ORIGIN)
            tot[res["status"]] += 1

    wh = int(st["whouse"])
    if since:
        started = await _pages(client, conn, st, "get_sales", {"whouse": wh, "timestamp": since}, page)
        await _set_state(tenant_id, {"sales_last_sync": started})
        if nightly:
            tot["removed"] = await _reconcile_sales(tenant_id, client, conn, st)
        return {**tot, "full": False}
    # ΙΣΤΟΡΙΚΟ ανά μήνα, με πρόοδο στη βάση: ένα timeout δεν ξαναρχίζει ποτέ από την αρχή. Το `timestamp`
    # μετά το ιστορικό = ώρα του ERP στην ΑΡΧΗ του (ό,τι άλλαξε στο μεταξύ ξανάρχεται).
    today = _now().astimezone(_ATHENS).date()
    nxt = st.get("sales_backfill_next") or f"{today.year - 1}-01-01"
    started_at = st.get("sales_backfill_started")
    y, m = int(nxt[:4]), int(nxt[5:7])
    for _ in range(SALES_BACKFILL_MONTHS):
        if (y, m) > (today.year, today.month):
            break
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        last = (datetime(ny, nm, 1) - timedelta(days=1)).date()
        got = await _pages(client, conn, st, "get_sales",
                           {"whouse": wh, "from_date": f"{y}-{m:02d}-01", "to_date": last.isoformat()}, page)
        started_at = started_at or got
        y, m = ny, nm
        await _set_state(tenant_id, {"sales_backfill_next": f"{y}-{m:02d}-01",
                                     "sales_backfill_started": started_at})
    if (y, m) > (today.year, today.month):
        await _set_state(tenant_id, {"sales_last_sync": started_at, "sales_backfill_next": None,
                                     "sales_backfill_started": None})
        return {**tot, "full": True, "backfill": "done"}
    return {**tot, "full": True, "backfill": f"{y}-{m:02d}"}


async def _reconcile_sales(tenant_id: str, client: httpx.AsyncClient, conn: dict, st: dict) -> int:
    """Φυσικά διαγραμμένα παραστατικά δεν φαίνονται με timestamp: ζητάμε τις τελευταίες 7 ημέρες ολόκληρες
    και ό,τι είχαμε (από το SoftOne) και δεν ήρθε → ακυρωμένο. Άδεια απάντηση = δεν αγγίζουμε τίποτα."""
    from app.repositories.pos_sales import PosSalesRepository
    today = _now().astimezone(_ATHENS).date()
    start = today - timedelta(days=SALES_WINDOW_DAYS - 1)
    got: set[str] = set()

    async def page(rows: list[dict]) -> None:
        got.update(f"softone:{r['id']}" for r in rows if r.get("id") is not None)

    await _pages(client, conn, st, "get_sales", {"whouse": int(st["whouse"]), "from_date": start.isoformat(),
                                                 "to_date": today.isoformat()}, page)
    if not got:
        return 0
    lo = datetime(start.year, start.month, start.day, tzinfo=_ATHENS).astimezone(timezone.utc)
    res = await PosSalesRepository(tenant_id=tenant_id).update_many(
        {"source": ORIGIN, "sold_at": {"$gte": lo}, "external_id": {"$nin": sorted(got)},
         "cancelled": {"$ne": True}},
        {"$set": {"cancelled": True, "deleted_in_erp": True, "updated_at": _now()}})
    return getattr(res, "modified_count", 0)


async def _sales_safe(tenant_id: str, client: httpx.AsyncClient, conn: dict, *, nightly: bool) -> dict:
    """Οι πωλήσεις ΔΕΝ ρίχνουν ποτέ τον συγχρονισμό ειδών/αποθέματος. Αν το ERP δεν έχει ακόμη τη
    `get_sales` (ο διαχειριστής του ERP την προσθέτει), απλώς το καταγράφουμε."""
    try:
        return {"ok": True, **await sync_sales(tenant_id, client, conn, await state(tenant_id), nightly=nightly)}
    except ErpError as exc:
        return {"ok": False, "error": exc.code, "detail": (exc.detail or "")[:300]}


async def sync_tenant(tenant_id: str, *, full: bool = False, full_stock: bool = False,
                      nightly: bool = False) -> dict:
    """Ένας κύκλος για ένα φαρμακείο: είδη (με απόθεμα) → απόθεμα. Μία δουλειά ανά ERP τη φορά."""
    from app.core import shared_cache
    st = await state(tenant_id)
    if not st.get("connection_id"):
        raise ErpError("not_linked")
    conn = await get_connection(st["connection_id"])
    if not conn:
        raise ErpError("not_configured")
    lock = f"softone_erp:lock:{conn['_id']}"
    if not await shared_cache.claim(lock, LOCK_TTL):
        raise ErpError("busy")
    started = _now()
    await _set_state(tenant_id, {"running_since": started})
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            items = await sync_items(tenant_id, client, conn, st, full=full)
            st = await state(tenant_id)
            # Αμέσως μετά από πλήρη λήψη ειδών (με απόθεμα) το απόθεμα είναι φρέσκο· αλλιώς ενημέρωση.
            stocks = await sync_stocks(tenant_id, client, conn, st, full=full or full_stock)
            sales = await _sales_safe(tenant_id, client, conn, nightly=nightly)
        res = {"ok": True, "items": items, "stocks": stocks, "sales": sales}
        await _set_state(tenant_id, {"last_ok_at": started, "last_run_at": started, "last_result": res,
                                     "running_since": None})
        return res
    except ErpError as exc:
        res = {"ok": False, "error": exc.code, "detail": exc.detail}
        await _set_state(tenant_id, {"last_run_at": started, "last_result": res, "running_since": None})
        raise
    finally:
        await shared_cache.release(lock)


def needs_full_stock(st: dict, now: datetime | None = None) -> bool:
    """Πλήρες απόθεμα μία φορά τη νύχτα (διαγραμμένα παραστατικά δεν φαίνονται με timestamp)."""
    last = st.get("stocks_full_at")
    if not last:
        return True
    now = now or _now()
    last = last if last.tzinfo else last.replace(tzinfo=timezone.utc)
    return (now - last).total_seconds() > 20 * 3600


async def sync_all(*, nightly: bool = False) -> dict:
    """Όλα τα συνδεδεμένα φαρμακεία, σειριακά (ένα δεν ρίχνει τα υπόλοιπα)."""
    out: dict[str, Any] = {}
    for tid in await due_tenants():
        try:
            st = await state(tid)
            r = await sync_tenant(tid, full_stock=nightly and needs_full_stock(st), nightly=nightly)
            out[tid] = {"items": r["items"].get("fetched"), "stocks": r["stocks"].get("fetched")}
        except ErpError as exc:
            out[tid] = {"ok": False, "error": exc.code}
        except Exception as exc:  # noqa: BLE001
            log.exception("softone_erp sync %s", tid)
            out[tid] = {"ok": False, "error": type(exc).__name__}
    return out


async def warehouse_status(tenant_id: str) -> dict | None:
    """Για την οθόνη της Αποθήκης: ΜΟΝΟ ό,τι χρειάζεται ο φαρμακοποιός (ποτέ στοιχεία σύνδεσης)."""
    st = await state(tenant_id)
    if not st.get("connection_id"):
        return None
    r = st.get("last_result") or {}
    return {"enabled": bool(st.get("enabled")), "company_name": st.get("company_name"),
            "branch_name": st.get("branch_name"), "whouse_name": st.get("whouse_name"),
            "last_ok_at": st.get("last_ok_at"), "last_run_at": st.get("last_run_at"),
            "ok": r.get("ok", None), "error": r.get("error")}
