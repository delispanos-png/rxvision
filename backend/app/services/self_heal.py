"""Αυτοδιόρθωση πλατφόρμας (08/12/2026) — βλέπει, διορθώνει ό,τι είναι ασφαλές, φωνάζει για τα υπόλοιπα.

ΓΙΑΤΙ ΥΠΑΡΧΕΙ: η MongoDB του DB01 κατέρρευσε 52 φορές από τον Ιούνιο («Too many open files» →
WT_PANIC) και κανείς δεν το έμαθε· μετά από κάθε κατάρρευση οι οθόνες έκαναν 10–50″ (άδειο cache).
Ταυτόχρονα, ερωτήματα χωρίς ευρετήριο σάρωναν δεκάδες χιλιάδες έγγραφα χιλιάδες φορές τη μέρα.
Όλα ήταν ορατά στα logs· απλώς δεν τα κοιτούσε κανείς.

Τρία επίπεδα, ΣΚΟΠΙΜΑ ασύμμετρα:
  1. ΑΝΙΧΝΕΥΣΗ (κάθε 5′): επανεκκινήσεις μελών της βάσης, απόσταση από το όριο συνδέσεων,
     καθυστέρηση αντιγράφων, αργά ερωτήματα ανά «σχήμα», δίσκος κόμβων.
  2. ΑΥΤΟΜΑΤΗ ΔΙΟΡΘΩΣΗ — ΜΟΝΟ ασφαλή & αναστρέψιμα:
       · ευρετήριο για επαναλαμβανόμενο αργό ερώτημα (με φρένα, βλ. `IDX_*`), αφαιρείται με ένα κλικ
       · καθάρισμα docker (prune) σε app κόμβο με γεμάτο δίσκο (μέσω της ουράς ops_commands)
  3. ΕΙΔΟΠΟΙΗΣΗ — ό,τι ΔΕΝ κάνει ποτέ μόνος του: επανεκκίνηση βάσης, ρυθμίσεις servers, κώδικας.
     Κρίσιμα → SMS ιδιοκτήτη + email· τα υπόλοιπα email. Όλα στη σελίδα «Αυτοδιόρθωση».

PII: από τα ερωτήματα κρατάμε ΜΟΝΟ ονόματα πεδίων και τελεστές (το «σχήμα»), ΠΟΤΕ τιμές.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

EVENTS = "selfheal_events"
STATE = "selfheal_state"
STATS = "selfheal_query_stats"
AUTO_IDX = "selfheal_indexes"

DB_NAME_PREFIX = "rxvision."

# ── Κατώφλια (μετρημένα πάνω στη βάση 08/12/2026) ─────────────────────────────────────────────
SLOWMS = 200                    # ό,τι ξεπερνά → system.profile
PROFILE_SIZE = 16 * 1024 * 1024  # capped system.profile (το default 1MB γυρίζει σε λεπτά)
CONN_WARN = 0.70                # συνδέσεις / (συνδέσεις + διαθέσιμες) — ΠΡΟΕΙΔΟΠΟΙΗΣΗ πριν το όριο
LAG_WARN_S = 60                 # καθυστέρηση αντιγράφου
DISK_PRUNE_PCT = 80             # app κόμβος → αυτόματο prune
PRUNE_COOLDOWN = timedelta(hours=6)

# ── Φρένα αυτόματων ευρετηρίων ───────────────────────────────────────────────────────────────
IDX_MIN_RUNS = 20               # φορές/ημέρα για το ίδιο σχήμα
IDX_MIN_MS = 10_000             # συνολικός χρόνος/ημέρα
IDX_MIN_RATIO = 500             # έγγραφα που εξετάστηκαν ανά επιστρεφόμενο
IDX_MAX_FIELDS = 4
IDX_PER_COLL_PER_DAY = 1
IDX_PER_DAY = 3
IDX_MAX_PER_COLL = 30
IDX_DENY = {"system.profile", EVENTS, STATE, STATS, AUTO_IDX, "audit_logs"}

_RANGE = {"$gt", "$gte", "$lt", "$lte"}
_EQ = {"$eq", "$in"}


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    if d is not None and d.tzinfo is None:
        return d.replace(tzinfo=timezone.utc)
    return d


# ══ 1. Σχήμα ερωτήματος (καθαρές συναρτήσεις — τεστάρονται χωρίς βάση) ══════════════════════

def _classify(v: Any) -> str:
    if not isinstance(v, dict) or not v:
        return "eq"
    ops = set(v)
    if not all(k.startswith("$") for k in ops):
        return "eq"                      # υπο-έγγραφο ως τιμή ισότητας
    if ops <= _EQ:
        return "eq"
    if ops <= _RANGE:
        return "range"
    return "other"                        # $ne/$exists/$regex/$nin/$not → δεν οδηγεί ευρετήριο


def _flatten(flt: dict) -> tuple[dict[str, str], bool]:
    """{πεδίο: eq|range|other} + αν υπάρχει κάτι πολύπλοκο ($or/$expr/$text…)."""
    out: dict[str, str] = {}
    complex_ = False
    for k, v in (flt or {}).items():
        if k == "$and" and isinstance(v, list):
            for sub in v:
                o, c = _flatten(sub if isinstance(sub, dict) else {})
                complex_ |= c
                for f, cls in o.items():
                    out[f] = "eq" if "eq" in (cls, out.get(f)) else cls
        elif k.startswith("$"):
            complex_ = True
        else:
            out[k] = _classify(v)
    return out, complex_


def extract(entry: dict) -> dict | None:
    """Από εγγραφή system.profile → {coll, op, fields, complex, sort, ms, docs, ret, plan}."""
    ns = str(entry.get("ns") or "")
    if not ns.startswith(DB_NAME_PREFIX):
        return None
    coll = ns[len(DB_NAME_PREFIX):]
    if coll.startswith("system.") or coll in IDX_DENY or coll == "$cmd":
        return None
    op = entry.get("op")
    cmd = entry.get("command") or {}
    flt: dict | None = None
    sort: dict | None = None
    kind = op
    if op == "query":
        flt, sort, kind = cmd.get("filter") or {}, cmd.get("sort"), "find"
    elif op in ("update", "remove"):
        flt = cmd.get("q") or entry.get("query") or {}
    elif op == "command":
        if "aggregate" in cmd:
            kind = "aggregate"
            pipe = cmd.get("pipeline") or []
            flt = next((s["$match"] for s in pipe if isinstance(s, dict) and "$match" in s), None)
            if flt is None:
                return None              # χωρίς $match δεν υπάρχει ευρετήριο να βοηθήσει
        elif "count" in cmd or "distinct" in cmd:
            kind = "count" if "count" in cmd else "distinct"
            flt = cmd.get("query") or {}
        else:
            return None
    else:
        return None                      # getmore/insert κ.λπ.
    fields, cx = _flatten(flt if isinstance(flt, dict) else {})
    return {"coll": coll, "op": kind, "fields": fields, "complex": cx,
            "sort": list((sort or {}).keys())[:2] if isinstance(sort, dict) else [],
            "ms": int(entry.get("millis") or 0), "docs": int(entry.get("docsExamined") or 0),
            "ret": int(entry.get("nreturned") or entry.get("nMatched") or 0),
            "plan": str(entry.get("planSummary") or "")[:120]}


def shape_id(x: dict) -> str:
    sig = "|".join([x["coll"], x["op"], ",".join(f"{k}:{v}" for k, v in sorted(x["fields"].items())),
                    ",".join(x["sort"]), "cx" if x["complex"] else ""])
    return hashlib.sha1(sig.encode()).hexdigest()[:16]


def propose_keys(fields: dict[str, str], sort: list[str] | None = None) -> list[tuple[str, int]]:
    """Ισότητες πρώτα (tenant_id πρώτο), μετά ταξινόμηση, μετά ΕΝΑ εύρος (κανόνας ESR)."""
    eq = sorted(f for f, c in fields.items() if c == "eq")
    if "tenant_id" in eq:
        eq.remove("tenant_id")
        eq.insert(0, "tenant_id")
    keys = [(f, 1) for f in eq]
    for f in sort or []:
        if f not in dict(keys):
            keys.append((f, 1))
    rng = sorted(f for f, c in fields.items() if c == "range" and f not in dict(keys))
    if rng:
        keys.append((rng[0], 1))
    return keys[:IDX_MAX_FIELDS]


def covered(proposed: list[tuple[str, int]], existing: list[list[tuple[str, Any]]]) -> bool:
    """Ήδη υπάρχει ευρετήριο που αρχίζει με τα ίδια πεδία (κατεύθυνση αδιάφορη για ισότητες)."""
    want = [f for f, _ in proposed]
    for keys in existing:
        have = [f for f, _ in keys]
        if have[:len(want)] == want:
            return True
    return False


def is_candidate(stat: dict) -> bool:
    if stat.get("complex"):
        return False
    if stat.get("n", 0) < IDX_MIN_RUNS or stat.get("ms", 0) < IDX_MIN_MS:
        return False
    ratio = stat.get("docs", 0) / max(stat.get("ret", 0), 1)
    return "COLLSCAN" in (stat.get("plan") or "") or ratio >= IDX_MIN_RATIO


def index_name(keys: list[tuple[str, int]]) -> str:
    return "auto_" + "_".join(f"{f.replace('.', '-')}_{d}" for f, d in keys)


# ══ 2. Ειδοποιήσεις & καταγραφή ═════════════════════════════════════════════════════════════

async def record(db, kind: str, severity: str, title: str, detail: str = "", *,
                 action: str | None = None, data: dict | None = None) -> None:
    await db[EVENTS].insert_one({"at": _now(), "kind": kind, "severity": severity, "title": title,
                                 "detail": detail, "action": action, "data": data or {}})


async def notify(db, sig: str, severity: str, text: str, *, throttle_h: float = 6) -> bool:
    """critical → SMS + email · warn/info → email. Μία φορά ανά `throttle_h` ανά υπογραφή.
    Αποτυχία email/SMS ΔΕΝ καταπίνεται σιωπηλά: γράφεται γεγονός (βλ. alert-blindness)."""
    now = _now()
    key = {"_id": f"selfheal:{sig}"}
    last = await db["ops_alerts"].find_one(key)
    lt = _aware((last or {}).get("ts"))
    if lt and now - lt < timedelta(hours=throttle_h):
        return False
    await db["ops_alerts"].update_one(key, {"$set": {"ts": now, "msg": text}}, upsert=True)
    failed: list[str] = []
    try:
        from app.services import mailer
        admins = [a["email"] async for a in db["platform_admins"].find({}, {"email": 1}) if a.get("email")]
        if admins:
            html = (f"<h3>🩺 RxVision — Αυτοδιόρθωση</h3><p>{text}</p>"
                    "<p style='color:#888;font-size:12px'>adminpanel → Αυτοδιόρθωση</p>")
            res = await mailer.send_bulk(admins, "🩺 RxVision — Αυτοδιόρθωση", html)
            if isinstance(res, dict) and res.get("failed"):
                failed.append("email")
    except Exception as exc:  # noqa: BLE001
        failed.append(f"email:{type(exc).__name__}")
    if severity == "critical":
        try:
            from app.services.comms import admin_alert
            await admin_alert(f"RxVision: {text}")
        except Exception as exc:  # noqa: BLE001
            failed.append(f"sms:{type(exc).__name__}")
    if failed:
        await record(db, "notify_failed", "warn", "Η ειδοποίηση δεν έφυγε", ", ".join(failed),
                     data={"sig": sig})
    return True


# ══ 3. Έλεγχοι ═════════════════════════════════════════════════════════════════════════════

async def check_members(db, admin) -> dict:
    """Επανεκκίνηση = uptime μικρότερο από την προηγούμενη μέτρηση. Αυτό δεν το έπιανε τίποτα."""
    rs = await admin.command("replSetGetStatus")
    st = await db[STATE].find_one({"_id": "members"}) or {}
    prev = st.get("uptime") or {}
    now = _now()
    primary_op = next((m.get("optimeDate") for m in rs["members"] if m.get("stateStr") == "PRIMARY"), None)
    out: dict = {"members": []}
    uptimes: dict = {}
    for m in rs["members"]:
        name, up = m.get("name"), int(m.get("uptime") or 0)
        uptimes[name.replace(".", "_")] = up
        lag = None
        if primary_op and m.get("optimeDate"):
            lag = max(0, int((_aware(primary_op) - _aware(m["optimeDate"])).total_seconds()))
        out["members"].append({"name": name, "state": m.get("stateStr"), "health": m.get("health"),
                               "uptime_s": up, "lag_s": lag})
        old = prev.get(name.replace(".", "_"))
        if old is not None and up + 600 < old:   # +10′ ανοχή για τη συχνότητα του ελέγχου
            await record(db, "db_restart", "critical", f"Η βάση {name} επανεκκινήθηκε",
                         f"Χρόνος λειτουργίας {old // 60}′ → {up // 60}′. Ψάξε «Fatal assertion» στο log του κόμβου.",
                         data={"member": name})
            await notify(db, f"db-restart-{name}", "critical",
                         f"Η βάση {name} επανεκκινήθηκε μόνη της (κατάρρευση). Δες το log του κόμβου.",
                         throttle_h=1)
        if m.get("health") == 0:
            await notify(db, f"db-down-{name}", "critical", f"Το μέλος της βάσης {name} δεν απαντά.", throttle_h=1)
        if lag is not None and lag > LAG_WARN_S:
            await notify(db, f"db-lag-{name}", "warn", f"Το αντίγραφο {name} καθυστερεί {lag}″ πίσω από τον κύριο.")
    await db[STATE].update_one({"_id": "members"}, {"$set": {"uptime": uptimes, "at": now}}, upsert=True)
    return out


async def check_connections(db, admin) -> dict:
    s = await admin.command("serverStatus")
    c = s.get("connections") or {}
    cur, avail = int(c.get("current") or 0), int(c.get("available") or 0)
    ratio = cur / max(cur + avail, 1)
    if ratio >= CONN_WARN:
        await record(db, "db_connections", "critical", "Η βάση πλησιάζει το όριο συνδέσεων",
                     f"{cur} από {cur + avail} ({ratio:.0%}). Στο όριο η βάση καταρρέει.")
        await notify(db, "db-connections", "critical",
                     f"Η βάση έχει {cur}/{cur + avail} συνδέσεις ({ratio:.0%}). Στο όριο καταρρέει — έλεγξε ulimit/συνδέσεις.",
                     throttle_h=2)
    return {"current": cur, "available": avail, "ratio": round(ratio, 3)}


async def ensure_profiler(db) -> None:
    """Ο profiler ζει ΑΝΑ κόμβο και χάνεται σε επανεκκίνηση/εναλλαγή κύριου → ξαναοπλίζεται κάθε φορά."""
    st = await db.command({"profile": -1})
    try:
        cs = await db.command("collStats", "system.profile")
        small = int(cs.get("maxSize") or 0) < PROFILE_SIZE
    except Exception:  # noqa: BLE001 — δεν υπάρχει ακόμη
        small = True
    if small:
        await db.command({"profile": 0})
        try:
            await db["system.profile"].drop()
        except Exception:  # noqa: BLE001
            pass
        await db.create_collection("system.profile", capped=True, size=PROFILE_SIZE)
        st = {"was": 0}
    if st.get("was") != 1 or st.get("slowms") != SLOWMS:
        await db.command({"profile": 1, "slowms": SLOWMS})


async def collect_slow(db) -> int:
    """system.profile → ημερήσια στατιστικά ανά σχήμα (ΜΟΝΟ πεδία/τελεστές, ποτέ τιμές)."""
    cur_doc = await db[STATE].find_one({"_id": "profile_cursor"}) or {}
    since = _aware(cur_doc.get("ts")) or (_now() - timedelta(minutes=10))
    last = since
    n = 0
    day = _now().strftime("%Y-%m-%d")
    async for e in db["system.profile"].find({"ts": {"$gt": since}}).sort("ts", 1).limit(5000):
        if e.get("ts"):
            last = max(last, _aware(e["ts"]))
        x = extract(e)
        if not x:
            continue
        sid = shape_id(x)
        await db[STATS].update_one(
            {"_id": f"{day}:{sid}"},
            {"$setOnInsert": {"day": day, "shape": sid, "coll": x["coll"], "op": x["op"],
                              "fields": x["fields"], "complex": x["complex"], "sort": x["sort"]},
             "$inc": {"n": 1, "ms": x["ms"], "docs": x["docs"], "ret": x["ret"]},
             "$max": {"max_ms": x["ms"]}, "$set": {"plan": x["plan"], "last_at": e.get("ts")}},
            upsert=True)
        n += 1
    await db[STATE].update_one({"_id": "profile_cursor"}, {"$set": {"ts": last}}, upsert=True)
    return n


async def auto_index(db) -> list[str]:
    """Φτιάχνει ευρετήριο για τα επαναλαμβανόμενα αργά σχήματα — με φρένα. Αν ήδη υπάρχει ευρετήριο
    και παραμένει αργό, το πρόβλημα είναι στον κώδικα → ειδοποίηση, όχι αυτόματη ενέργεια."""
    now = _now()
    day = now.strftime("%Y-%m-%d")
    made: list[str] = []
    today_total = await db[AUTO_IDX].count_documents({"created_at": {"$gte": now - timedelta(days=1)}})
    async for st in db[STATS].find({"day": day}).sort("ms", -1).limit(30):
        if not is_candidate(st):
            continue
        coll = st["coll"]
        if coll in IDX_DENY:
            continue
        keys = propose_keys(st.get("fields") or {}, st.get("sort") or [])
        if not keys:
            continue
        info = await db[coll].index_information()
        existing = [list(v["key"]) for v in info.values()]
        if covered(keys, existing):
            await notify(db, f"slow-covered-{st['shape']}", "warn",
                         f"Αργό ερώτημα στο {coll} ({st['n']} φορές, {st['ms'] // 1000}″ σήμερα) ΠΑΡΟΤΙ υπάρχει "
                         f"ευρετήριο — θέλει αλλαγή κώδικα (πεδία: {', '.join(st.get('fields') or {})}).",
                         throttle_h=24)
            continue
        if (today_total >= IDX_PER_DAY or len(info) >= IDX_MAX_PER_COLL
                or await db[AUTO_IDX].count_documents(
                    {"coll": coll, "created_at": {"$gte": now - timedelta(days=1)}}) >= IDX_PER_COLL_PER_DAY):
            continue
        name = index_name(keys)
        try:
            await db[coll].create_index(keys, name=name)
        except Exception as exc:  # noqa: BLE001
            await record(db, "auto_index_failed", "warn", f"Αποτυχία ευρετηρίου {name}", str(exc)[:300])
            continue
        evidence = {k: st.get(k) for k in ("n", "ms", "docs", "ret", "max_ms", "plan", "op")}
        await db[AUTO_IDX].update_one({"_id": f"{coll}.{name}"}, {"$set": {
            "coll": coll, "name": name, "keys": [list(k) for k in keys], "shape": st["shape"],
            "evidence": evidence, "created_at": now, "status": "active"}}, upsert=True)
        await record(db, "auto_index", "info", f"Νέο ευρετήριο {coll}.{name}",
                     f"{st['n']} ερωτήματα, {st['ms'] // 1000}″ σήμερα, {st['docs']:,} έγγραφα εξετάστηκαν.",
                     action="create_index", data={"coll": coll, "name": name})
        await notify(db, f"auto-index-{coll}-{name}", "info",
                     f"Δημιούργησα αυτόματα ευρετήριο {coll}.{name} για αργό ερώτημα ({st['n']} φορές, "
                     f"{st['ms'] // 1000}″ σήμερα). Αφαιρείται από τη σελίδα Αυτοδιόρθωση.", throttle_h=24)
        made.append(name)
        today_total += 1
    return made


async def verify_indexes(db) -> None:
    """Ένα αυτόματο ευρετήριο που δεν βοήθησε σε 24ω ΔΕΝ μένει αθόρυβο."""
    now = _now()
    async for ix in db[AUTO_IDX].find({"status": "active", "created_at": {"$lte": now - timedelta(days=1)}}):
        day = now.strftime("%Y-%m-%d")
        st = await db[STATS].find_one({"_id": f"{day}:{ix['shape']}"})
        ev = ix.get("evidence") or {}
        before = (ev.get("docs") or 0) / max(ev.get("n") or 1, 1)
        after = ((st or {}).get("docs") or 0) / max((st or {}).get("n") or 1, 1)
        if st is None or after <= before / 5:
            await db[AUTO_IDX].update_one({"_id": ix["_id"]}, {"$set": {"status": "effective", "verified_at": now}})
        else:
            await db[AUTO_IDX].update_one({"_id": ix["_id"]}, {"$set": {"status": "ineffective", "verified_at": now}})
            await notify(db, f"auto-index-noeffect-{ix['_id']}", "warn",
                         f"Το αυτόματο ευρετήριο {ix['_id']} δεν βελτίωσε το ερώτημα — εξέτασε αφαίρεση.",
                         throttle_h=24)


async def check_disks(db) -> None:
    now = _now()
    async for m in db["node_metrics"].find({}):
        node = m.get("node") or m.get("_id")
        pct = float(m.get("disk_pct") or 0)
        if not node or pct < DISK_PRUNE_PCT:
            continue
        if "DB" in str(node):
            # Δεν υπάρχει ops-agent στους DB κόμβους — ειδοποίηση μόνο.
            await notify(db, f"disk-{node}", "critical", f"Ο δίσκος του {node} έφτασε {pct:.0f}%.", throttle_h=6)
            continue
        recent = await db["ops_commands"].find_one({"type": "prune", "node": node,
                                                    "requested_at": {"$gte": now - PRUNE_COOLDOWN}})
        if recent:
            continue
        await db["ops_commands"].insert_one({"type": "prune", "node": node, "status": "pending",
                                             "requested_at": now, "requested_by": "selfheal"})
        await record(db, "auto_prune", "info", f"Καθάρισμα δίσκου στον {node}",
                     f"Ο δίσκος ήταν {pct:.0f}% — αυτόματο prune (παλιές εκδόσεις, cache, logs).", action="prune")
        await notify(db, f"disk-prune-{node}", "info",
                     f"Ο δίσκος του {node} έφτασε {pct:.0f}% — έγινε αυτόματο καθάρισμα.", throttle_h=6)


async def run(db, admin) -> dict:
    """Ένας κύκλος. Κάθε έλεγχος απομονωμένος: η αποτυχία ενός δεν σταματά τους υπόλοιπους."""
    out: dict = {}
    steps = [("members", lambda: check_members(db, admin)),
             ("connections", lambda: check_connections(db, admin)),
             ("profiler", lambda: ensure_profiler(db)),
             ("slow", lambda: collect_slow(db)),
             ("indexes", lambda: auto_index(db)),
             ("verify", lambda: verify_indexes(db)),
             ("disks", lambda: check_disks(db))]
    for name, fn in steps:
        try:
            out[name] = await fn()
        except Exception as exc:  # noqa: BLE001
            logger.warning("selfheal %s: %s", name, exc)
            out[name] = {"error": type(exc).__name__}
    await db[STATE].update_one({"_id": "last_run"}, {"$set": {"at": _now(), "result": _jsonable(out)}},
                               upsert=True)
    return out


def _jsonable(v: Any) -> Any:
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_jsonable(x) for x in v]
    if isinstance(v, int | float | str | bool) or v is None:
        return v
    return str(v)
