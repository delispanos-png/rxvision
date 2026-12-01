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
        # ΔΙΚΕΣ του θέσεις: οι περιλαμβανόμενες του πακέτου (επιπλέον → change_seats ανά φαρμακείο)
        "seats": int((await db["packages"].find_one({"_id": head_sub.get("plan")}, {"included_users": 1}) or {})
                     .get("included_users") or 1), "extra_users": 0,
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
        # τα πρόσθετα ανοίγουν με module overrides στον tenant — ΑΚΡΙΒΩΣ ίδια με το κεντρικό (και όσα
        # αφαιρέθηκαν εκεί κλείνουν εδώ· με «προσθήκη μόνο» ένα αφαιρεμένο πρόσθετο θα έμενε ανοιχτό)
        await db["tenants"].update_one({"_id": b["tenant_id"]},
                                       {"$set": {"status": head.get("status") or "active",
                                                 "modules": dict(head.get("modules") or {})}})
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
            "pending_count": net.get("pending_count"),
            "pending_removals": net.get("pending_removals") or [],
            "plan_name": (pkg or {}).get("name") or (sub or {}).get("plan_name"),
            "billing_cycle": (sub or {}).get("billing_cycle"),
            "current_period_end": (sub or {}).get("current_period_end")}


NETWORK_MANAGED_MSG = ("Το φαρμακείο ανήκει σε δίκτυο φαρμακείων: πακέτο, πρόσθετα και ανανέωση αλλάζουν από το "
                       "κεντρικό φαρμακείο, για όλο το δίκτυο μαζί. Τους χρήστες κάθε φαρμακείου τους αλλάζετε "
                       "κανονικά από τη σελίδα Χρέωση του φαρμακείου.")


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


# ── ΦΑΣΗ 3 (01/12/2026): αλλαγή πλήθους & μετατροπή υπάρχοντος φαρμακείου σε δίκτυο ─────────────────
# ΚΑΝΟΝΕΣ (απόφαση ιδιοκτήτη): προσθήκη = ΑΜΕΣΗ αναλογική χρέωση έως την κοινή ανανέωση, με την κάρτα που
# υπάρχει (ποτέ νέα εγγραφή)· αφαίρεση = από την επόμενη ανανέωση, και μόνο θέσεων που ΔΕΝ ενεργοποιήθηκαν
# (ενεργό φαρμακείο φεύγει μόνο μέσω υποστήριξης — έχει δεδομένα και χρήστες). Υπάρχον ΜΕΜΟΝΩΜΕΝΟ φαρμακείο
# που προσθέτει φαρμακεία ΓΙΝΕΤΑΙ το κεντρικό· διαφορετικά ΑΦΜ + ξεχωριστό παραστατικό ⇒ ΑΦΜ από την αρχή.


async def is_owner(db, tenant_id: str, user: dict) -> bool:
    if not user or user.get("tenant_id") != tenant_id:
        return False
    owner = await db["roles"].find_one({"tenant_id": tenant_id, "key": "owner"}, {"_id": 1})
    return bool(owner and owner["_id"] in (user.get("role_ids") or []))


async def _per_pharmacy_parts(db, sub: dict) -> tuple[list[dict], dict, bool]:
    """Τι κοστίζει ΕΝΑ φαρμακείο την περίοδο (ίδιος υπολογισμός με τη χρέωση): γραμμές με item_key."""
    from app.services.billing_service import includes_vat, package_price, recurring_extras
    pkg = await db["packages"].find_one({"_id": sub.get("plan")}) or {}
    cycle = sub.get("billing_cycle") or "monthly"
    yearly = cycle == "yearly"
    lbl = "ετήσια" if yearly else "μηνιαία"
    base = int(package_price(sub, pkg, cycle, _now()) or 0)
    ex = await recurring_extras(db, sub, pkg, yearly)
    parts = [{"key": f"pkg:{sub.get('plan')}:{cycle}", "amount": base,
              "description": f"Συνδρομή RxVision «{pkg.get('name') or sub.get('plan')}» ({lbl})"}]
    for x in ex.get("lines") or []:
        amt = int(x.get("amount") or 0)
        if amt <= 0:
            continue
        # τα ΝΕΑ φαρμακεία ξεκινούν με τις περιλαμβανόμενες θέσεις — επιπλέον χρήστες ανά φαρμακείο, μετά
        key = {"addon": f"addon:{x.get('key')}:{cycle}", "retention": "retention",
               "sla": "sla"}.get(x.get("kind"))
        if not key:
            continue
        desc = (f"Πρόσθετο RxVision «{x.get('name')}» ({lbl})" if x.get("kind") == "addon"
                else f"{x.get('label')} ({lbl})")
        parts.append({"key": key, "amount": amt, "description": desc})
    return parts, pkg, includes_vat(pkg, sub)


async def expansion_quote(db, tenant_id: str, add: int) -> dict:
    """Πόσο κοστίζει ΤΩΡΑ η προσθήκη `add` φαρμακείων (αναλογικά έως τη λήξη της περιόδου) — ο πελάτης
    το βλέπει ΠΡΙΝ πατήσει. Επίσης η μελλοντική χρέωση ανανέωσης για όλο το δίκτυο."""
    from app.services.invoice_service import gross_from_price
    sub = await db["subscriptions"].find_one({"tenant_id": tenant_id}) or {}
    if is_branch(sub):
        raise NetworkError("branch_cannot_expand")
    add = int(add or 0)
    cur = count(sub)
    if add < 1 or cur + add > MAX_PHARMACIES:
        raise NetworkError("invalid_count")
    if not sub.get("plan") or sub.get("status") not in ("active", "past_due"):
        raise NetworkError("subscription_not_active")
    parts, pkg, inc_vat = await _per_pharmacy_parts(db, sub)
    per_net = sum(p["amount"] for p in parts)
    yearly = sub.get("billing_cycle") == "yearly"
    period_days = 365 if yearly else 30
    end = sub.get("current_period_end")
    if end is not None and end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    remaining = max(0, (end - _now()).days) if end else period_days
    frac = min(1.0, max(0.0, remaining / period_days))
    lines = [{**p, "unit": round(p["amount"] * frac), "qty": add} for p in parts]
    net_now = sum(ln["unit"] * add for ln in lines)
    country = ((await db["tenants"].find_one({"_id": tenant_id}, {"country": 1})) or {}).get("country")
    return {"current": cur, "add": add, "new_count": cur + add, "remaining_days": remaining,
            "per_pharmacy_net": per_net, "lines": lines, "net_now": net_now,
            "gross_now": gross_from_price(net_now, inc_vat, country) if net_now else 0,
            "renewal_net": per_net * (cur + add),
            "renewal_gross": gross_from_price(per_net * (cur + add), inc_vat, country),
            "period_end": end, "includes_vat": inc_vat}


async def expand(db, *, tenant_id: str, user: dict, add: int, afm_mode: str = "same",
                 billing_mode: str = "single", members: list | None = None) -> dict:
    """Προσθήκη φαρμακείων: αναλογική χρέωση ΤΩΡΑ με την κάρτα της συνδρομής → νέες θέσεις στο δίκτυο
    (ή δημιουργία δικτύου, αν το φαρμακείο ήταν μεμονωμένο) → παραστατικό(ά) ΑΝΑΛΥΤΙΚΑ."""
    from app.services import billing_service, invoice_service
    sub = await db["subscriptions"].find_one({"tenant_id": tenant_id}) or {}
    net = await db[COLL].find_one({"head_tenant_id": tenant_id})
    if net:
        if not await can_manage(db, net, user):
            raise NetworkError("network_owner_only")
        afm_mode, billing_mode = net.get("afm_mode", "same"), net.get("billing_mode", "single")
    elif not await is_owner(db, tenant_id, user):
        raise NetworkError("network_owner_only")
    afm_mode = "different" if afm_mode == "different" else "same"
    billing_mode = "per_pharmacy" if (afm_mode == "different" and billing_mode == "per_pharmacy") else "single"
    if not await billing_service.card_on_file(tenant_id):
        raise NetworkError("card_required")
    q = await expansion_quote(db, tenant_id, add)
    rows = clean_members(q["add"] + 1, afm_mode, billing_mode, members) if afm_mode == "different" else []
    if q["gross_now"] > 0:
        res = await billing_service._charge_recurring(sub, q["gross_now"], tenant_id)
        if not res.get("ok"):
            raise NetworkError("charge_failed")
    else:
        res = {"order_id": None, "provider": sub.get("payment_provider")}
    now = _now()
    first_new = q["current"] + 1
    new_slots = [{"n": first_new + i, "tenant_id": None, "status": "pending",
                  **({"company": rows[i]} if rows and any(rows[i].values()) else {})} for i in range(q["add"])]
    if net:
        await db[COLL].update_one({"_id": net["_id"]}, {"$push": {"slots": {"$each": new_slots}},
                                                        "$set": {"count": q["new_count"], "updated_at": now}})
    else:
        net = {"_id": uuid.uuid4().hex, "head_tenant_id": tenant_id, "owner_user_id": user.get("_id"),
               "count": q["new_count"], "afm_mode": afm_mode, "billing_mode": billing_mode,
               "slots": [{"n": 1, "tenant_id": tenant_id, "status": "active", "activated_at": now}] + new_slots,
               "created_at": now, "updated_at": now, "converted_from_single": True}
        await db[COLL].insert_one(net)
        await db["tenants"].update_one({"_id": tenant_id}, {"$set": {"network_id": net["_id"], "network_role": "head"}})
    await db["subscriptions"].update_one({"tenant_id": tenant_id}, {"$set": {"network_count": q["new_count"]}})
    # Παραστατικά: ό,τι αγόρασε ΑΝΑΛΥΤΙΚΑ ([[rule-invoice-shows-everything]]) — ανά νέο φαρμακείο στο ΑΦΜ
    # του αν ζητήθηκε ξεχωριστή τιμολόγηση, αλλιώς ένα με ποσότητα = πλήθος νέων φαρμακείων.
    if q["gross_now"] > 0:
        pay = {"method": "card", "provider": res.get("provider"), "transaction_id": res.get("order_id")}
        end_txt = invoice_service.fmt_d(q["period_end"]) if q.get("period_end") else ""
        desc = (f"Προσθήκη {q['add']} φαρμακείων στο δίκτυο RxVision — αναλογικά {q['remaining_days']} ημέρες"
                f"{(' έως ' + end_txt) if end_txt else ''}")
        if billing_mode == "per_pharmacy":
            share, rest = divmod(q["gross_now"], q["add"])
            for i, s in enumerate(new_slots):
                comp = s.get("company") or {}
                await invoice_service.create_for_payment(
                    tenant_id=tenant_id, kind="extra", gross_cents=share + (rest if i == 0 else 0),
                    description=f"{desc} — φαρμακείο «{comp.get('title') or comp.get('name') or s['n']}»",
                    payment=pay, customer=_customer(comp, {}), ref_suffix=f"#{s['n']}",
                    lines=[{**ln, "qty": 1} for ln in q["lines"]])
        else:
            await invoice_service.create_for_payment(tenant_id=tenant_id, kind="extra",
                                                     gross_cents=q["gross_now"], description=desc,
                                                     payment=pay, lines=q["lines"])
    await sync_branches(db, tenant_id)
    return {"ok": True, "network_id": net["_id"], "count": q["new_count"], "charged": q["gross_now"],
            "new_slots": [s["n"] for s in new_slots]}


async def schedule_reduce(db, *, tenant_id: str, user: dict, new_count: int) -> dict:
    """Λιγότερα φαρμακεία ΑΠΟ ΤΗΝ ΕΠΟΜΕΝΗ ΑΝΑΝΕΩΣΗ. Μόνο θέσεις που δεν έχουν ενεργοποιηθεί."""
    net = await db[COLL].find_one({"head_tenant_id": tenant_id})
    if not net or not await can_manage(db, net, user):
        raise NetworkError("network_owner_only")
    active = sum(1 for s in net["slots"] if s.get("tenant_id"))
    new_count = int(new_count or 0)
    if new_count < max(1, active) or new_count >= int(net["count"]):
        raise NetworkError("invalid_count")
    await db[COLL].update_one({"_id": net["_id"]}, {"$set": {"pending_count": new_count, "updated_at": _now()}})
    return {"ok": True, "pending_count": new_count, "active": active}


async def apply_due_reduction(db, tenant_id: str) -> bool:
    """Στην ανανέωση (ΠΡΙΝ τη χρέωση): αφαιρέσεις ΕΝΕΡΓΩΝ φαρμακείων που ζήτησε ο owner, και μειωμένο
    πλήθος — βγάζει τις ΚΕΝΕΣ θέσεις από το τέλος."""
    changed = False
    net = await db[COLL].find_one({"head_tenant_id": tenant_id, "pending_removals.0": {"$exists": True}})
    if net:
        changed = await _apply_removals(db, net)
    net = await db[COLL].find_one({"head_tenant_id": tenant_id, "pending_count": {"$exists": True}})
    if not net:
        return changed
    target = max(1, int(net["pending_count"]))
    slots = sorted(net["slots"], key=lambda s: s["n"])
    keep, drop = [], len(slots) - target
    for s in reversed(slots):
        if drop > 0 and not s.get("tenant_id"):
            drop -= 1
            continue
        keep.append(s)
    keep.reverse()
    for i, s in enumerate(keep, start=1):      # συνεχής αρίθμηση θέσεων
        s["n"] = i
    n = len(keep)
    await db[COLL].update_one({"_id": net["_id"]}, {"$set": {"slots": keep, "count": n, "updated_at": _now()},
                                                    "$unset": {"pending_count": ""}})
    await db["subscriptions"].update_one({"tenant_id": tenant_id}, {"$set": {"network_count": n}})
    return True


# ── Θέσεις χρηστών ΑΝΑ ΦΑΡΜΑΚΕΙΟ (Φάση 3β, 01/12/2026) ─────────────────────────────────────────────────
# Κάθε φαρμακείο του δικτύου έχει τις ΔΙΚΕΣ του θέσεις (subscriptions.seats του καθενός· ο καθρέφτης ΔΕΝ τις
# αγγίζει). Το πακέτο δίνει τις περιλαμβανόμενες σε ΚΑΘΕ φαρμακείο. Χρέωση δικτύου, ΕΝΑΣ ορισμός:
#     N × (πακέτο + πρόσθετα + διατήρηση + SLA)  +  Σ επιπλέον θέσεων ΚΑΘΕ φαρμακείου × τιμή θέσης
# (πριν: «θέσεις του κεντρικού × N» — λάθος μόλις ένα φαρμακείο έχει άλλο πλήθος χρηστών).

async def seats_cost(db, head_sub: dict, pkg: dict | None, yearly: bool) -> tuple[int, list[dict]]:
    """(καθαρό κόστος επιπλέον θέσεων όλου του δικτύου, ανάλυση ανά φαρμακείο με επιπλέον θέσεις)."""
    from app.services.billing_service import seats_for_package
    from app.services.seats_service import _included, _seat_price
    inc = _included(pkg)
    rate = _seat_price(pkg, head_sub, yearly)
    subs = [head_sub] + [s async for s in db["subscriptions"].find(
        {"network_head": head_sub.get("tenant_id")}, {"tenant_id": 1, "seats": 1})]
    rows, total = [], 0
    for s in subs:
        extra = max(0, seats_for_package(pkg, current=s.get("seats")) - inc)
        if extra:
            rows.append({"tenant_id": s.get("tenant_id"), "extra": extra, "amount": extra * rate})
            total += extra * rate
    return total, rows


async def recurring_net(db, sub: dict, pkg: dict | None, yearly: bool, base: int, ex: dict) -> int:
    """ΚΑΘΑΡΗ επαναλαμβανόμενη χρέωση μιας συνδρομής — μεμονωμένη ή κεντρικό δικτύου. ΕΝΑΣ ορισμός για
    bill_due, next_charge, start_renewal και παραστατικά (`base` = package_price, `ex` = recurring_extras)."""
    n = count(sub)
    if n <= 1:
        return int(base) + int(ex.get("total") or 0)
    seat_total, _ = await seats_cost(db, sub, pkg, yearly)
    return (int(base) + int(ex.get("total") or 0) - int(ex.get("seats") or 0)) * n + seat_total


# ── Φάση 3γ (01/12/2026): ένταξη ΥΠΑΡΧΟΝΤΟΣ φαρμακείου (γραμμένου ξεχωριστά) & αφαίρεση ΕΝΕΡΓΟΥ ───────────
# Ένταξη: την ορίζει η ΠΛΑΤΦΟΡΜΑ (adminpanel) — ποτέ ο πελάτης, αλλιώς θα «προσάρτιζε» ξένο φαρμακείο.
# Ισχύει στη ΛΗΞΗ της δικής του πληρωμένης περιόδου (καμία επιστροφή): τότε σταματά η δική του χρέωση, το
# κεντρικό πληρώνει αναλογικά έως τη δική του ανανέωση και από εκεί και πέρα το φαρμακείο είναι υποκατάστημα.
# Αφαίρεση ενεργού: ο owner τη ζητά· ισχύει στην επόμενη ανανέωση του δικτύου· το φαρμακείο λήγει (ό,τι
# ισχύει για κάθε ληγμένο φαρμακείο) και βγαίνει από το δίκτυο.

async def schedule_join(db, *, net: dict, tenant_id: str, by: str | None = None) -> dict:
    if tenant_id == net["head_tenant_id"] or any(s.get("tenant_id") == tenant_id for s in net["slots"]):
        raise NetworkError("already_in_network")
    t = await db["tenants"].find_one({"_id": tenant_id}, {"network_id": 1, "country": 1})
    if not t:
        raise NetworkError("tenant_not_found")
    if t.get("network_id"):
        raise NetworkError("in_other_network")
    sub = await db["subscriptions"].find_one({"tenant_id": tenant_id}) or {}
    end = sub.get("current_period_end")
    if end is not None and end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    at = end if (end and end > _now()) else _now()
    await db[COLL].update_one({"_id": net["_id"]}, {"$pull": {"pending_joins": {"tenant_id": tenant_id}}})
    await db[COLL].update_one({"_id": net["_id"]}, {"$push": {"pending_joins": {
        "tenant_id": tenant_id, "at": at, "requested_at": _now(), "by": by}}})
    return {"ok": True, "tenant_id": tenant_id, "effective_at": at}


async def apply_due_joins(db, now: datetime | None = None) -> int:
    """Beat (bill_due/expire_overdue, ΠΡΙΝ τις χρεώσεις): ό,τι έφτασε η ώρα του γίνεται υποκατάστημα."""
    from app.services import billing_service, invoice_service
    now = now or _now()
    done = 0
    async for net in db[COLL].find({"pending_joins.at": {"$lte": now}}):
        head_sub = await db["subscriptions"].find_one({"tenant_id": net["head_tenant_id"]}) or {}
        def _aw(d):
            return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d
        for j in [x for x in (net.get("pending_joins") or []) if _aw(x["at"]) <= now]:
            tid = j["tenant_id"]
            # αναλογική χρέωση του ΚΕΝΤΡΙΚΟΥ για ένα φαρμακείο έως τη δική του ανανέωση
            q = await expansion_quote(db, net["head_tenant_id"], 1)
            if q["gross_now"] > 0:
                res = await billing_service._charge_recurring(head_sub, q["gross_now"], net["head_tenant_id"])
                if not res.get("ok"):
                    continue                     # ξαναδοκιμάζει στο επόμενο πέρασμα· η ένταξη περιμένει
                t = await db["tenants"].find_one({"_id": tid}, {"name": 1, "company": 1}) or {}
                customer = (_customer(t.get("company") or {}, {}) if net.get("billing_mode") == "per_pharmacy"
                            else None)
                await invoice_service.create_for_payment(
                    tenant_id=net["head_tenant_id"], kind="extra", gross_cents=q["gross_now"],
                    description=(f"Ένταξη φαρμακείου «{t.get('name') or tid}» στο δίκτυο RxVision — αναλογικά "
                                 f"{q['remaining_days']} ημέρες"),
                    payment={"method": "card", "provider": res.get("provider"), "transaction_id": res.get("order_id")},
                    customer=customer, ref_suffix=f"#join-{tid}", lines=[{**ln, "qty": 1} for ln in q["lines"]])
            n = int(net["count"]) + 1
            await db[COLL].update_one({"_id": net["_id"]}, {
                "$push": {"slots": {"n": n, "tenant_id": tid, "status": "active", "activated_at": now, "joined": True}},
                "$pull": {"pending_joins": {"tenant_id": tid}}, "$set": {"count": n, "updated_at": now}})
            net["count"] = n
            await db["tenants"].update_one({"_id": tid}, {"$set": {"network_id": net["_id"], "network_role": "branch",
                                                                  "network_slot": n}})
            # η ΔΙΚΗ του χρέωση σταματά: καμία κάρτα, καθρέφτης του κεντρικού· κρατά τους χρήστες του
            await db["subscriptions"].update_one({"tenant_id": tid}, {
                "$set": {"network_head": net["head_tenant_id"], **_mirror_fields(head_sub)},
                "$unset": {"pending_renewal": "", "pending_change": "", "pending_charge": ""}})
            await db["subscriptions"].update_one({"tenant_id": net["head_tenant_id"]}, {"$set": {"network_count": n}})
            if net.get("owner_user_id"):
                await db["users"].update_one({"_id": net["owner_user_id"]}, {"$addToSet": {"tenant_ids": tid}})
            done += 1
        await sync_branches(db, net["head_tenant_id"])
    return done


async def schedule_remove(db, *, tenant_id: str, user: dict, branch_tid: str) -> dict:
    """Ο owner βγάζει ΕΝΕΡΓΟ φαρμακείο από το δίκτυο — από την επόμενη ανανέωση (ως τότε είναι πληρωμένο)."""
    net = await db[COLL].find_one({"head_tenant_id": tenant_id})
    if not net or not await can_manage(db, net, user):
        raise NetworkError("network_owner_only")
    if branch_tid == tenant_id or not any(s.get("tenant_id") == branch_tid for s in net["slots"]):
        raise NetworkError("not_a_branch")
    await db[COLL].update_one({"_id": net["_id"]}, {"$addToSet": {"pending_removals": branch_tid},
                                                    "$set": {"updated_at": _now()}})
    return {"ok": True, "branch": branch_tid}


async def cancel_remove(db, *, tenant_id: str, user: dict, branch_tid: str) -> dict:
    net = await db[COLL].find_one({"head_tenant_id": tenant_id})
    if not net or not await can_manage(db, net, user):
        raise NetworkError("network_owner_only")
    await db[COLL].update_one({"_id": net["_id"]}, {"$pull": {"pending_removals": branch_tid}})
    return {"ok": True}


async def _apply_removals(db, net: dict) -> bool:
    gone = set(net.get("pending_removals") or [])
    if not gone:
        return False
    now = _now()
    for tid in gone:
        # λήγει όπως κάθε φαρμακείο που δεν ανανέωσε· βγαίνει από το δίκτυο και από την πρόσβαση του owner
        await db["subscriptions"].update_one({"tenant_id": tid}, {
            "$set": {"status": "expired", "payment_status": "expired", "expired_at": now,
                     "current_period_end": now, "left_network_at": now},
            "$unset": {"network_head": ""}})
        await db["tenants"].update_one({"_id": tid}, {"$unset": {"network_id": "", "network_role": "",
                                                                 "network_slot": ""}})
        await db["users"].update_many({"tenant_ids": tid}, {"$pull": {"tenant_ids": tid}})
    keep = [s for s in sorted(net["slots"], key=lambda s: s["n"]) if s.get("tenant_id") not in gone]
    for i, s in enumerate(keep, start=1):
        s["n"] = i
    await db[COLL].update_one({"_id": net["_id"]}, {"$set": {"slots": keep, "count": len(keep), "updated_at": now},
                                                    "$unset": {"pending_removals": ""}})
    await db["subscriptions"].update_one({"tenant_id": net["head_tenant_id"]}, {"$set": {"network_count": len(keep)}})
    return True
