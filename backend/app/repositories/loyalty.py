"""Customer loyalty — rewards chronic patients for ADHERENCE to their repeat prescriptions.

The gauge is the repeat-chain compliance already computed by Patient Intelligence: every on-time
refill earns points (deterministic, derived from immutable execution history), points convert to a
€ wallet the patient spends at the counter (services / παραφάρμακα). Redemptions + manual
adjustments are the only stored events (`loyalty_ledger`); earnings are always recomputed from
history so there is no double-award risk.
"""
from __future__ import annotations

import secrets
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from bson import ObjectId

from app.repositories.base import BaseRepository, jsonsafe
from app.repositories.patient_intelligence import PatientIntelligenceRepository
from app.utils.masking import mask_rows


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _parse_day(s) -> datetime | None:
    """«YYYY-MM-DD» → aware datetime (UTC midnight). Ανθεκτικό — None αν δεν παρσάρεται."""
    if isinstance(s, datetime):
        return s if s.tzinfo else s.replace(tzinfo=timezone.utc)
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except Exception:  # noqa: BLE001
        return None


def _campaign_pct(dt: datetime, campaigns: list[dict]) -> int:
    """Πολλαπλασιαστής % που ισχύει για εκτέλεση στην ημερομηνία dt (πρώτη καμπάνια που ταιριάζει,
    αλλιώς 100). Καμπάνιες: [{start,end,multiplier_pct}] με ημερομηνίες «YYYY-MM-DD» (inclusive)."""
    if not campaigns:
        return 100
    d = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    for c in campaigns:
        st, en = _parse_day(c.get("start")), _parse_day(c.get("end"))
        if st and en and st <= d <= en + timedelta(days=1):
            return int(c.get("multiplier_pct", 100) or 100)
    return 100


DEFAULT_CONFIG = {
    "enabled": False,
    "points_per_refill": 10,     # points earned per on-time repeat refill
    "cents_per_point": 5,        # € value of one point (cents) → 10pts = 0.50€
    "min_redeem_cents": 100,     # smallest redemption (1.00€)
    # Πολιτική εξαργύρωσης πόντων στο ΚΑΛΑΘΙ (πύλη) — παραμετρικό ανά φαρμακείο:
    #   "any"          → επιτρέπεται σε κάθε καλάθι (πόντοι πάντα μόνο στην αξία μη-συνταγογραφούμενων)
    #   "non_rx_only"  → ΜΟΝΟ αν το καλάθι ΔΕΝ έχει καθόλου συνταγογραφούμενα (όχι rx-only, όχι μικτό)
    #   "off"          → ΠΟΤΕ στο καλάθι· οι πόντοι εξαργυρώνονται μόνο σε δώρα/υπηρεσίες στο φαρμακείο
    "redeem_cart_policy": "any",
    "welcome_cents": 0,          # optional signup credit (cents) — applied as an adjust on first read
    # Med-intake adherence rewards — PHARMACIST-ONLY opt-in, OFF by default (points cost real €).
    "adherence_points_enabled": False,
    "adherence_rule": "per_day",     # WHEN points are earned: per_med | per_day | full_day
    "points_per_adherence": 1,       # points per earning event (per the rule)
    "adherence_streak_bonus": 5,     # extra points each 7-day streak (per_day/full_day only)
    # Tier multipliers — higher tiers EARN MORE per refill (opt-in, OFF by default). Values are
    # percentages (100 = ×1.0). The tier ladder itself stays on BASE points, so the multiplier is a
    # pure wallet perk that never feeds back into the tier calculation (no runaway loop).
    "tier_multipliers_enabled": False,
    "tier_multipliers": {"Bronze": 100, "Silver": 110, "Gold": 125, "Platinum": 150},
    # Καμπάνιες διπλών πόντων — εκτελέσεις μέσα στο χρονικό παράθυρο κερδίζουν ×multiplier_pct/100.
    # Λίστα {name, start:"YYYY-MM-DD", end:"YYYY-MM-DD", multiplier_pct}. Κενή = καμία.
    "campaigns": [],
    # Λήξη πόντων — μόνο εκτελέσεις εντός κυλιόμενου παραθύρου N μηνών κερδίζουν (0 = ποτέ).
    "points_expire_months": 0,
    # Referral «σύστησε φίλο» — bonus στον συστήνοντα + έξτρα welcome στον νέο (opt-in).
    "referral_enabled": False,
    "referral_referrer_cents": 500,     # bonus στον πελάτη που έφερε τον φίλο
    "referral_referred_cents": 300,     # έξτρα welcome στον νέο πελάτη (πάνω από welcome_cents)
    # ΠΟΝΤΟΙ ΑΠΟ ΤΟ ΤΑΜΕΙΟ (καλάθια που στέλνει το εμπορικό πρόγραμμα μέσω API συνεργατών).
    # OFF εξ ορισμού: οι πόντοι κοστίζουν πραγματικά € στο φαρμακείο — δεν τους ενεργοποιεί κανείς
    # άλλος εκτός από τον φαρμακοποιό. Το ποσοστό εφαρμόζεται ΜΟΝΟ στην αξία μη-συνταγογραφούμενων
    # (ΜΗ.ΣΥ.ΦΑ., παραφάρμακα, υπηρεσίες) — τα συνταγογραφούμενα έχουν κρατική διατίμηση.
    "pos_earn_enabled": False,
    "pos_earn_pct": 2,               # 2% της αξίας μη-συνταγογραφούμενων → πορτοφόλι
    # Δώρο γενεθλίων — bonus πόντων τον μήνα των γενεθλίων (από ωμό ΑΜΚΑ λογαριασμού· opt-in).
    "birthday_enabled": False,
    "birthday_bonus_cents": 500,
    # ── Loyalty v3 (03/12/2026, services/loyalty_program.py) ──
    "source_mode": "executions",         # executions | executions_and_sales (ανοίγει τη μηχανή προσφορών)
    "rx_earning_enabled": False,         # απονομή ΚΑΙ από αγορά φαρμάκου — απόφαση/ευθύνη φαρμακοποιού
    "stacking_policy": "stack_all",      # stack_all | best_only | priority (σειρά προσφορών)
}
_ENUMS = {"source_mode": ("executions", "executions_and_sales"),
          "stacking_policy": ("stack_all", "best_only", "priority"),
          "adherence_rule": ("per_med", "per_day", "full_day"),
          "redeem_cart_policy": None}

# lifetime-points tiers (the «πιστότητα» ladder)
TIERS = [(0, "Bronze"), (400, "Silver"), (1000, "Gold"), (2500, "Platinum")]

DEFAULT_TERMS = (
    "ΟΡΟΙ ΣΥΜΜΕΤΟΧΗΣ ΣΤΟ ΠΡΟΓΡΑΜΜΑ ΕΠΙΒΡΑΒΕΥΣΗΣ\n\n"
    "1. Η συμμετοχή είναι προαιρετική και δωρεάν.\n"
    "2. Πόντοι συγκεντρώνονται με τη συνεπή εκτέλεση των επαναλαμβανόμενων συνταγών σας.\n"
    "3. Οι πόντοι εξαργυρώνονται σε προϊόντα, υπηρεσίες ή έκπτωση, αποκλειστικά στο φαρμακείο.\n"
    "4. Οι πόντοι δεν μετατρέπονται σε μετρητά και δεν μεταβιβάζονται.\n"
    "5. Το φαρμακείο διατηρεί το δικαίωμα τροποποίησης των όρων με προηγούμενη ενημέρωση.\n"
    "6. Τα δεδομένα σας χρησιμοποιούνται μόνο για τη λειτουργία του προγράμματος (GDPR).\n"
    "7. Μπορείτε να αποχωρήσετε οποτεδήποτε με αίτημά σας στο φαρμακείο."
)


def _tier_info(points: int) -> dict:
    tier = TIERS[0][1]
    nxt_name, nxt_at = None, None
    for at, name in TIERS:
        if points >= at:
            tier = name
        else:
            nxt_name, nxt_at = name, at
            break
    cur_at = max((at for at, _ in TIERS if points >= at), default=0)
    return {
        "tier": tier, "next_tier": nxt_name, "next_at": nxt_at,
        "to_next": (nxt_at - points) if nxt_at else 0,
        "progress_pct": round((points - cur_at) / (nxt_at - cur_at) * 100) if nxt_at and nxt_at > cur_at else 100,
    }


class LoyaltyRepository(BaseRepository):
    collection_name = "loyalty_ledger"

    # ── Κύπρος (ΓεΣΥ) ───────────────────────────────────────────────────────
    # Ίδιο πρόγραμμα, ίδιοι κανόνες, ίδιο πορτοφόλι. Αλλάζει ΜΟΝΟ η πηγή: μέλος = η «καρτέλα πύλης»
    # (`cy_portal`) του πελάτη, πόντοι = εκτελέσεις ΓεΣΥ (`cy_dispensings`), συνέπεια = ο ορισμός
    # των αλυσίδων ΓεΣΥ (`services/cy/chains.adherence`). Ελληνικό φαρμακείο → None, καμία αλλαγή.
    async def _cy_map(self) -> dict[str, str] | None:
        if not hasattr(self, "_cy_cache"):
            t = await self._db["tenants"].find_one({"_id": self.tenant_id}, {"country": 1})
            if ((t or {}).get("country") or "GR").upper() != "CY":
                self._cy_cache = None
            else:
                self._cy_cache = {str(r["_id"]): r["cy_pseudo_id"] async for r in self._db["patients_anonymized"].find(
                    {"tenant_id": self.tenant_id, "source": "cy_portal"}, {"cy_pseudo_id": 1})}
        return self._cy_cache

    async def _cy_chain_analysis(self, cy: dict[str, str]) -> dict:
        from datetime import datetime as _dt

        from app.services.cy import chains as cych
        today = _dt.now(tz=cych.TZ).date()
        by_pseudo: dict[str, list] = defaultdict(list)
        for c in await cych.chains(self.tenant_id, today=today, match={"patient_ref": {"$in": list(cy.values())}}):
            by_pseudo[c["patient_ref"]].append(c)
        out: dict = {}
        for shell, pseudo in cy.items():
            cs = by_pseudo.get(pseudo, [])
            a = cych.adherence(cs, today)
            out[ObjectId(shell)] = {"chains": len(cs), "compliance": a["compliance"], "expected": a["missed"],
                                    "available": sum(1 for c in cs if c["status"] in ("soon", "late"))}
        return out

    async def _cy_refills(self, cy: dict[str, str], enrolled: dict, campaigns: list, cutoff) -> dict:
        from app.repositories.cy import CyDispensingRepository
        out: dict = defaultdict(lambda: {"n": 0, "wsum_pct": 0})
        shell_of = {cy[r]: r for r in enrolled if r in cy}
        if not shell_of:
            return out
        rows = await CyDispensingRepository(tenant_id=self.tenant_id).aggregate([
            {"$match": {"patient_ref": {"$in": list(shell_of)}}},
            {"$project": {"_id": 0, "patient_ref": 1, "dispensed_at": 1}}])
        for e in rows:
            ref = shell_of[e["patient_ref"]]
            ex, en = e.get("dispensed_at"), enrolled.get(ref)
            if isinstance(ex, str):
                ex = datetime.fromisoformat(ex)
            if not (ex and en):
                continue
            exa = ex if ex.tzinfo else ex.replace(tzinfo=timezone.utc)
            ena = en if getattr(en, "tzinfo", None) else en.replace(tzinfo=timezone.utc)
            if exa < ena or (cutoff and exa < cutoff):
                continue
            out[ref]["n"] += 1
            out[ref]["wsum_pct"] += _campaign_pct(exa, campaigns)
        return out

    # ── config ──────────────────────────────────────────────────────────────
    async def config(self) -> dict:
        doc = await self._db["loyalty_config"].find_one({"tenant_id": self.tenant_id}) or {}
        out = {k: (doc[k] if doc.get(k) is not None else DEFAULT_CONFIG[k]) for k in DEFAULT_CONFIG}
        out["terms"] = doc.get("terms") or DEFAULT_TERMS
        # ποιος αποδέχτηκε την ευθύνη της απονομής από φάρμακα, και πότε (καταγραφή — loyalty v3)
        out["rx_earning_accepted"] = doc.get("rx_earning_accepted")
        return out

    _BOOL_KEYS = {"enabled", "adherence_points_enabled", "tier_multipliers_enabled",
                  "referral_enabled", "birthday_enabled", "pos_earn_enabled", "rx_earning_enabled"}
    _STR_KEYS = {"adherence_rule", "redeem_cart_policy", "source_mode", "stacking_policy"}
    _DICT_KEYS = {"tier_multipliers"}
    _LIST_KEYS = {"campaigns"}

    async def save_config(self, cfg: dict) -> dict:
        clean = {}
        for k in DEFAULT_CONFIG:
            if k in cfg and cfg[k] is not None:
                if k in self._BOOL_KEYS:
                    clean[k] = bool(cfg[k])
                elif k in self._STR_KEYS:
                    allowed = _ENUMS.get(k)
                    if allowed and str(cfg[k]) not in allowed:
                        continue                          # άγνωστη τιμή → κρατά την παλιά
                    clean[k] = str(cfg[k])
                elif k in self._DICT_KEYS:
                    # tier_multipliers: keep only known tiers, clamp 0–1000% (int)
                    src = cfg[k] if isinstance(cfg[k], dict) else {}
                    clean[k] = {name: max(0, min(1000, int(src.get(name, DEFAULT_CONFIG[k][name]))))
                                for _, name in TIERS}
                elif k in self._LIST_KEYS:
                    clean[k] = self._clean_campaigns(cfg[k])
                elif k == "pos_earn_pct":
                    # Φρένο σε λάθος πληκτρολόγηση: «20» αντί «2» είναι ακριβό, «200» καταστροφικό.
                    clean[k] = max(0, min(100, int(cfg[k])))
                else:
                    clean[k] = max(0, int(cfg[k]))
        if "terms" in cfg and cfg["terms"] is not None:
            clean["terms"] = str(cfg["terms"])[:5000]
        await self._db["loyalty_config"].update_one(
            {"tenant_id": self.tenant_id},
            {"$set": {**clean, "tenant_id": self.tenant_id, "updated_at": _now()}}, upsert=True)
        return await self.config()

    @staticmethod
    def _clean_campaigns(raw) -> list[dict]:
        """Καθάρισμα λίστας καμπανιών: κράτα μόνο έγκυρες εγγραφές {name,start,end,multiplier_pct}."""
        out: list[dict] = []
        for c in (raw or [])[:50]:
            if not isinstance(c, dict):
                continue
            start, end = _parse_day(c.get("start")), _parse_day(c.get("end"))
            if not start or not end or end < start:
                continue
            out.append({
                "name": str(c.get("name") or "")[:80],
                "start": start.strftime("%Y-%m-%d"),
                "end": end.strftime("%Y-%m-%d"),
                "multiplier_pct": max(0, min(1000, int(c.get("multiplier_pct", 200) or 200))),
            })
        return out

    async def balances_for_refs(self, refs) -> dict:
        """{patient_ref: {points, balance_cents}} για συγκεκριμένους ασθενείς με ΘΕΤΙΚΟ υπόλοιπο.
        Μία δόμηση όλων των μελών & φιλτράρισμα (για τη λίστα υπολοίπων θανόντων)."""
        want = {str(r) for r in refs}
        if not want:
            return {}
        cfg = await self.config()
        members = await self._build_members(cfg)
        return {m["patient_ref"]: {"points": m["points"], "balance_cents": m["balance_cents"]}
                for m in members if m["patient_ref"] in want and (m.get("balance_cents") or 0) > 0}

    # ── enrollment (opt-in με αποδοχή όρων) ─────────────────────────────────
    async def is_enrolled(self, patient_ref: str) -> dict | None:
        return await self._db["loyalty_members"].find_one(
            {"tenant_id": self.tenant_id, "patient_ref": str(patient_ref)})

    async def enrolled_refs(self) -> set:
        return {r["patient_ref"] async for r in self._db["loyalty_members"].find(
            {"tenant_id": self.tenant_id}, {"patient_ref": 1})}

    async def enroll(self, patient_ref: str, *, method: str, name: str | None = None,
                     referred_by_code: str | None = None) -> dict:
        existed = await self.is_enrolled(patient_ref)
        await self._db["loyalty_members"].update_one(
            {"tenant_id": self.tenant_id, "patient_ref": str(patient_ref)},
            {"$set": {"tenant_id": self.tenant_id, "patient_ref": str(patient_ref),
                      "accept_method": method, "name": name},
             "$setOnInsert": {"enrolled_at": _now()}}, upsert=True)
        out = {"ok": True}
        # Referral μόνο σε ΝΕΑ εγγραφή (όχι σε επανεγγραφή) & αν δόθηκε έγκυρος κωδικός
        if not existed and referred_by_code:
            out["referral"] = await self.apply_referral(str(patient_ref), referred_by_code)
        if not existed:
            # Loyalty v3: προσφορές «εγγραφής» (μόνο σε λειτουργία ελεύθερων πωλήσεων — αλλιώς no-op)
            try:
                from app.services import loyalty_program
                out["sign_up_award_cents"] = (await loyalty_program.process_member_event(
                    self.tenant_id, str(patient_ref), "sign_up")).get("cents", 0)
            except Exception:  # noqa: BLE001 — η εγγραφή δεν χαλάει ποτέ από προσφορά
                pass
        return out

    # ── referral «σύστησε φίλο» ─────────────────────────────────────────────
    async def referral_code_for(self, patient_ref: str) -> str | None:
        """Σταθερός μοναδικός κωδικός σύστασης του μέλους (δημιουργείται με το πρώτο ζήτημα)."""
        m = await self.is_enrolled(patient_ref)
        if not m:
            return None
        if m.get("referral_code"):
            return m["referral_code"]
        for _ in range(8):
            code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
            clash = await self._db["loyalty_members"].find_one(
                {"tenant_id": self.tenant_id, "referral_code": code})
            if clash:
                continue
            await self._db["loyalty_members"].update_one(
                {"tenant_id": self.tenant_id, "patient_ref": str(patient_ref)},
                {"$set": {"referral_code": code}})
            return code
        return None

    async def _credit_once(self, patient_ref: str, cents: int, *, source: str, dedup_key: str,
                           reason: str) -> bool:
        """Πίστωση πόντων μία φορά (adjust ledger row) με idempotency μέσω dedup_key. cents≤0 → no-op."""
        if cents <= 0:
            return False
        if await self._coll.find_one({"tenant_id": self.tenant_id, "dedup_key": dedup_key}):
            return False
        cpp = (await self.config())["cents_per_point"]
        await self._coll.insert_one({
            "tenant_id": self.tenant_id, "patient_ref": str(patient_ref), "type": "adjust",
            "cents": int(cents), "points": round(cents / cpp) if cpp else 0, "reason": reason,
            "source": source, "dedup_key": dedup_key, "at": _now()})
        return True

    async def apply_referral(self, new_ref: str, code: str) -> dict:
        """Ο νέος πελάτης (new_ref) ήρθε με κωδικό σύστασης `code`. Πιστώνει τον συστήνοντα + τον νέο,
        μία φορά ανά συσταθέντα. Αγνοεί self-referral / ήδη-συσταθέντα / ανενεργό referral."""
        cfg = await self.config()
        if not cfg.get("referral_enabled"):
            return {"ok": False, "error": "disabled"}
        referrer = await self._db["loyalty_members"].find_one(
            {"tenant_id": self.tenant_id, "referral_code": (code or "").strip().upper()})
        if not referrer:
            return {"ok": False, "error": "code_not_found"}
        rref = referrer["patient_ref"]
        if str(rref) == str(new_ref):
            return {"ok": False, "error": "self"}
        me = await self.is_enrolled(new_ref)
        if me and me.get("referred_by"):
            return {"ok": False, "error": "already_referred"}
        await self._db["loyalty_members"].update_one(
            {"tenant_id": self.tenant_id, "patient_ref": str(new_ref)},
            {"$set": {"referred_by": str(rref), "referred_at": _now()}})
        credited_r = await self._credit_once(
            str(rref), int(cfg.get("referral_referrer_cents", 0) or 0),
            source="referral", dedup_key=f"ref:{new_ref}", reason="Σύσταση φίλου")
        credited_n = await self._credit_once(
            str(new_ref), int(cfg.get("referral_referred_cents", 0) or 0),
            source="referral_welcome", dedup_key=f"refw:{new_ref}", reason="Καλωσόρισμα (σύσταση)")
        offer_cents = 0
        try:          # Loyalty v3: προσφορές «σύστασης» στον συστήνοντα (no-op εκτός ελεύθερων πωλήσεων)
            from app.services import loyalty_program
            offer_cents = (await loyalty_program.process_member_event(self.tenant_id, str(rref), "referral")).get("cents", 0)
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True, "referrer_credited": credited_r, "referred_credited": credited_n,
                "referral_offer_cents": offer_cents}

    async def unenroll(self, patient_ref: str) -> dict:
        await self._db["loyalty_members"].delete_one(
            {"tenant_id": self.tenant_id, "patient_ref": str(patient_ref)})
        return {"ok": True}

    # ── birthday bonus (μήνας γενεθλίων από ωμό ΑΜΚΑ = ΗΗΜΜΕΕ...) ───────────
    async def award_birthdays(self, month: int, year: int) -> list[str]:
        """Πιστώνει bonus γενεθλίων σε όσα εγγεγραμμένα μέλη έχουν γενέθλια τον `month`. Μία φορά/έτος
        ανά μέλος (dedup «bday:{ref}:{year}»). Επιστρέφει τα patient_ref που πιστώθηκαν (για push)."""
        cfg = await self.config()
        cents = int(cfg.get("birthday_bonus_cents", 0) or 0)
        if not cfg.get("birthday_enabled") or cents <= 0:
            return []
        refs = [r["patient_ref"] async for r in self._db["loyalty_members"].find(
            {"tenant_id": self.tenant_id}, {"patient_ref": 1})]
        oids = []
        for r in refs:
            try:
                oids.append(ObjectId(r))
            except Exception:  # noqa: BLE001
                pass
        cy = await self._cy_map()
        if cy is not None:   # Κύπρος: μήνας γέννησης από την ημερομηνία γέννησης του XML (όχι ΑΜΚΑ)
            from app.repositories.cy import CyPatientRepository
            pats = await CyPatientRepository(tenant_id=self.tenant_id).find(
                {"pseudo_id": {"$in": [cy[r] for r in refs if r in cy]}}, limit=500)
            dob = {p["pseudo_id"]: str(p.get("dob") or "") for p in pats}
            credited_cy: list[str] = []
            for ref in refs:
                d = dob.get(cy.get(ref, ""), "")
                if len(d) >= 7 and d[5:7].isdigit() and int(d[5:7]) == month and await self._credit_once(
                        ref, cents, source="birthday", dedup_key=f"bday:{ref}:{year}", reason="Δώρο γενεθλίων 🎂"):
                    credited_cy.append(ref)
            return credited_cy
        amkas: dict = {}
        async for p in self._db["patients_anonymized"].find(
                {"tenant_id": self.tenant_id, "_id": {"$in": oids}}, {"amka": 1}):
            amkas[str(p["_id"])] = str(p.get("amka") or "")
        credited: list[str] = []
        for ref in refs:
            am = amkas.get(ref, "")
            if len(am) < 4:
                continue
            try:
                bmonth = int(am[2:4])          # ΑΜΚΑ = ΗΗ ΜΜ ΕΕ + 5 → chars[2:4] = μήνας
            except ValueError:
                continue
            if bmonth != month or not (1 <= bmonth <= 12):
                continue
            if await self._credit_once(ref, cents, source="birthday",
                                       dedup_key=f"bday:{ref}:{year}", reason="Δώρο γενεθλίων 🎂"):
                credited.append(ref)
        return credited

    # ── ledger (redeem + adjust; voided excluded from balance) ──────────────
    async def _ledger_sums(self) -> dict:
        out: dict = defaultdict(lambda: {"redeemed_cents": 0, "adjust_cents": 0})
        cur = self._coll.aggregate([
            {"$match": {"tenant_id": self.tenant_id, "voided": {"$ne": True}}},
            {"$group": {"_id": {"p": "$patient_ref", "t": "$type"}, "cents": {"$sum": "$cents"}}},
        ])
        async for r in cur:
            pid, typ = r["_id"].get("p"), r["_id"].get("t")
            if not pid:
                continue
            if typ == "redeem":
                out[pid]["redeemed_cents"] += r["cents"]
            elif typ == "adjust":
                out[pid]["adjust_cents"] += r["cents"]
        return out

    # ── ΚΑΡΤΑ ΤΑΜΕΙΟΥ (API συνεργατών) ──────────────────────────────────────
    #
    # ΓΙΑΤΙ ΞΕΧΩΡΙΣΤΟΣ ΔΡΟΜΟΣ ΑΠΟ ΤΟ `member()`: το `member()` περνά από `_chain_analysis()`, που
    # σαρώνει ΟΛΕΣ τις εκτελέσεις του φαρμακείου. Στην οθόνη πιστότητας (μία φορά) είναι εντάξει·
    # σε κλήση ΤΑΜΕΙΟΥ, σε κάθε πελάτη, θα γονάτιζε τη βάση. Εδώ σπάμε το υπόλοιπο στα δύο:
    #
    #   • πόντοι από ΕΚΤΕΛΕΣΕΙΣ  → βαρύ, αλλά αλλάζει μόνο όταν μπει νέα εκτέλεση → cache 5΄
    #   • εξαργυρώσεις & bonus    → ΠΑΝΤΑ ΖΩΝΤΑΝΑ, ποτέ από cache
    #
    # Η δεύτερη γραμμή δεν είναι βελτιστοποίηση, είναι ΑΣΦΑΛΕΙΑ: με cache στις εξαργυρώσεις, ο
    # πελάτης θα ξόδευε το ίδιο υπόλοιπο δύο φορές μέσα στο παράθυρο. Το φαρμακείο θα πλήρωνε.
    _TILL_TTL = 300

    async def _earned_map(self) -> tuple[dict, str | None]:
        """{patient_ref: base_earned_points} — από cache αν υπάρχει, αλλιώς υπολογισμός."""
        import json as _json
        key = f"loy:earn:{self.tenant_id}"
        try:
            from app.core.ratelimit import _redis
            raw = await _redis().get(key)
            if raw:
                d = _json.loads(raw)
                return d.get("m", {}), d.get("at")
        except Exception:  # noqa: BLE001
            pass                                  # Redis κάτω → υπολογίζουμε, δεν σπάμε
        cfg = await self.config()
        ppr = cfg["points_per_refill"]
        enrolled = {m["patient_ref"]: m.get("enrolled_at") async for m in
                    self._db["loyalty_members"].find({"tenant_id": self.tenant_id})}
        refills = await self._refills_since(enrolled, cfg)
        m = {r: round(ppr * (v.get("wsum_pct") or 0) / 100) for r, v in refills.items()}
        at = _now().isoformat()
        try:
            from app.core.ratelimit import _redis
            await _redis().set(key, _json.dumps({"m": m, "at": at}), ex=self._TILL_TTL)
        except Exception:  # noqa: BLE001
            pass
        return m, at

    async def till_card(self, patient_ref: str) -> dict | None:
        """Υπόλοιπο & βαθμίδα ενός μέλους, φθηνά. None αν δεν είναι εγγεγραμμένο."""
        rid = str(patient_ref)
        mdoc = await self.is_enrolled(rid)
        if not mdoc:
            return None
        cfg = await self.config()
        cpp = cfg["cents_per_point"]
        earned_map, as_of = await self._earned_map()
        base_earned = int(earned_map.get(rid, 0))
        # ΖΩΝΤΑΝΑ: ένα aggregate σε ΕΝΑΝ ασθενή (ευρετήριο tenant_id+patient_ref+at).
        redeemed = adjust = 0
        cur = self._coll.aggregate([
            {"$match": self._scope({"patient_ref": rid, "voided": {"$ne": True}})},
            {"$group": {"_id": "$type", "cents": {"$sum": "$cents"}}},
        ])
        async for r in cur:
            if r["_id"] == "redeem":
                redeemed += r["cents"]
            elif r["_id"] == "adjust":
                adjust += r["cents"]
        bonus_cents = adjust + (cfg.get("welcome_cents", 0) or 0)
        bonus_points = round(bonus_cents / cpp) if cpp else 0
        redeemed_points = round(redeemed / cpp) if cpp else 0
        base_points = max(0, base_earned + bonus_points - redeemed_points)
        ti = _tier_info(base_points)
        tmult = cfg.get("tier_multipliers") or {}
        mult = int(tmult.get(ti["tier"], 100)) if cfg.get("tier_multipliers_enabled") else 100
        points = max(0, round(base_earned * mult / 100) + bonus_points - redeemed_points)
        return {"enrolled": True, "enrolled_at": mdoc.get("enrolled_at"),
                "points": points, "balance_cents": points * cpp,
                "cents_per_point": cpp, "min_redeem_cents": cfg["min_redeem_cents"],
                "tier": ti["tier"], "next_tier": ti["next_tier"], "to_next_points": ti["to_next"],
                "tier_multiplier_pct": mult, "refill_points_as_of": as_of}

    async def earn_from_sale(self, patient_ref: str, eligible_cents: int, *,
                             dedup_key: str, reason: str) -> dict:
        """Πίστωση πόντων από πώληση ταμείου. Ιδεμποτεντική μέσω `dedup_key`.

        ΓΙΑΤΙ ΜΟΝΟ ΜΗ-ΣΥΝΤΑΓΟΓΡΑΦΟΥΜΕΝΑ (`eligible_cents` το υπολογίζει ο καλών): τα
        συνταγογραφούμενα έχουν ΚΡΑΤΙΚΗ ΔΙΑΤΙΜΗΣΗ — επιβράβευση πάνω τους είναι, στην πράξη,
        έκπτωση σε ρυθμιζόμενη τιμή. Ίδιος κανόνας με την έκπτωση καλαθιού στην πύλη."""
        cfg = await self.config()
        if not cfg.get("enabled"):
            return {"credited": False, "reason": "programme_off"}
        if not cfg.get("pos_earn_enabled"):
            return {"credited": False, "reason": "pos_earn_off"}
        pct = int(cfg.get("pos_earn_pct") or 0)
        if pct <= 0 or eligible_cents <= 0:
            return {"credited": False, "reason": "nothing_eligible"}
        cents = round(eligible_cents * pct / 100)
        ok = await self._credit_once(patient_ref, cents, source="pos",
                                    dedup_key=dedup_key, reason=reason)
        return {"credited": ok, "cents": cents if ok else 0,
                "reason": None if ok else "already_credited"}

    async def ledger(self, patient_ref: str, limit: int = 50) -> list[dict]:
        return await self.find({"patient_ref": str(patient_ref)}, sort=[("at", -1)], limit=limit)

    async def award_adherence(self, patient_ref: str, points: int, *, reason: str, dedup_key: str) -> dict:
        """Award med-intake adherence points → wallet. NO-OP unless the pharmacist enabled it AND the
        patient is enrolled. Idempotent via `dedup_key` (one award per patient per day)."""
        cfg = await self.config()
        if not cfg.get("adherence_points_enabled") or points <= 0:
            return {"ok": True, "skipped": "disabled"}
        enrolled = await self._db["loyalty_members"].find_one(
            {"tenant_id": self.tenant_id, "patient_ref": str(patient_ref)})
        if not enrolled:
            return {"ok": True, "skipped": "not_enrolled"}
        if await self._coll.find_one({"tenant_id": self.tenant_id, "dedup_key": dedup_key}):
            return {"ok": True, "duplicate": True}
        cents = int(points) * int(cfg["cents_per_point"])
        await self._coll.insert_one({
            "tenant_id": self.tenant_id, "patient_ref": str(patient_ref), "type": "adjust",
            "cents": cents, "points": int(points), "reason": reason, "source": "adherence",
            "dedup_key": dedup_key, "at": _now()})
        return {"ok": True, "points": int(points), "cents": cents}

    async def _refills_since(self, enrolled: dict, cfg: dict | None = None) -> dict:
        """Count refill EXECUTIONS each enrolled patient did ON/AFTER enrolment — ΚΑΘΕ εκτέλεση δίνει
        πόντους (όχι μία ανά διακριτή συνταγή). Ακυρωμένες εξαιρούνται· κάθε external_id (barcode:execNo)
        είναι μοναδικό → idempotent (re-ingest δεν διπλομετρά). Οι πόντοι μετρούν μόνο εμπρός (από εγγραφή).

        Επιστρέφει ανά ref: {"n": πλήθος εκτελέσεων, "wsum_pct": Σ πολλαπλασιαστών %}. Χωρίς
        καμπάνιες/λήξη → wsum_pct = n×100 (base_earned = ppr×n, αμετάβλητο). Καμπάνια διπλών πόντων
        προσθέτει 200 αντί 100· λήξη (points_expire_months) αγνοεί εκτελέσεις πριν το κυλιόμενο cutoff."""
        cfg = cfg or {}
        campaigns = cfg.get("campaigns") or []
        exp_months = int(cfg.get("points_expire_months") or 0)
        cutoff = None
        if exp_months > 0:
            cutoff = _now() - timedelta(days=exp_months * 30)
        oids = []
        for r in enrolled:
            try:
                oids.append(ObjectId(r))
            except Exception:  # noqa: BLE001
                pass
        out: dict = defaultdict(lambda: {"n": 0, "wsum_pct": 0})
        cy = await self._cy_map()
        if cy is not None:
            return await self._cy_refills(cy, enrolled, campaigns, cutoff)
        if not oids:
            return out
        cur = self._db["prescription_executions"].find(
            {"tenant_id": self.tenant_id, "patient_ref": {"$in": oids}, "cancelled": {"$ne": True}, "excluded_from_stats": {"$ne": True}},
            {"patient_ref": 1, "executed_at": 1})
        async for e in cur:
            ref = str(e.get("patient_ref"))
            ex, en = e.get("executed_at"), enrolled.get(ref)
            if not (ex and en and ex >= en):
                continue
            exa = ex if getattr(ex, "tzinfo", None) else ex.replace(tzinfo=timezone.utc)
            if cutoff and exa < cutoff:
                continue                      # πόντοι έληξαν (εκτός κυλιόμενου παραθύρου)
            out[ref]["n"] += 1
            out[ref]["wsum_pct"] += _campaign_pct(exa, campaigns)
        return out

    # ── core: members with adherence-derived points/wallet ──────────────────
    async def _build_members(self, cfg: dict, *, restrict: set | None = None) -> list[dict]:
        cy = await self._cy_map()
        chain = (await self._cy_chain_analysis(cy) if cy is not None
                 else await PatientIntelligenceRepository(tenant_id=self.tenant_id)._chain_analysis())
        sums = await self._ledger_sums()
        enrolled = {m["patient_ref"]: m.get("enrolled_at") async for m in
                    self._db["loyalty_members"].find({"tenant_id": self.tenant_id})}
        refills_since = await self._refills_since(enrolled, cfg)
        # Κάθε ΕΓΓΕΓΡΑΜΜΕΝΟ μέλος μετρά — ακόμη κι αν δεν έχει επαναλαμβανόμενη συνταγή (απλές
        # συνταγές, πόντοι από το ταμείο/Partner API). Πριν χάνονταν από τον αριθμό «Μέλη» ΚΑΙ τη
        # λίστα: 2 από 5 σε ένα φαρμακείο (30/09/2026).
        from bson import ObjectId
        empty = {"chains": 0, "compliance": None, "expected": 0, "available": 0}
        by_str = {str(k): k for k in chain if k}
        if restrict is not None:
            for rid in restrict:
                if rid not in by_str:
                    try:
                        chain[ObjectId(rid)] = dict(empty)
                    except Exception:  # noqa: BLE001
                        chain[rid] = dict(empty)
        refs = [r for r in chain.keys() if r]
        names: dict = {}
        async for p in self._db["patients_anonymized"].find(
                {"tenant_id": self.tenant_id, "_id": {"$in": refs}}, {"full_name": 1}):
            names[str(p["_id"])] = p.get("full_name")
        ppr, cpp = cfg["points_per_refill"], cfg["cents_per_point"]
        tmult = cfg.get("tier_multipliers") or {}
        tmult_on = bool(cfg.get("tier_multipliers_enabled"))
        rows: list[dict] = []
        for ref, c in chain.items():
            if not ref:
                continue
            rid = str(ref)
            if restrict is not None and rid not in restrict:
                continue
            if restrict is None and not c.get("chains"):   # υποψήφια μέλη: μόνο με αλυσίδα
                continue
            rs = refills_since.get(rid) or {"n": 0, "wsum_pct": 0}
            executed = int(rs["n"])                      # ← refills (εκτελέσεις) από την εγγραφή
            # base_earned = ppr × Σ(πολλαπλασιαστών%)/100 → καμπάνιες διπλών πόντων ενσωματωμένες
            base_earned = round(ppr * rs["wsum_pct"] / 100)
            s = sums.get(rid, {})
            redeemed_cents = s.get("redeemed_cents", 0)
            # ΣΥΝΕΠΕΙΑ: ΟΛΑ σε πόντους ώστε πόντοι & € να συμφωνούν ΠΑΝΤΑ (balance = points × cpp) και ο
            # έλεγχος εξαργύρωσης (cents ≤ balance) να ισοδυναμεί με points ≤ points. welcome & manual
            # adjusts μετρούν & ως πόντοι → ανεβάζουν και το tier (πριν έμεναν «φάντασμα» μόνο σε €).
            bonus_cents = s.get("adjust_cents", 0) + (cfg.get("welcome_cents", 0) or 0)
            bonus_points = round(bonus_cents / cpp) if cpp else 0
            redeemed_points = round(redeemed_cents / cpp) if cpp else 0
            # Το tier κρίνεται από τα BASE points (σταθερή σκάλα)· ο multiplier ανεβάζει ΜΟΝΟ τα κερδισμένα.
            base_points = max(0, base_earned + bonus_points - redeemed_points)
            ti = _tier_info(base_points)
            mult = int(tmult.get(ti["tier"], 100)) if tmult_on else 100
            earned_points = round(base_earned * mult / 100)
            points = max(0, earned_points + bonus_points - redeemed_points)
            balance = points * cpp
            rows.append({
                "patient_ref": rid, "name": names.get(rid) or "—",
                "compliance": c.get("compliance"), "refills": executed, "expected": int(c.get("expected", 0)),
                "open_refills": int(c.get("available", 0)),   # repeats ready to fill now → earnable
                "points": points, "balance_cents": balance, "tier_multiplier": mult,
                "earned_cents": earned_points * cpp, "redeemed_cents": redeemed_cents,
                **ti,
            })
        rows.sort(key=lambda x: (-x["points"], -(x["compliance"] or 0)))
        # demo/presentation: pseudonymize each member's patient «name» (GDPR). Tier/campaign names
        # live under nested config and are untouched — they are NOT person names.
        return mask_rows(rows, self.demo)

    async def overview(self) -> dict:
        cfg = await self.config()
        members = await self._build_members(cfg, restrict=await self.enrolled_refs())  # enrolled only
        comps = [m["compliance"] for m in members if m["compliance"] is not None]
        earned = sum(m["earned_cents"] for m in members)
        redeemed = sum(m["redeemed_cents"] for m in members)
        tier_counts: dict = {name: 0 for _, name in TIERS}
        for m in members:
            tier_counts[m.get("tier", TIERS[0][1])] = tier_counts.get(m.get("tier", TIERS[0][1]), 0) + 1
        return jsonsafe({
            "config": cfg,
            "kpis": {
                "members": len(members),
                "total_points": sum(m["points"] for m in members),
                "liability_cents": sum(m["balance_cents"] for m in members),
                "earned_cents": earned,
                "redeemed_cents": redeemed,
                # Ποσοστό αξιοποίησης: πόσο απ' όσα κερδήθηκαν έχει ήδη εξαργυρωθεί (engagement δείκτης).
                "redemption_rate": round(redeemed / earned * 100) if earned else 0,
                "avg_compliance": round(sum(comps) / len(comps)) if comps else 0,
                "open_refills": sum(m["open_refills"] for m in members),
                "tier_counts": tier_counts,
            },
            "members": members,
        })

    async def candidates(self, q: str = "", limit: int = 40) -> list[dict]:
        """Chain patients NOT yet enrolled — for the pharmacist to sign up in-store."""
        cfg = await self.config()
        enrolled = await self.enrolled_refs()
        s = (q or "").strip().lower()
        out = []
        for m in await self._build_members(cfg):
            if m["patient_ref"] in enrolled:
                continue
            if s and s not in (m["name"] or "").lower():
                continue
            out.append({"patient_ref": m["patient_ref"], "name": m["name"],
                        "compliance": m["compliance"], "would_points": m["points"]})
            if len(out) >= limit:
                break
        return jsonsafe(out)

    async def member(self, patient_ref: str) -> dict | None:
        cfg = await self.config()
        members = await self._build_members(cfg)
        rid = str(patient_ref)
        row = next((m for m in members if m["patient_ref"] == rid), None)
        if not row:
            return None
        ppr, cpp = cfg["points_per_refill"], cfg["cents_per_point"]
        row = dict(row)
        row["config"] = cfg
        row["points_per_refill"] = ppr
        row["cents_per_point"] = cpp
        # gamification: value of acting now
        row["potential_points"] = row["open_refills"] * ppr
        row["ledger"] = await self.ledger(rid)
        mdoc = await self.is_enrolled(rid)
        row["enrolled"] = bool(mdoc)
        row["enrolled_method"] = (mdoc or {}).get("accept_method")
        row["enrolled_at"] = (mdoc or {}).get("enrolled_at")
        return jsonsafe(row)

    # ── redemptions log + reversal ──────────────────────────────────────────
    async def redemptions(self, limit: int = 120) -> list[dict]:
        rows = await self.find({"type": "redeem"}, sort=[("at", -1)], limit=limit)
        refs = []
        for r in rows:
            try:
                refs.append(ObjectId(r["patient_ref"]))
            except Exception:  # noqa: BLE001
                pass
        names: dict = {}
        async for p in self._db["patients_anonymized"].find(
                {"tenant_id": self.tenant_id, "_id": {"$in": refs}}, {"full_name": 1}):
            names[str(p["_id"])] = p.get("full_name")
        for r in rows:
            r["patient_name"] = names.get(r.get("patient_ref")) or "—"
        return mask_rows(rows, self.demo)

    async def reverse(self, ledger_id: str) -> dict:
        """Void a redemption (patient changed their mind) → its cents return to the wallet."""
        try:
            oid = ObjectId(ledger_id)
        except Exception:  # noqa: BLE001
            return {"ok": False}
        await self._coll.update_one(
            {"_id": oid, "tenant_id": self.tenant_id, "type": "redeem"},
            {"$set": {"voided": True, "voided_at": _now()}})
        return {"ok": True}

    # ── redemption + manual adjust (counter) ────────────────────────────────
    async def redeem(self, patient_ref: str, cents: int, *, reason: str, kind: str,
                     dedup_key: str | None = None) -> dict:
        """`dedup_key`: ΙΔΕΜΠΟΤΕΝΤΙΑ για εξαργυρώσεις που έρχονται από μηχανή (API ταμείου).
        Χωρίς αυτό, ένα timeout στο ταμείο και μια επανάληψη θα ΞΟΔΕΥΑΝ ΔΥΟ ΦΟΡΕΣ το πορτοφόλι
        του πελάτη — σφάλμα που ο πελάτης πληρώνει και που κανείς δεν θα πρόσεχε."""
        cents = int(cents)
        if cents <= 0:
            return {"ok": False, "error": "bad_amount"}
        if dedup_key:
            prev = await self._coll.find_one({"tenant_id": self.tenant_id, "dedup_key": dedup_key})
            if prev:
                m = await self.member(patient_ref)
                return {"ok": True, "duplicate": True, "deducted_cents": 0,
                        "balance_cents": (m or {}).get("balance_cents", 0)}
        m = await self.member(patient_ref)
        if not m:
            return {"ok": False, "error": "not_found"}
        if cents > m["balance_cents"]:
            return {"ok": False, "error": "insufficient", "balance_cents": m["balance_cents"]}
        row = {"patient_ref": str(patient_ref), "type": "redeem", "cents": cents,
               "kind": kind, "reason": (reason or "")[:160], "at": _now()}
        if dedup_key:
            row["dedup_key"] = dedup_key
        await self.insert_one(row)
        return {"ok": True, "balance_cents": m["balance_cents"] - cents, "deducted_cents": cents}

    async def adjust(self, patient_ref: str, cents: int, *, reason: str) -> dict:
        await self.insert_one({
            "patient_ref": str(patient_ref), "type": "adjust", "cents": int(cents),
            "reason": (reason or "")[:160], "at": _now()})
        return {"ok": True}

    # ── rewards catalogue (εξαργύρωση σε προϊόντα / υπηρεσίες / έκπτωση) ──────
    async def rewards(self, *, only_active: bool = False) -> list[dict]:
        q: dict = {"tenant_id": self.tenant_id}
        if only_active:
            q["active"] = {"$ne": False}
        rows = [r async for r in self._db["loyalty_rewards"].find(q).sort("cost_points", 1)]
        cfg = await self.config()
        for r in rows:
            r["cost_cents"] = int(r.get("cost_points", 0)) * cfg["cents_per_point"]
        return jsonsafe(rows)

    async def add_reward(self, doc: dict) -> str:
        res = await self._db["loyalty_rewards"].insert_one({
            "tenant_id": self.tenant_id, "title": (doc.get("title") or "")[:120],
            "type": doc.get("type", "product"), "cost_points": max(1, int(doc.get("cost_points", 100))),
            "note": (doc.get("note") or "")[:200], "active": bool(doc.get("active", True)),
            "created_at": _now()})
        return str(res.inserted_id)

    async def update_reward(self, reward_id: str, doc: dict) -> dict:
        try:
            oid = ObjectId(reward_id)
        except Exception:  # noqa: BLE001
            return {"ok": False}
        fields = {k: doc[k] for k in ("title", "type", "cost_points", "note", "active") if k in doc}
        if "cost_points" in fields:
            fields["cost_points"] = max(1, int(fields["cost_points"]))
        await self._db["loyalty_rewards"].update_one(
            {"_id": oid, "tenant_id": self.tenant_id}, {"$set": fields})
        return {"ok": True}

    async def delete_reward(self, reward_id: str) -> dict:
        try:
            oid = ObjectId(reward_id)
        except Exception:  # noqa: BLE001
            return {"ok": False}
        await self._db["loyalty_rewards"].delete_one({"_id": oid, "tenant_id": self.tenant_id})
        return {"ok": True}

    async def redeem_reward(self, patient_ref: str, reward_id: str,
                            dedup_key: str | None = None) -> dict:
        """`dedup_key` → ίδια εγγύηση «ποτέ διπλά» με το `redeem` (βλ. εκεί το γιατί)."""
        if dedup_key:
            prev = await self._coll.find_one({"tenant_id": self.tenant_id, "dedup_key": dedup_key})
            if prev:
                m = await self.member(patient_ref)
                return {"ok": True, "duplicate": True, "deducted_cents": 0,
                        "balance_cents": (m or {}).get("balance_cents", 0),
                        "reward": prev.get("reason")}
        try:
            oid = ObjectId(reward_id)
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": "bad_reward"}
        reward = await self._db["loyalty_rewards"].find_one({"_id": oid, "tenant_id": self.tenant_id})
        if not reward or reward.get("active") is False:
            return {"ok": False, "error": "not_found"}
        cfg = await self.config()
        cost_cents = int(reward.get("cost_points", 0)) * cfg["cents_per_point"]
        m = await self.member(patient_ref)
        if not m:
            return {"ok": False, "error": "no_member"}
        if cost_cents > m["balance_cents"]:
            return {"ok": False, "error": "insufficient", "balance_cents": m["balance_cents"]}
        row = {"patient_ref": str(patient_ref), "type": "redeem", "cents": cost_cents,
               "kind": reward.get("type", "product"), "reward_id": str(oid),
               "reason": reward.get("title", "Δώρο"), "at": _now()}
        if dedup_key:
            row["dedup_key"] = dedup_key
        await self.insert_one(row)
        return {"ok": True, "balance_cents": m["balance_cents"] - cost_cents,
                "deducted_cents": cost_cents, "reward": reward.get("title")}

    # ── SELF-REDEEM: ο πελάτης δεσμεύει δώρο (pending) → κωδικός → ο φαρμακοποιός επιβεβαιώνει ─────
    _RES_TTL_HOURS = 48

    async def _expire_pending(self) -> None:
        """Void δεσμεύσεων που έληξαν → οι πόντοι επιστρέφουν αυτόματα."""
        await self._coll.update_many(
            {"tenant_id": self.tenant_id, "type": "redeem", "pending": True,
             "voided": {"$ne": True}, "expires_at": {"$lte": _now()}},
            {"$set": {"voided": True, "voided_at": _now(), "expired": True}})

    async def request_reward(self, patient_ref: str, reward_id: str) -> dict:
        """Πύλη: ο πελάτης ΔΕΣΜΕΥΕΙ δώρο — κρατά τους πόντους (pending redeem· το balance ήδη τους
        αφαιρεί) & παίρνει 6ψήφιο κωδικό που δείχνει στο φαρμακείο. Λήγει σε 48ω αν δεν εξαργυρωθεί."""
        await self._expire_pending()
        try:
            oid = ObjectId(reward_id)
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": "bad_reward"}
        reward = await self._db["loyalty_rewards"].find_one({"_id": oid, "tenant_id": self.tenant_id})
        if not reward or reward.get("active") is False:
            return {"ok": False, "error": "not_found"}
        cfg = await self.config()
        cost_cents = int(reward.get("cost_points", 0)) * cfg["cents_per_point"]
        m = await self.member(patient_ref)
        if not m:
            return {"ok": False, "error": "no_member"}
        if cost_cents > m["balance_cents"]:
            return {"ok": False, "error": "insufficient", "balance_cents": m["balance_cents"]}
        code = f"{secrets.randbelow(1_000_000):06d}"
        exp = _now() + timedelta(hours=self._RES_TTL_HOURS)
        await self.insert_one({
            "patient_ref": str(patient_ref), "type": "redeem", "cents": cost_cents,
            "kind": reward.get("type", "product"), "reward_id": str(oid),
            "reason": reward.get("title", "Δώρο"), "at": _now(),
            "pending": True, "code": code, "expires_at": exp})
        return {"ok": True, "code": code, "reward": reward.get("title"),
                "cost_points": int(reward.get("cost_points", 0)), "expires_at": exp,
                "balance_cents": m["balance_cents"] - cost_cents}

    async def cancel_request(self, code: str, patient_ref: str | None = None) -> dict:
        """Ακύρωση δέσμευσης (από τον πελάτη) → void → επιστροφή πόντων."""
        q = {"tenant_id": self.tenant_id, "type": "redeem", "pending": True, "code": (code or "").strip()}
        if patient_ref:
            q["patient_ref"] = str(patient_ref)
        r = await self._coll.update_one(q, {"$set": {"voided": True, "voided_at": _now(), "cancelled": True}})
        return {"ok": r.modified_count > 0}

    async def confirm_reward(self, code: str) -> dict:
        """Ο φαρμακοποιός επιβεβαιώνει τη δέσμευση με τον κωδικό → οριστική εξαργύρωση (pending=False)."""
        await self._expire_pending()
        doc = await self._coll.find_one(
            {"tenant_id": self.tenant_id, "type": "redeem", "pending": True,
             "voided": {"$ne": True}, "code": (code or "").strip()})
        if not doc:
            return {"ok": False, "error": "not_found_or_expired"}
        await self._coll.update_one({"_id": doc["_id"]},
                                    {"$set": {"pending": False, "confirmed_at": _now()}})
        m = await self.member(doc["patient_ref"])
        return {"ok": True, "reward": doc.get("reason"), "patient_ref": doc["patient_ref"],
                "name": (m or {}).get("name"), "balance_cents": (m or {}).get("balance_cents")}

    async def active_reservation(self, patient_ref: str) -> dict | None:
        """Η ενεργή δέσμευση δώρου του πελάτη (για εμφάνιση κωδικού στην πύλη)."""
        await self._expire_pending()
        doc = await self._coll.find_one(
            {"tenant_id": self.tenant_id, "type": "redeem", "pending": True, "voided": {"$ne": True},
             "patient_ref": str(patient_ref)}, sort=[("at", -1)])
        if not doc:
            return None
        cfg = await self.config()
        cpp = cfg["cents_per_point"] or 1
        return jsonsafe({"code": doc.get("code"), "reward": doc.get("reason"),
                         "cost_points": round((doc.get("cents", 0)) / cpp), "expires_at": doc.get("expires_at")})

    async def pending_redemptions(self, limit: int = 60) -> list[dict]:
        """Ενεργές δεσμεύσεις (για τον φαρμακοποιό) — κωδικός, πελάτης, δώρο, λήξη."""
        await self._expire_pending()
        rows = await self.find({"type": "redeem", "pending": True, "voided": {"$ne": True}},
                               sort=[("at", -1)], limit=limit)
        names: dict = {}
        for r in rows:
            pr = r.get("patient_ref")
            if pr and pr not in names and len(str(pr)) == 24:
                p = await self._db["patients_anonymized"].find_one(
                    {"_id": ObjectId(pr), "tenant_id": self.tenant_id}, {"full_name": 1})
                names[pr] = (p or {}).get("full_name")
        return jsonsafe(mask_rows([{"code": r.get("code"), "reward": r.get("reason"),
                                    "patient_ref": r.get("patient_ref"),
                                    "name": names.get(r.get("patient_ref")) or "—",
                                    "cost_cents": r.get("cents"), "at": r.get("at"),
                                    "expires_at": r.get("expires_at")}
                                   for r in rows], self.demo))
