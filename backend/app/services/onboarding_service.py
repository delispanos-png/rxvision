"""Onboarding — self-service pharmacy (tenant) registration.

Creates tenant + free trial subscription + system roles + owner user, then logs in.
Country drives locale/timezone and (downstream) the allowed ingestion source
(GR→ΗΔΥΚΑ, CY→ΓΕΣΥ) via sources.py.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from app.core.db import shared_db
from app.core.security import hash_password
from app.services.auth_service import AuthService
from app.services.billing_service import seats_for_package
from app.services.rbac_seed import seed_rbac

_TRIAL_DAYS = 14
_MODULES = [
    "dashboard", "prescription_analytics", "doctor_analytics", "patient_analytics",
    "icd10_analytics", "profitability", "future_prescriptions", "order_suggestions",
    "monthly_closing", "ingestion", "pharmacyone",
    # pharmacat + patient_portal are OPT-IN (enabled per-tenant by the platform admin), not default.
]
_COUNTRY_SETTINGS = {
    "GR": {"locale": "el-GR", "timezone": "Europe/Athens", "currency": "EUR"},
    "CY": {"locale": "el-CY", "timezone": "Asia/Nicosia", "currency": "EUR"},
}


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-") or "pharmacy"
    return f"{base[:32]}-{uuid.uuid4().hex[:6]}"



# ΚΑΝΕΝΑ εμπορικό πλαφόν στους χρήστες: ο πελάτης αγοράζει όσους θέλει (το `seats` του πακέτου
# είναι πληροφοριακό, όχι όριο). Το παρακάτω είναι ΜΟΝΟ φράχτης κατά παραλόγου input σε δημόσιο
# endpoint (π.χ. seats=1000000 → τερατώδες τιμολόγιο) — δεν είναι πολιτική τιμολόγησης.
_SEATS_HARD_MAX = 999
# Η ΔΩΡΕΑΝ ΔΟΚΙΜΗ είναι ΠΑΝΤΑ 1 χρήστης για ΟΛΟΥΣ — καμία επιλογή, καμία εξαίρεση.
# ΓΙΑΤΙ: μέχρι τώρα άλλοι έπαιρναν 1 και άλλοι 2 (ανάλογα ποια διαδρομή τους δημιούργησε) και ο
# πελάτης μπορούσε να ανεβάσει «χρήστες» στη δοκιμή — νόμιζε ότι τους έχει, και τους πλήρωνε μετά.
_TRIAL_SEATS = 1

class OnboardingError(Exception):
    pass


class OnboardingService:
    async def register(self, *, pharmacy_name: str, country: str, email: str,
                       password: str, full_name: str, company: dict | None = None,
                       package_code: str | None = None, billing_cycle: str | None = None,
                       sla: str | None = None, seats: int | None = None,
                       payment_method: str | None = None,
                       addons: list[str] | None = None,
                       activate: bool = False,
                       viva_transaction_id: str | None = None,
                       card_provider: str | None = None,
                       revolut_customer_id: str | None = None,
                       reactivate_tenant_id: str | None = None,
                       accepted_terms: bool | None = None,
                       terms_version: str | None = None,
                       network_count: int = 1, network: dict | None = None) -> dict:
        """Δημιουργεί tenant + συνδρομή + owner + tokens. activate=True → ΠΛΗΡΩΜΕΝΗ, ενεργή συνδρομή
        (χωρίς trial· κάρτα αποθηκευμένη μέσω viva_transaction_id). activate=False → legacy trial.
        reactivate_tenant_id → ΔΕΝ φτιάχνει νέο tenant· επαναφέρει ΥΠΑΡΧΟΝΤΑ (ληγμένο/trial) σε ενεργή
        πληρωμένη συνδρομή (ο πελάτης που το trial του έληξε & αγοράζει κανονικό πακέτο)."""
        country = country.upper()
        if country not in _COUNTRY_SETTINGS:
            raise OnboardingError("unsupported_country")
        db = shared_db()
        reactivating = bool(reactivate_tenant_id)
        existing_user = await db["users"].find_one({"email": email})
        if existing_user and not reactivating:
            raise OnboardingError("email_already_registered")

        tid = reactivate_tenant_id or _slugify(pharmacy_name)
        settings = {**_COUNTRY_SETTINGS[country], "fiscal_month_close_day": 31}

        # Τα στοιχεία εταιρείας μπαίνουν ΚΑΙ στο billing_profile ΚΑΙ στο company (views/παραστατικά
        # διαβάζουν από company.afm — να είναι συνεπή από την 1η στιγμή).
        tenant_doc = {
            "name": pharmacy_name, "slug": tid, "country": country,
            "status": "active" if activate else "trial", "isolation_tier": "shared", "settings": settings,
            "billing_profile": company or {}, "company": company or {},
            "contact_email": (company or {}).get("email") or (company or {}).get("billing_email"),
            "updated_at": _now(),
        }
        if reactivating:
            await db["tenants"].update_one({"_id": tid}, {"$set": tenant_doc})
        else:
            await db["tenants"].insert_one({
                "_id": tid, "modules": {}, "credentials_ref": {"hdika": None, "gesy": None},
                "created_at": _now(), **tenant_doc,
            })

        # subscription — from the chosen package (else the legacy free trial)
        pkg = await db["packages"].find_one({"_id": package_code}) if package_code else None
        cycle = billing_cycle or "monthly"
        yearly = cycle == "yearly"
        # paid activation → ΚΑΜΙΑ δοκιμή· η περίοδος τρέχει από τώρα (μήνας/έτος). Αλλιώς legacy trial.
        trial_days = 0 if activate else int((pkg or {}).get("trial_days", _TRIAL_DAYS))
        period_days = (365 if yearly else 30) if activate else trial_days
        price = (pkg or {}).get("price_yearly" if yearly else "price_monthly", 0) if pkg else 0
        # seats & cost breakdown: base package + chosen SLA tier + extra concurrent users
        sla_code = sla or (pkg or {}).get("sla", "basic")
        extra_rate = int((pkg or {}).get("extra_user_price_yearly" if yearly else "extra_user_price", 0) or 0)
        # ΔΩΡΕΑΝ χρήστες = αυτοί που ΠΕΡΙΛΑΜΒΑΝΕΙ το πακέτο (1/3/6 — όπως τους διαφημίζει η σελίδα
        # τιμών), ΟΧΙ σταθερά 1. Το `included_users` υπάρχει ήδη στα πακέτα και το χρησιμοποιεί σωστά
        # το provisioning· εδώ ήταν σκληροκωδικοποιημένο και χρέωνε ως «έξτρα» χρήστες που ο πελάτης
        # είχε ήδη πληρώσει μέσα στο πακέτο.
        included_free = int((pkg or {}).get("included_users") or 1)
        # ΔΟΚΙΜΗ → κλειδωμένα στον 1 χρήστη. ΠΛΗΡΩΜΕΝΟ → ό,τι ζήτησε, με κατώφλι τους
        # περιλαμβανόμενους του πακέτου (δεν γίνεται να αγοράσει ΛΙΓΟΤΕΡΟΥΣ απ' όσους πληρώνει).
        chosen_seats = (_TRIAL_SEATS if not activate
                        else seats_for_package(pkg, requested=seats))     # ΚΟΙΝΟΣ κανόνας θέσεων
        extra_users = max(0, chosen_seats - included_free)
        sla_doc = await db["sla_tiers"].find_one({"_id": sla_code}) or {}
        sla_price = int(sla_doc.get("price_yearly" if yearly else "price_monthly", 0) or 0)
        extra_total = extra_users * extra_rate
        # à-la-carte add-ons chosen at signup → validate vs catalog, skip any already in the plan
        chosen_addons: list[str] = []
        addons_total = 0
        addon_overrides: dict[str, str] = {}
        if addons:
            from app.services import addon_service
            cat = {a["_id"]: a for a in await addon_service.catalog()}
            incl = set((pkg or {}).get("modules") or _MODULES)
            for aid in addons:
                a = cat.get(aid)
                if not a or aid in incl or aid in chosen_addons:
                    continue
                chosen_addons.append(aid)
                addons_total += int(a.get("price_yearly" if yearly else "price_monthly", 0) or 0)
                addon_overrides[aid] = "enabled"
        if addon_overrides:   # entitlement = tenant module overrides (same gating as everywhere)
            await db["tenants"].update_one({"_id": tid}, {"$set": {f"modules.{k}": v for k, v in addon_overrides.items()}})
        price_total = int(price) + sla_price + extra_total + addons_total
        from app.services import network_service
        network_count = network_service.clamp_count(network_count) if activate else 1
        sub_fields = {
            "plan": package_code or "free_trial",
            "status": "active" if activate else ("trialing" if trial_days else "active"),
            "billing_cycle": cycle, "sla": sla_code,
            "trial_ends_at": None if activate else _now() + timedelta(days=trial_days), "seats": chosen_seats,
            "price_per_pharmacy": price, "currency": "EUR",
            "price_includes_vat": bool((pkg or {}).get("price_includes_vat")),   # καθαρές τιμές → +ΦΠΑ στη χρέωση
            "addons": chosen_addons, "addons_total": addons_total,
            # cost analysis as agreed at signup (cents, for the chosen cycle)
            "sla_price": sla_price, "extra_users": extra_users, "extra_user_rate": extra_rate,
            "extra_users_total": extra_total,
            # Δίκτυο: η ΜΙΑ συνδρομή του κεντρικού πληρώνει για όλα (network_service) — σύνολο × πλήθος
            "price_total": price_total * network_count, "network_count": network_count,
            "modules_included": (pkg or {}).get("modules") or _MODULES,
            "limits": {"pharmacies": 1, "history_months": 36, "api_sync": True},
            "current_period_end": _now() + timedelta(days=period_days),
            # paid activation → κάρτα στον πάροχο της εγγραφής (viva_transaction_id ή revolut_customer_id)
            "payment_provider": (card_provider or "viva") if activate else None,
            "revolut_customer_id": revolut_customer_id if activate else None,
            "payment_status": "card_saved" if activate else "trial",
            "viva_transaction_id": viva_transaction_id if activate else None,
            "started_at": _now(),
            # αποδοχή Όρων Χρήσης κατά τη δημιουργία της συνδρομής (GDPR/νομική τεκμηρίωση)
            "accepted_terms": bool(accepted_terms),
            "terms_version": terms_version,
            "terms_accepted_at": _now() if accepted_terms else None,
            # how the customer chose to pay at signup: "card" (Viva/Revolut) or "bank" (manual transfer)
            "payment_method": payment_method or "card",
        }
        if reactivating:
            # καθάρισε προηγούμενα κλειδώματα λήξης· βάλε το νέο πακέτο ως ενεργό (upsert για ασφάλεια)
            await db["subscriptions"].update_one(
                {"tenant_id": tid}, {"$set": {**sub_fields, "reactivated_at": _now()},
                                     "$unset": {"expired_at": "", "failed_attempts": ""}}, upsert=True)
        else:
            await db["subscriptions"].insert_one({"tenant_id": tid, "created_at": _now(), **sub_fields})

        owner_role = await db["roles"].find_one({"tenant_id": tid, "key": "owner"})
        if not owner_role:                       # νέος tenant (ή reactivation χωρίς roles) → seed RBAC
            await seed_rbac(tenant_id=tid)
            owner_role = await db["roles"].find_one({"tenant_id": tid, "key": "owner"})
        if reactivating and existing_user:       # υπάρχων χρήστης → νέος κωδικός + ενεργός + owner ρόλος
            await db["users"].update_one({"_id": existing_user["_id"]}, {"$set": {
                "password_hash": hash_password(password), "status": "active",
                "full_name": full_name or existing_user.get("full_name"),
                "role_ids": list({*(existing_user.get("role_ids") or []), owner_role["_id"]}),
                "updated_at": _now()}, "$inc": {"refresh_token_version": 1}})
        else:                                    # νέος χρήστης (νέα εγγραφή ή reactivation με νέο email)
            await db["users"].insert_one({
                "tenant_id": tid, "email": email, "password_hash": hash_password(password),
                "full_name": full_name, "role_ids": [owner_role["_id"]], "pharmacy_ids": [],
                "status": "active", "mfa_enabled": False, "refresh_token_version": 0,
                "created_at": _now(), "updated_at": _now(),
            })

        if network_count > 1 and not reactivating:
            owner = await db["users"].find_one({"email": email, "tenant_id": tid}, {"_id": 1})
            nw = network or {}
            await network_service.create(db, head_tid=tid, owner_user_id=(owner or {}).get("_id"),
                                         n=network_count, same_afm=nw.get("afm_mode") != "different",
                                         billing_mode=nw.get("billing_mode") or "single",
                                         members=nw.get("members"))
        tokens = await AuthService().login(email, password, None)
        return {
            "tenant_id": tid, "country": country, "reactivated": reactivating,
            "ingestion_source": "HDIKA" if country == "GR" else "GESY",
            **(tokens or {}),
        }

    # ── Φάση 1: πληρωμή-πρώτα (pending registration → materialize μετά την πληρωμή) ──────────
    async def afm_exists(self, afm: str) -> bool:
        """Υπάρχει ήδη tenant με αυτό το ΑΦΜ; (για μπλοκ διπλής εγγραφής)."""
        afm = (afm or "").strip()
        if not afm:
            return False
        return await shared_db()["tenants"].count_documents({"billing_profile.afm": afm}) > 0

    async def reactivation_target(self, email: str, afm: str = "") -> dict | None:
        """Βρίσκει υπάρχοντα λογαριασμό (με email ή ΑΦΜ) και λέει αν ΔΙΚΑΙΟΥΤΑΙ επανενεργοποίηση.
        Επιστρέφει {tenant_id, blocked, had_trial}:
          • blocked=True → έχει ΕΝΕΡΓΗ ΠΛΗΡΩΜΕΝΗ συνδρομή (δεν ξαναγράφεται· να μπει από το app).
          • blocked=False → trial/ληγμένος → επιτρέπεται αγορά κανονικού πακέτου στον ΙΔΙΟ tenant.
        None αν δεν υπάρχει καθόλου (κανονική νέα εγγραφή)."""
        db = shared_db()
        tid = None
        if email:
            u = await db["users"].find_one({"email": email}, {"tenant_id": 1})
            if u:
                tid = u.get("tenant_id")
        afm = (afm or "").strip()
        if not tid and afm:
            t = await db["tenants"].find_one({"billing_profile.afm": afm}, {"_id": 1})
            tid = t.get("_id") if t else None
        if not tid:
            return None
        sub = await db["subscriptions"].find_one({"tenant_id": tid})
        # ΕΝΙΑΙΑ κατάσταση (effective_status): ενεργός Ή σε περιθώριο πληρωμής = υπάρχων πελάτης.
        # Πριν από ακατέργαστα πεδία → πελάτης σε περιθώριο (past_due) μπορούσε να ξεκινήσει δοκιμή.
        from app.services import billing_service
        paid_active = bool(sub and sub.get("plan") not in (None, "free_trial")
                           and billing_service.effective_status(sub) in billing_service.BILLED_STATES)
        return {"tenant_id": tid, "blocked": paid_active, "had_trial": bool(sub)}

    async def get_pending(self, pending_id: str) -> dict | None:
        return await shared_db()["pending_registrations"].find_one({"_id": pending_id})

    async def price_parts(self, *, package_code: str | None, billing_cycle: str | None,
                          sla: str | None, seats: int | None, addons: list[str] | None,
                          network_count: int = 1) -> dict:
        """ΕΝΑΣ υπολογισμός τιμής νέας συνδρομής (καθαρά ποσά) — για τη χρέωση ΚΑΙ για την
        προεπισκόπηση προσφοράς, ώστε ό,τι βλέπει ο πελάτης να είναι ό,τι πληρώνει."""
        db = shared_db()
        pkg = await db["packages"].find_one({"_id": package_code}) if package_code else None
        yearly = (billing_cycle == "yearly")
        price = int((pkg or {}).get("price_yearly" if yearly else "price_monthly", 0) or 0)
        extra_rate = int((pkg or {}).get("extra_user_price_yearly" if yearly else "extra_user_price", 0) or 0)
        # ίδιος κανόνας με το open_tenant/provisioning: χρεώνονται ΜΟΝΟ οι χρήστες πάνω από όσους
        # περιλαμβάνει το πακέτο (βλ. included_users) — όχι όλοι πλην ενός.
        included_free = int((pkg or {}).get("included_users") or 1)
        # Δωρεάν πακέτο (μηδενική τιμή) = δοκιμή → ΠΑΝΤΑ 1 χρήστης, ό,τι κι αν ήρθε από τη φόρμα.
        chosen_seats = (_TRIAL_SEATS if price <= 0
                        else seats_for_package(pkg, requested=seats))     # ΚΟΙΝΟΣ κανόνας θέσεων
        extra_total = max(0, chosen_seats - included_free) * extra_rate
        sla_code = sla or (pkg or {}).get("sla", "basic")
        sla_doc = await db["sla_tiers"].find_one({"_id": sla_code}) or {}
        sla_price = int(sla_doc.get("price_yearly" if yearly else "price_monthly", 0) or 0)
        addons_total = 0
        addon_prices: dict[str, int] = {}
        if addons:
            from app.services import addon_service
            cat = {a["_id"]: a for a in await addon_service.catalog()}
            for aid in addons:
                a = cat.get(aid)
                if a:
                    addon_prices[aid] = int(a.get("price_yearly" if yearly else "price_monthly", 0) or 0)
                    addons_total += addon_prices[aid]
        # Δίκτυο φαρμακείων: ίδιο πακέτο/πρόσθετα για ΟΛΑ → κάθε ποσό × πλήθος (network_service)
        from app.services.network_service import clamp_count
        n = clamp_count(network_count)
        return {"pkg": pkg, "package_net": price * n,
                "total_net": (price + sla_price + extra_total + addons_total) * n,
                "seats": chosen_seats, "sla": sla_code, "addon_prices": {k: v * n for k, v in addon_prices.items()},
                "includes_vat": bool((pkg or {}).get("price_includes_vat")), "network_count": n}

    async def offer(self, *, package_code: str | None, billing_cycle: str | None, sla: str | None,
                    seats: int | None, addons: list[str] | None, country: str, afm: str,
                    owner_email: str, promo_code: str | None, referral_code: str | None,
                    network_count: int = 1) -> dict:
        """Ποιες προσφορές ισχύουν για αυτή την εγγραφή και πόσο κάνει τελικά (με ΦΠΑ)."""
        from app.services import promotions
        from app.services.invoice_service import gross_from_price
        parts = await self.price_parts(package_code=package_code, billing_cycle=billing_cycle,
                                       sla=sla, seats=seats, addons=addons, network_count=network_count)
        existing = await self.reactivation_target(owner_email, afm) if (owner_email or afm) else None
        reactivate_tid = existing["tenant_id"] if existing and not existing["blocked"] else None
        q = await promotions.quote_signup(
            package=package_code, cycle=billing_cycle or "monthly", returning=bool(reactivate_tid),
            promo_code=promo_code, referral_code=referral_code, buyer_afm=afm,
            buyer_tenant=reactivate_tid, package_net=parts["package_net"], total_net=parts["total_net"],
            addon_prices=parts["addon_prices"])
        gross_before = gross_from_price(parts["total_net"], parts["includes_vat"], country)
        sponsor_net = int((q.get("sponsor") or {}).get("net") or 0)
        gross_after = gross_from_price(parts["total_net"] - q["discount_net"] - sponsor_net,
                                       parts["includes_vat"], country)
        sponsor_gross = gross_from_price(sponsor_net, parts["includes_vat"], country) if sponsor_net else 0
        return {**q, "parts": parts, "reactivate_tenant_id": reactivate_tid,
                "gross_before": gross_before, "gross_after": gross_after,
                "sponsor_gross": sponsor_gross,
                "discount_gross": gross_before - gross_after - sponsor_gross}

    async def create_pending(self, *, pharmacy_name: str, country: str, owner_email: str,
                             owner_name: str, company: dict, package_code: str | None,
                             billing_cycle: str | None, sla: str | None, seats: int | None,
                             addons: list[str] | None, payment_method: str,
                             accepted_terms: bool = False, terms_version: str | None = None,
                             promo_code: str | None = None, referral_code: str | None = None,
                             network_count: int = 1, network: dict | None = None) -> dict:
        """Προσωρινή εγγραφή ΠΡΙΝ την πληρωμή — ΔΕΝ δημιουργεί λογαριασμό. Επιστρέφει {pending_id,
        amount_cents}. Ο λογαριασμός υλοποιείται με `materialize()` μετά την επιβεβαίωση πληρωμής."""
        country = (country or "GR").upper()
        if country not in _COUNTRY_SETTINGS:
            raise OnboardingError("unsupported_country")
        db = shared_db()
        afm = ((company or {}).get("afm") or "").strip()
        # REACTIVATION: αν υπάρχει ήδη λογαριασμός με ληγμένο/trial → επιτρέπεται αγορά ΚΑΝΟΝΙΚΟΥ πακέτου
        # στον ΙΔΙΟ tenant (ο πελάτης που το trial του έληξε & θέλει να συνεχίσει). ΜΟΝΟ ενεργή πληρωμένη
        # συνδρομή μπλοκάρει (τότε να το κάνει μέσα από το app, όχι νέα εγγραφή).
        reactivate_tid = None
        existing = await self.reactivation_target(owner_email, afm)
        if existing:
            if existing["blocked"]:
                raise OnboardingError("email_already_registered")
            reactivate_tid = existing["tenant_id"]
        parts = await self.price_parts(package_code=package_code, billing_cycle=billing_cycle,
                                       sla=sla, seats=seats, addons=addons, network_count=network_count)
        pkg, chosen_seats, sla_code = parts["pkg"], parts["seats"], parts["sla"]
        if parts["network_count"] > 1 and reactivate_tid:
            # Δίκτυο = ΝΕΟΣ λογαριασμός· η επανενεργοποίηση υπάρχοντος φαρμακείου δεν γίνεται δίκτυο εδώ
            raise OnboardingError("network_not_for_reactivation")
        net_opts = None
        if parts["network_count"] > 1:
            # Φάση 2: διαφορετικά ΑΦΜ + τρόπος τιμολόγησης. Ξεχωριστό παραστατικό ⇒ ΟΛΑ τα ΑΦΜ από τώρα.
            from app.services import network_service
            nw = network or {}
            afm_mode = "different" if nw.get("afm_mode") == "different" else "same"
            billing_mode = "per_pharmacy" if (afm_mode == "different" and nw.get("billing_mode") == "per_pharmacy") else "single"
            try:
                members = (network_service.clean_members(parts["network_count"], afm_mode, billing_mode,
                                                         nw.get("members")) if afm_mode == "different" else [])
            except network_service.NetworkError as exc:
                raise OnboardingError(str(exc)) from exc
            net_opts = {"afm_mode": afm_mode, "billing_mode": billing_mode, "members": members}
        # Η δοκιμή δίνεται ΜΟΝΟ από εξουσιοδοτημένο άτομο (adminpanel), ΠΟΤΕ από δημόσια εγγραφή
        is_trial = False
        if parts["total_net"] <= 0 or int((pkg or {}).get("trial_days") or 0) > 0:
            raise OnboardingError("trial_by_invitation")
        # Προωθητικές ενέργειες: ΜΙΑ πηγή (services/promotions.py). Κωδικός που δεν ισχύει = λάθος
        # που βλέπει ο πελάτης, όχι σιωπηλή χρέωση χωρίς την έκπτωση που περίμενε.
        from app.services import promotions
        q = await promotions.quote_signup(
            package=package_code, cycle=billing_cycle or "monthly", returning=bool(reactivate_tid),
            promo_code=promo_code, referral_code=referral_code, buyer_afm=afm,
            buyer_tenant=reactivate_tid, package_net=parts["package_net"], total_net=parts["total_net"],
            addon_prices=parts["addon_prices"])
        if reactivate_tid:
            # ειδική προσφορά σε ισχύ (π.χ. μηνιαία που δεν ανανεώθηκε): η επανενεργοποίηση δεν
            # παρακάμπτει το κλείδωμα πακέτου
            sub0 = await db["subscriptions"].find_one({"tenant_id": reactivate_tid}, {"offer_lock": 1})
            if promotions.offer_lock_blocks(sub0, package_code):
                raise OnboardingError("offer_locked")
        if q["promo_code_valid"] is False:
            raise OnboardingError("promo_code_invalid")
        if q["referral_valid"] is False:
            raise OnboardingError("referral_code_invalid")
        # Καθαρό σύνολο → χρεώσιμο ΜΕ ΦΠΑ (αν οι τιμές είναι καθαρές). create_for_payment αφαιρεί ΦΠΑ στο παραστατικό.
        from app.services.invoice_service import gross_from_price
        # Ό,τι πληρώνει ο χορηγός ΔΕΝ το πληρώνει το φαρμακείο (χρεώνεται στον χορηγό μετά την ΗΔΥΚΑ)
        sponsor = q.get("sponsor")
        amount = gross_from_price(parts["total_net"] - q["discount_net"] - int((sponsor or {}).get("net") or 0),
                                  parts["includes_vat"], country)
        # Τίποτα να πληρώσει (δωρεάν ειδική προσφορά ή όλα από χορηγό) → χωρίς πληρωμή. ΜΟΝΟ από
        # ειδική προσφορά: οι δημόσιες ενέργειες δεν κατεβαίνουν ποτέ κάτω από 1 € (MIN_PAYABLE_NET).
        no_payment = amount <= 0 and any(x.get("audience") == "afm_list" for x in q["promotions"])
        if amount <= 0 and not no_payment:
            raise OnboardingError("invalid_amount")
        status = "paid" if is_trial else ("awaiting_payment" if payment_method == "card" else "awaiting_bank_approval")
        pid = uuid.uuid4().hex
        await db["pending_registrations"].insert_one({
            "_id": pid, "status": status, "is_trial": is_trial,
            "pharmacy_name": pharmacy_name, "country": country,
            "owner_email": owner_email, "owner_name": owner_name, "company": company or {},
            "package_code": package_code, "billing_cycle": billing_cycle or "monthly", "sla": sla_code,
            "seats": chosen_seats, "addons": addons or [], "payment_method": payment_method,
            "network_count": parts["network_count"], "network": net_opts,
            "amount_cents": amount, "created_at": _now(),
            "accepted_terms": bool(accepted_terms), "terms_version": terms_version,
            "terms_accepted_at": _now() if accepted_terms else None,
            "reactivate_tenant_id": reactivate_tid,   # → materialize επαναφέρει τον ΥΠΑΡΧΟΝΤΑ tenant
            "promotions": q["promotions"], "discount_net": q["discount_net"],
            "promo_code": q["promo_code"], "referrer_tenant_id": q["referrer_tenant_id"],
            "price_lock": q["price_lock"],
            "sponsor": sponsor, "no_payment": no_payment,
            "expires_at": _now() + timedelta(hours=2),
        })
        return {"pending_id": pid, "amount_cents": amount, "is_trial": is_trial,
                "promotions": q["promotions"], "no_payment": no_payment,
                "reactivation": bool(reactivate_tid)}

    async def mark_pending_paid(self, pending_id: str, viva_transaction_id: str | None = None,
                                revolut_order_id: str | None = None) -> bool:
        """Καλείται από τα webhooks (signup:<id>) → η pending γίνεται `paid` (idempotent).
        Στέλνει email με link ολοκλήρωσης — καλύπτει IRIS (ασύγχρονο, έως 20') & τυχόν εγκατάλειψη."""
        db = shared_db()
        if viva_transaction_id:   # πληρωμή Viva → η ΙΔΙΑ η Viva πρέπει να δείχνει ΑΥΤΗ την εγγραφή & το ποσό της
            from app.services import viva_service
            p = await db["pending_registrations"].find_one({"_id": pending_id}) or {}
            v = await viva_service.verify_payment(viva_transaction_id, merchant_trns=f"signup:{pending_id}",
                                                  expected_cents=int(p.get("amount_cents") or 0))
            if not v["ok"]:
                from app.services.billing_service import payment_rejected
                await payment_rejected("εγγραφή", str(pending_id), v, int(p.get("amount_cents") or 0))
                return False
        extra: dict = {}
        if revolut_order_id:      # ίδιος κανόνας: η ΙΔΙΑ η Revolut δείχνει ΑΥΤΗ την εγγραφή & το ποσό της
            from app.services import revolut_service
            from app.services.billing_service import payment_rejected
            p = await db["pending_registrations"].find_one({"_id": pending_id}) or {}
            v = await revolut_service.verify_payment(revolut_order_id, reference=f"signup:{pending_id}",
                                                     expected_cents=int(p.get("amount_cents") or 0))
            if not v["ok"]:
                if v.get("reason") != "not_finished":
                    await payment_rejected("εγγραφή", str(pending_id), v, int(p.get("amount_cents") or 0),
                                           provider="revolut")
                return False
            # πληρωμένη εγγραφή χωρίς σωσμένη κάρτα: κανονικός πελάτης, αλλά φαίνεται ως «Χωρίς κάρτα»
            cust = v.get("customer_id")
            extra = {"card_provider": "revolut",
                     "revolut_customer_id": cust if await revolut_service.merchant_method(cust) else None}
        r = await db["pending_registrations"].update_one(
            {"_id": pending_id, "status": {"$in": ["awaiting_payment", "awaiting_bank_approval"]}},
            # paid → επέκταση παραθύρου (7μέρες) ώστε να ΜΗΝ χαθεί αν ο πελάτης δεν ολοκληρώσει άμεσα
            {"$set": {"status": "paid", "viva_transaction_id": viva_transaction_id, "paid_at": _now(),
                      "expires_at": _now() + timedelta(days=7), **extra}})
        if r.modified_count > 0:
            await self._send_completion_email(await db["pending_registrations"].find_one({"_id": pending_id}))
        return r.modified_count > 0

    # Κατάσταση → τι ΠΡΑΓΜΑΤΙΚΑ συνέβη. Η παλιά σελίδα τα έδειχνε όλα μαζί ως «πλήρωσαν αλλά
    # δεν ολοκλήρωσαν», ενώ οι μισές δεν είχαν πληρώσει καθόλου.
    _KIND = {
        "paid": "paid_not_completed",              # πλήρωσε, δεν όρισε κωδικό → ΞΑΝΑΣΤΕΙΛΕ LINK
        "approved": "paid_not_completed",
        "awaiting_bank_approval": "bank_pending",  # τραπεζική κατάθεση → ΕΛΕΓΞΕ & ΕΓΚΡΙΝΕ
        "awaiting_payment": "abandoned",           # ΔΕΝ πλήρωσε → εγκαταλειμμένο ταμείο
        "abandoned": "abandoned",
    }
    _OURS = ("cloudon.gr", "rxvision.gr")

    async def list_incomplete(self, *, include_abandoned: bool = True) -> list[dict]:
        """Εκκρεμείς εγγραφές, ΧΩΡΙΣΤΑ ανά πραγματική κατάσταση.

        Τι διορθώνει (17/09/2026): η λίστα έδειχνε επ' άπειρον κάθε εγκαταλειμμένη απόπειρα
        πληρωμής. Τρεις από τις τέσσερις γραμμές ήταν διαδοχικές προσπάθειες του ΙΔΙΟΥ
        φαρμακείου που τελικά **πλήρωσε και είναι ενεργός πελάτης**, και η τέταρτη ήταν η ίδια
        η CloudOn. Δηλαδή η σελίδα έλεγε «κάποιος πλήρωσε και δεν πήρε συνδρομή» ενώ δεν
        υπήρχε κανείς τέτοιος.
        """
        db = shared_db()
        now = _now()
        out: list[dict] = []
        async for r in db["pending_registrations"].find(
                {"completed_tenant_id": {"$exists": False}, "status": {"$ne": "completed"},
                 "is_trial": {"$ne": True}}).sort("created_at", -1).limit(300):
            kind = self._KIND.get(r.get("status"), "abandoned")
            email = (r.get("owner_email") or "").lower()
            comp = r.get("company") or {}
            if any(email.endswith("@" + d) for d in self._OURS):
                continue                                   # δικοί μας — δεν είναι πελάτες
            afm = (comp.get("afm") or "").strip()
            if afm:
                # Κατέληξε να γίνει πελάτης (συχνά μετά από 2-3 απόπειρες πληρωμής);
                # Τότε δεν εκκρεμεί τίποτα — η γραμμή είναι θόρυβος.
                if await db["tenants"].count_documents(
                        {"$or": [{"company.afm": afm}, {"billing_profile.afm": afm}]}, limit=1):
                    continue
            exp = r.get("expires_at")
            stale = bool(exp and (exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)) < now)
            if kind == "abandoned" and (not include_abandoned):
                continue
            out.append({**r, "kind": kind, "stale": stale})
        return out

    async def expire_stale(self) -> int:
        """Σημειώνει ως «εγκαταλελειμμένες» τις απόπειρες πληρωμής που πέρασε το παράθυρό τους.

        Το `expires_at` γραφόταν αλλά ΔΕΝ το διάβαζε κανείς — γι' αυτό μια απόπειρα του Ιουλίου
        εμφανιζόταν ακόμη τον Σεπτέμβριο ως «εκκρεμής». Τρέχει ΜΕΤΑ το reconcile της Viva, ώστε
        να μη σημειωθεί ποτέ ως εγκαταλελειμμένη μια πληρωμή που απλώς άργησε.
        """
        res = await shared_db()["pending_registrations"].update_many(
            {"status": "awaiting_payment", "expires_at": {"$lt": _now()},
             "completed_tenant_id": {"$exists": False}},
            {"$set": {"status": "abandoned", "abandoned_at": _now()}})
        return res.modified_count

    async def resend_completion(self, pending_id: str) -> bool:
        """Ξαναστέλνει το link ολοκλήρωσης σε PAID εκκρεμή εγγραφή (+ επεκτείνει το παράθυρο)."""
        db = shared_db()
        p = await db["pending_registrations"].find_one({"_id": pending_id})
        if not p or p.get("completed_tenant_id") or p.get("status") != "paid":
            return False
        await db["pending_registrations"].update_one(
            {"_id": pending_id}, {"$set": {"expires_at": _now() + timedelta(days=7)}})
        await self._send_completion_email(p)
        return True

    async def _send_completion_email(self, p: dict | None) -> None:
        """Email «η πληρωμή επιβεβαιώθηκε — όρισε κωδικό & ολοκλήρωσε». Best-effort (ποτέ δεν σπάει)."""
        if not p or not p.get("owner_email"):
            return
        try:
            from app.services import mailer
            link = f"https://app.rxvision.gr/register?pending={p['_id']}"
            html = (f"<p>Γεια σας {p.get('owner_name') or ''},</p>"
                    f"<p>Η πληρωμή για τη συνδρομή <b>{p.get('pharmacy_name') or ''}</b> στο RxVision "
                    f"επιβεβαιώθηκε. Ολοκληρώστε την εγγραφή ορίζοντας τον κωδικό σας:</p>"
                    f"<p><a href=\"{link}\">Ολοκλήρωση εγγραφής</a></p>"
                    f"<p style=\"color:#64748b;font-size:12px\">Ή αντιγράψτε τον σύνδεσμο: {link}</p>")
            await mailer.send_email(p["owner_email"], "RxVision — Ολοκληρώστε την εγγραφή σας", html)
        except Exception:  # noqa: BLE001
            pass

    async def materialize(self, *, pending_id: str, password: str, full_name: str | None = None) -> dict:
        """Δημιουργεί ΤΕΛΙΚΑ τον λογαριασμό (μετά από επιβεβαιωμένη πληρωμή) βάζοντας ο πελάτης κωδικό."""
        db = shared_db()
        p = await db["pending_registrations"].find_one({"_id": pending_id})
        if not p:
            raise OnboardingError("pending_not_found")
        if p.get("status") not in ("paid", "approved"):
            raise OnboardingError("payment_not_confirmed")
        if p.get("completed_tenant_id"):
            raise OnboardingError("already_completed")
        res = await self.register(
            pharmacy_name=p["pharmacy_name"], country=p["country"],
            email=p["owner_email"], password=password,
            full_name=full_name or p.get("owner_name") or p["owner_email"],
            company=p.get("company"), package_code=p.get("package_code"),
            billing_cycle=p.get("billing_cycle"), sla=p.get("sla"),
            seats=p.get("seats"), payment_method=p.get("payment_method") or "card",
            addons=p.get("addons"),
            # trial πακέτο → trialing (activate=False)· paid → active με αποθηκευμένη κάρτα
            activate=not p.get("is_trial"),
            viva_transaction_id=p.get("viva_transaction_id"),
            card_provider=p.get("card_provider"), revolut_customer_id=p.get("revolut_customer_id"),
            reactivate_tenant_id=p.get("reactivate_tenant_id"),
            accepted_terms=p.get("accepted_terms"), terms_version=p.get("terms_version"),
            network_count=int(p.get("network_count") or 1), network=p.get("network"))
        await db["pending_registrations"].update_one(
            {"_id": pending_id}, {"$set": {"status": "completed",
                                           "completed_tenant_id": res["tenant_id"], "completed_at": _now()}})
        if p.get("no_payment"):
            # Πληρωμένη συνδρομή (ΟΧΙ δοκιμή) χωρίς κάρτα: την καλύπτει η ειδική προσφορά/ο χορηγός.
            # Στο τέλος της περιόδου → κανονικό περιθώριο και ανανέωση από τη σύνδεση (expire_overdue).
            await db["subscriptions"].update_one({"tenant_id": res["tenant_id"]}, {"$set": {
                "payment_status": "no_card", "payment_provider": None, "viva_transaction_id": None,
                "payment_source": "sponsor" if (p.get("sponsor") or {}).get("sponsor_id") else "offer"}})
        # Παραστατικό πρώτης συνδρομής (μόνο paid — όχι δωρεάν trial).
        if not p.get("is_trial") and p.get("amount_cents"):
            from app.services import invoice_service
            await invoice_service.create_subscription_invoices(
                tenant_id=res["tenant_id"], kind="subscription", gross_cents=int(p["amount_cents"]),
                description=(f"Συνδρομή RxVision «{(await db['packages'].find_one({'_id': p.get('package_code')}, {'name': 1}) or {}).get('name') or p.get('package_code') or ''}» "
                             f"({invoice_service.cycle_el(p.get('billing_cycle'))}) — πρώτη περίοδος"
                             + "".join(f" · Προσφορά «{x.get('name')}»" for x in p.get("promotions") or []
                                       if x.get("discount_net"))
                             + (" · Μέρος της συνδρομής καλύπτεται από χορηγό" if (p.get("sponsor") or {}).get("net") else "")),
                payment={"method": p.get("payment_method") or "card", "provider": p.get("card_provider") or "viva",
                         "transaction_id": p.get("revolut_order_id") or p.get("viva_transaction_id")})
        if p.get("promotions") or p.get("price_lock"):
            from app.services import promotions
            await promotions.redeem_signup(p, res["tenant_id"])
        return res
