"""Δίκτυο φαρμακείων (Φάση 1, 01/12/2026) — μία εγγραφή, μία πληρωμή, πολλά φαρμακεία.

ΤΙ ΖΗΤΗΣΕ Ο ΙΔΙΟΚΤΗΤΗΣ: ο πρώτος πελάτης με υποκαταστήματα (ΙΚΕ, ένα ΑΦΜ, 5 φαρμακεία). Στην εγγραφή
διαλέγει «Δίκτυο φαρμακείων» + πλήθος· πακέτο/πρόσθετα ίδια για όλα· πληρώνει ΜΙΑ φορά (πλήθος × τιμή)
και παίρνει ΕΝΑ παραστατικό. Μετά, ο owner ενεργοποιεί ένα-ένα τα φαρμακεία του από την κονσόλα
δικτύου (όνομα/διεύθυνση → μετά κωδικοί ΗΔΥΚΑ και χρήστες, μέσα από τις κανονικές σελίδες).

ΜΟΝΤΕΛΟ (ΕΝΑ σημείο αλήθειας για τη χρέωση):
  · ΚΕΝΤΡΙΚΟ φαρμακείο (αυτό της εγγραφής) = η ΜΟΝΗ συνδρομή που πληρώνει: κάρτα, περίοδος, ανανέωση,
    παραστατικό. Η συνδρομή του έχει `network_count` = N· κάθε χρέωση = N × (πακέτο + πρόσθετα…).
  · ΥΠΟΚΑΤΑΣΤΗΜΑ = κανονικό φαρμακείο (δική του απομόνωση δεδομένων, δικοί του χρήστες/ΗΔΥΚΑ) με
    συνδρομή-ΚΑΘΡΕΦΤΗ (`network_head`): ίδιο πακέτο/πρόσθετα/περίοδο/κατάσταση, ΧΩΡΙΣ κάρτα, ΧΩΡΙΣ δική
    του χρέωση (`payment_status: "network"`). Ακολουθεί το κεντρικό: `sync_branches` μετά από κάθε
    αλλαγή του κεντρικού + νυχτερινός/ανά 10′ παλμός `sync_all` (αν κάποιο hook ξεχαστεί, διορθώνεται).

ΦΑΣΗ 2 (01/12/2026) — ΔΙΑΦΟΡΕΤΙΚΑ ΑΦΜ. `afm_mode="different"` + τρόπος τιμολόγησης `billing_mode`:
  · "single"        → ΕΝΑ παραστατικό για όλα, στο ΑΦΜ του κεντρικού (όπως η Φάση 1)·
  · "per_pharmacy"  → ξεχωριστό παραστατικό ανά φαρμακείο, στο ΔΙΚΟ του ΑΦΜ. Απόφαση ιδιοκτήτη: τα ΑΦΜ
    ζητούνται ΑΠΟ ΤΗΝ ΕΓΓΡΑΦΗ (το παραστατικό εκδίδεται τη στιγμή της πληρωμής — δεν περιμένει ενεργοποίηση).
  Η ΠΛΗΡΩΜΗ μένει μία (κάρτα του κεντρικού)· μοιράζεται σε N παραστατικά (`invoice_parties`).

ΑΣΦΑΛΕΙΑ: η απομόνωση δεν αλλάζει — ένα token = ένα φαρμακείο. Ο owner μπαίνει στα υποκαταστήματα
με την υπάρχουσα εναλλαγή (users.tenant_ids· [[pharmacy-network-multi-tenant-user]]).
Ίδιο ΑΦΜ = ίδια νομική οντότητα· διαφορετικά ΑΦΜ = Φάση 2.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

MAX_PHARMACIES = 50
COLL = "pharmacy_networks"

# Ό,τι ορίζει τι ΔΙΚΑΙΟΥΤΑΙ και ΠΟΤΕ λήγει ένα υποκατάστημα — ίδιο με το κεντρικό.
_MIRROR = ("plan", "plan_name", "status", "billing_cycle", "current_period_end", "started_at",
           "trial_ends_at", "addons", "modules_included", "sla", "limits", "price_per_pharmacy",
           "price_includes_vat", "currency", "expired_at", "unpaid_since", "unpaid_amount",
           "unpaid_reason", "lock_message", "complimentary")


class NetworkError(Exception):
    pass


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def count(sub: dict | None) -> int:
    """Πόσα φαρμακεία πληρώνει αυτή η συνδρομή (1 = μεμονωμένο). ΜΟΝΟ η συνδρομή του κεντρικού."""
    try:
        return max(1, int((sub or {}).get("network_count") or 1))
    except (TypeError, ValueError):
        return 1


def is_branch(sub: dict | None) -> bool:
    return bool((sub or {}).get("network_head"))


def clamp_count(n) -> int:
    try:
        n = int(n or 1)
    except (TypeError, ValueError):
        n = 1
    return max(1, min(MAX_PHARMACIES, n))


_MEMBER_KEYS = ("afm", "name", "title", "doy", "address", "postal_code", "city")


def clean_members(n: int, afm_mode: str, billing_mode: str, members: list | None) -> list[dict]:
    """Στοιχεία των φαρμακείων 2..N (Φάση 2). Ξεχωριστό παραστατικό ⇒ ΥΠΟΧΡΕΩΤΙΚΑ έγκυρα ΑΦΜ για ΟΛΑ.
    Ένα παραστατικό ⇒ προαιρετικά (το ΑΦΜ του καθενός το φέρνει μετά η ΗΔΥΚΑ). Επιστρέφει N-1 εγγραφές."""
    from app.utils.afm import is_valid, normalize
    n = clamp_count(n)
    rows = list(members or [])[: n - 1]
    out: list[dict] = []
    for i in range(n - 1):
        m = rows[i] if i < len(rows) and isinstance(rows[i], dict) else {}
        row = {k: str(m.get(k) or "").strip()[:160] for k in _MEMBER_KEYS}
        row["afm"] = normalize(row["afm"])
        if row["afm"] and not is_valid(row["afm"]):
            raise NetworkError("network_afm_invalid")
        out.append(row)
    if afm_mode == "different" and billing_mode == "per_pharmacy" and any(not r["afm"] for r in out):
        raise NetworkError("network_afms_required")
    return out


async def create(db, *, head_tid: str, owner_user_id, n: int, same_afm: bool = True,
                 billing_mode: str = "single", members: list | None = None) -> dict:
    """Μετά την εγγραφή του κεντρικού: έγγραφο δικτύου με N θέσεις (η 1η = το κεντρικό)."""
    n = clamp_count(n)
    afm_mode = "same" if same_afm else "different"
    billing_mode = billing_mode if (afm_mode == "different" and billing_mode == "per_pharmacy") else "single"
    rows = clean_members(n, afm_mode, billing_mode, members) if afm_mode == "different" else []
    doc = {
        "_id": uuid.uuid4().hex, "head_tenant_id": head_tid, "owner_user_id": owner_user_id,
        "count": n, "afm_mode": afm_mode, "billing_mode": billing_mode,
        "slots": [{"n": 1, "tenant_id": head_tid, "status": "active", "activated_at": _now()}]
                 + [{"n": i, "tenant_id": None, "status": "pending",
                     **({"company": rows[i - 2]} if rows and any(rows[i - 2].values()) else {})}
                    for i in range(2, n + 1)],
        "created_at": _now(), "updated_at": _now(),
    }
    await db[COLL].insert_one(doc)
    await db["tenants"].update_one({"_id": head_tid}, {"$set": {"network_id": doc["_id"], "network_role": "head"}})
    await db["subscriptions"].update_one({"tenant_id": head_tid}, {"$set": {"network_count": n}})
    return doc


async def for_tenant(db, tenant_id: str) -> dict | None:
    """Το δίκτυο στο οποίο ανήκει ένα φαρμακείο (κεντρικό ή υποκατάστημα)."""
    t = await db["tenants"].find_one({"_id": tenant_id}, {"network_id": 1})
    nid = (t or {}).get("network_id")
    return await db[COLL].find_one({"_id": nid}) if nid else None


async def can_manage(db, net: dict, user: dict) -> bool:
    """ΜΟΝΟ ο owner του κεντρικού (ο χρήστης της εγγραφής ή όποιος έχει ρόλο owner ΣΤΟ κεντρικό)."""
    if not net or not user:
        return False
    if str(user.get("_id")) == str(net.get("owner_user_id")):
        return True
    if user.get("tenant_id") != net["head_tenant_id"]:
        return False
    owner = await db["roles"].find_one({"tenant_id": net["head_tenant_id"], "key": "owner"}, {"_id": 1})
    return bool(owner and owner["_id"] in (user.get("role_ids") or []))


def _mirror_fields(head_sub: dict) -> dict:
    out = {k: head_sub.get(k) for k in _MIRROR if k in head_sub}
    out.update({"payment_status": "network", "payment_provider": None, "viva_transaction_id": None,
                "revolut_customer_id": None, "network_count": 1})
    return out


async def activate_slot(db, *, net: dict, n: int, user: dict, name: str, address: str = "",
                        city: str = "", postal_code: str = "", phone: str = "") -> dict:
    """Θέση n → νέο φαρμακείο-υποκατάστημα. Δημιουργεί tenant + ρόλους + συνδρομή-καθρέφτη και δίνει
    στον owner πρόσβαση. Οι κωδικοί ΗΔΥΚΑ και οι χρήστες μπαίνουν μετά, μέσα από το ίδιο το φαρμακείο."""
    from app.services.rbac_seed import seed_rbac
    name = (name or "").strip()
    if len(name) < 2:
        raise NetworkError("name_required")
    slot = next((s for s in net["slots"] if s["n"] == n), None)
    if not slot:
        raise NetworkError("slot_not_found")
    if slot.get("tenant_id"):
        raise NetworkError("slot_already_active")
    head = await db["tenants"].find_one({"_id": net["head_tenant_id"]}) or {}
    head_sub = await db["subscriptions"].find_one({"tenant_id": net["head_tenant_id"]}) or {}
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "pharmacy"
    tid = f"{base[:32]}-{uuid.uuid4().hex[:6]}"
    branch_addr = {"address": address.strip(), "city": city.strip(), "postal_code": postal_code.strip(),
                   "phone": phone.strip()}
    # Ίδιο ΑΦΜ = ίδια εταιρεία: τα νομικά στοιχεία του κεντρικού + η διεύθυνση του υποκαταστήματος.
    # Διαφορετικά ΑΦΜ (Φάση 2): τα στοιχεία που δηλώθηκαν στην εγγραφή για ΑΥΤΗ τη θέση· ό,τι λείπει
    # (π.χ. ΑΦΜ σε «ένα παραστατικό») το συμπληρώνει η ΗΔΥΚΑ (billing_identity.fill_from_hdika — μόνο κενά).
    if net.get("afm_mode") == "different":
        sc = {k: v for k, v in (slot.get("company") or {}).items() if v}
        base_company = {**sc, "country": head.get("country") or "GR"}
    else:
        base_company = head.get("company") or {}
    company = {**base_company, **{k: v for k, v in branch_addr.items() if v}}
    billing_profile = company if net.get("afm_mode") == "different" else (head.get("billing_profile") or {})
    now = _now()
    claimed = await db[COLL].update_one(      # ατομικό «κλείσιμο» της θέσης — όχι δύο φαρμακεία στην ίδια
        {"_id": net["_id"], "slots": {"$elemMatch": {"n": n, "tenant_id": None}}},
        {"$set": {"slots.$.tenant_id": tid, "slots.$.status": "active", "slots.$.activated_at": now,
                  "slots.$.activated_by": user.get("_id"), "updated_at": now}})
    if not claimed.modified_count:
        raise NetworkError("slot_already_active")
    await db["tenants"].insert_one({
        "_id": tid, "name": name, "slug": tid, "country": head.get("country") or "GR",
        "status": head.get("status") or "active", "isolation_tier": "shared",
        "settings": head.get("settings") or {}, "billing_profile": billing_profile,
        "company": company, "contact_email": head.get("contact_email"),
        "modules": {k: v for k, v in (head.get("modules") or {}).items()},
        "credentials_ref": {"hdika": None, "gesy": None},
        "network_id": net["_id"], "network_role": "branch", "network_slot": n,
        "created_at": now, "updated_at": now})
    await db["subscriptions"].insert_one({
        "tenant_id": tid, "created_at": now, "network_head": net["head_tenant_id"],
        "seats": head_sub.get("seats") or 1, "extra_users": head_sub.get("extra_users") or 0,
        "accepted_terms": head_sub.get("accepted_terms"), "terms_version": head_sub.get("terms_version"),
        **_mirror_fields(head_sub)})
    await seed_rbac(tenant_id=tid)
    # πρόσβαση του owner στο νέο φαρμακείο (ρητά — δουλεύει και για διαφορετικό ΑΦΜ στη Φάση 2)
    await db["users"].update_one({"_id": user["_id"]}, {"$addToSet": {"tenant_ids": tid}})
    if net.get("owner_user_id") and str(net["owner_user_id"]) != str(user["_id"]):
        await db["users"].update_one({"_id": net["owner_user_id"]}, {"$addToSet": {"tenant_ids": tid}})
    return {"tenant_id": tid, "n": n, "name": name}


async def sync_branches(db, head_tid: str) -> int:
    """Καθρέφτης: κάθε υποκατάστημα παίρνει πακέτο/πρόσθετα/περίοδο/κατάσταση του κεντρικού."""
    head_sub = await db["subscriptions"].find_one({"tenant_id": head_tid})
    if not head_sub or count(head_sub) <= 1:
        return 0
    head = await db["tenants"].find_one({"_id": head_tid}, {"status": 1, "modules": 1}) or {}
    fields = _mirror_fields(head_sub)
    unset = {k: "" for k in _MIRROR if k not in head_sub}
    n = 0
    async for b in db["subscriptions"].find({"network_head": head_tid}, {"tenant_id": 1}):
        upd: dict = {"$set": fields}
        if unset:
            upd["$unset"] = unset
        await db["subscriptions"].update_one({"tenant_id": b["tenant_id"], "network_head": head_tid}, upd)
        # τα πρόσθετα ανοίγουν με module overrides στον tenant — ίδια με το κεντρικό
        mods = {f"modules.{k}": v for k, v in (head.get("modules") or {}).items()}
        await db["tenants"].update_one({"_id": b["tenant_id"]},
                                       {"$set": {"status": head.get("status") or "active", **mods}})
        n += 1
    return n


async def sync_all(db) -> int:
    total = 0
    async for net in db[COLL].find({}, {"head_tenant_id": 1}):
        total += await sync_branches(db, net["head_tenant_id"])
    return total


async def summary(db, net: dict) -> dict:
    """Για την κονσόλα: θέσεις με όνομα φαρμακείου και αν έχει συνδεθεί η ΗΔΥΚΑ."""
    ids = [s["tenant_id"] for s in net["slots"] if s.get("tenant_id")]
    tenants = {t["_id"]: t async for t in db["tenants"].find(
        {"_id": {"$in": ids}},
        {"name": 1, "company.address": 1, "company.city": 1, "company.afm": 1,
         "ingestion_config.hdika.pharmacy_id": 1})}
    users: dict = {}
    async for u in db["users"].find({"tenant_id": {"$in": ids}}, {"tenant_id": 1}):
        users[u["tenant_id"]] = users.get(u["tenant_id"], 0) + 1
    slots = []
    for s in sorted(net["slots"], key=lambda x: x["n"]):
        t = tenants.get(s.get("tenant_id")) or {}
        comp = t.get("company") or {}
        sc = s.get("company") or {}
        slots.append({
            "n": s["n"], "tenant_id": s.get("tenant_id"), "status": s.get("status"),
            "afm": comp.get("afm") or sc.get("afm") or None,
            "declared": {k: sc.get(k) for k in ("afm", "name", "title", "address", "city", "postal_code")} if sc else None,
            "name": t.get("name"), "address": ", ".join(x for x in (comp.get("address"), comp.get("city")) if x),
            "hdika_connected": bool(((t.get("ingestion_config") or {}).get("hdika") or {}).get("pharmacy_id")),
            "users": users.get(s.get("tenant_id"), 0), "head": s["n"] == 1})
    sub = await db["subscriptions"].find_one({"tenant_id": net["head_tenant_id"]},
                                             {"plan": 1, "plan_name": 1, "billing_cycle": 1, "current_period_end": 1})
    pkg = await db["packages"].find_one({"_id": (sub or {}).get("plan")}, {"name": 1}) if sub else None
    return {"id": net["_id"], "head_tenant_id": net["head_tenant_id"], "count": net["count"],
            "afm_mode": net.get("afm_mode", "same"), "billing_mode": net.get("billing_mode", "single"),
            "active": sum(1 for s in slots if s["tenant_id"]), "slots": slots,
            "plan_name": (pkg or {}).get("name") or (sub or {}).get("plan_name"),
            "billing_cycle": (sub or {}).get("billing_cycle"),
            "current_period_end": (sub or {}).get("current_period_end")}


def guard_self_service(sub: dict | None) -> str | None:
    """Φάση 1: αλλαγές πακέτου/προσθέτων/χρηστών σε δίκτυο γίνονται ΚΕΝΤΡΙΚΑ (μία τιμή για όλα).
    Επιστρέφει κωδικό σφάλματος ή None."""
    if is_branch(sub) or count(sub) > 1:
        return "network_managed"
    return None


NETWORK_MANAGED_MSG = ("Το φαρμακείο ανήκει σε δίκτυο φαρμακείων: αλλαγές πακέτου, προσθέτων και χρηστών "
                       "γίνονται για όλο το δίκτυο μαζί. Επικοινωνήστε μαζί μας και θα το κάνουμε για εσάς.")


def _customer(company: dict, fallback: dict) -> dict:
    """Στοιχεία λήπτη παραστατικού (ίδιο σχήμα με invoice_service._customer_from_tenant)."""
    c = company or {}
    return {"afm": str(c.get("afm") or "").strip(), "name": c.get("title") or c.get("name") or "",
            "doy": c.get("doy") or "", "address": c.get("address") or "", "city": c.get("city") or "",
            "zip": c.get("postal_code") or c.get("zip") or "", "country": c.get("country") or "GR",
            "email": c.get("email") or fallback.get("email") or "", "phone": c.get("phone") or ""}


async def invoice_parties(db, head_tid: str) -> list[dict] | None:
    """ΞΕΧΩΡΙΣΤΟ παραστατικό ανά φαρμακείο (billing_mode=per_pharmacy): ένας λήπτης ανά θέση, με σειρά.
    None = ένα παραστατικό (μεμονωμένο, ίδιο ΑΦΜ, ή «ένα παραστατικό»). Η θέση 1 = το κεντρικό (ο καλών
    χρησιμοποιεί τον tenant του). Για ενεργοποιημένα υποκαταστήματα προτιμώνται τα ΤΡΕΧΟΝΤΑ στοιχεία τους."""
    net = await db[COLL].find_one({"head_tenant_id": head_tid})
    if not net or net.get("billing_mode") != "per_pharmacy" or int(net.get("count") or 1) <= 1:
        return None
    head = await db["tenants"].find_one({"_id": head_tid}, {"billing_profile": 1, "company": 1}) or {}
    fallback = {"email": (head.get("billing_profile") or {}).get("email") or (head.get("company") or {}).get("email")}
    out: list[dict] = []
    for sl in sorted(net["slots"], key=lambda x: x["n"]):
        if sl["n"] == 1:
            out.append({"n": 1, "head": True, "customer": None, "label": None})
            continue
        comp = dict(sl.get("company") or {})
        if sl.get("tenant_id"):
            t = await db["tenants"].find_one({"_id": sl["tenant_id"]}, {"name": 1, "company": 1}) or {}
            comp = {**comp, **{k: v for k, v in (t.get("company") or {}).items() if v}}
            label = t.get("name")
        else:
            label = comp.get("title") or comp.get("name")
        out.append({"n": sl["n"], "head": False, "customer": _customer(comp, fallback), "label": label})
    return out
