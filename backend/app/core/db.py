"""MongoDB connection + index bootstrap + tenant database resolver.

The TenantDatabaseResolver is the seam that lets us move from the shared-DB model
(MVP) to database-per-tenant (Enterprise) without touching business code.
"""

from __future__ import annotations

import asyncio

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.core.config import settings

_client: AsyncIOMotorClient | None = None
_client_loop: object | None = None  # the event loop the cached client is bound to


def get_client() -> AsyncIOMotorClient:
    """Loop-aware Motor client. The API runs on one persistent event loop (client created once,
    reused). Celery workers run `asyncio.run()` PER TASK → a fresh loop each time; a Motor client
    bound to a previous (now-closed) loop raises 'Event loop is closed'. So when we're running on a
    different loop than the cached client, we recreate it bound to the current loop."""
    global _client, _client_loop
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if _client is None or (loop is not None and loop is not _client_loop):
        if _client is not None:
            try:
                _client.close()
            except Exception:  # noqa: BLE001 — old loop may already be closed; best-effort
                pass
        _client = AsyncIOMotorClient(settings.MONGODB_URI, tz_aware=True)
        _client_loop = loop
    return _client


class TenantDatabaseResolver:
    """Resolves which physical database a tenant's data lives in.

    Today: everyone shares `MONGODB_DB` and isolation is enforced by the
    tenant_id filter in BaseRepository. Tomorrow: dedicated-tier tenants get
    `tenant_<id>` and the resolver returns that DB instead — no other change.
    """

    def resolve(self, *, tenant_id: str, isolation_tier: str = "shared") -> AsyncIOMotorDatabase:
        client = get_client()
        if isolation_tier == "dedicated_db":
            return client[f"tenant_{tenant_id}"]
        return client[settings.MONGODB_DB]


db_resolver = TenantDatabaseResolver()


def shared_db() -> AsyncIOMotorDatabase:
    return get_client()[settings.MONGODB_DB]


# (collection_name, index_spec, options)
INDEXES: list[tuple[str, list[tuple[str, int]], dict]] = [
    ("users", [("tenant_id", 1), ("email", 1)], {"unique": True}),
    # Partner API — πωλήσεις ταμείου. Το ΜΟΝΑΔΙΚΟ (tenant, external_id) ΕΙΝΑΙ η εγγύηση
    # ιδεμποτεντικότητας: ο έλεγχος στον κώδικα δεν πιάνει δύο ΤΑΥΤΟΧΡΟΝΑ αιτήματα με το ίδιο
    # external_id — το ευρετήριο τα πιάνει. Χωρίς αυτό, ένα timeout στον συνεργάτη παράγει
    # διπλό τζίρο στα νούμερα του φαρμακείου.
    ("pos_sales", [("tenant_id", 1), ("external_id", 1)], {"unique": True}),
    ("pos_sales", [("tenant_id", 1), ("sold_at", -1)], {}),
    # Connect — ειδοποιήσεις αλλαγής κατάστασης (ανάγνωση ανά φαρμακείο· σβήνονται μετά από 90 ημέρες)
    ("connect_events", [("tenant_id", 1), ("seen_at", 1), ("created_at", -1)], {}),
    ("connect_events", [("created_at", 1)], {"expireAfterSeconds": 90 * 86400}),
    # Κύπρος (ΓεΣΥ): μία εγγραφή ανά εκτέλεση — το unique κάνει το ξανά-ανέβασμα ακίνδυνο
    ("cy_dispensings", [("tenant_id", 1), ("dispensing_id", 1)], {"unique": True}),
    ("cy_dispensings", [("tenant_id", 1), ("dispensed_at", -1)], {}),
    ("cy_dispensings", [("tenant_id", 1), ("prescription_id", 1)], {}),
    ("cy_dispensings", [("tenant_id", 1), ("patient_ref", 1)], {}),
    ("cy_patients", [("tenant_id", 1), ("pseudo_id", 1)], {"unique": True}),
    ("cy_portal_requests", [("tenant_id", 1), ("status", 1), ("created_at", -1)], {}),
    ("cy_portal_requests", [("expires_at", 1)], {"expireAfterSeconds": 0}),
    ("cy_settlements", [("tenant_id", 1), ("month", 1)], {"unique": True}),
    # ανάκληση παρτίδας: αναζήτηση στο EMVS των γραμμών
    ("cy_dispensings", [("tenant_id", 1), ("lines.emvs.lot", 1)], {}),
    ("pos_sales", [("tenant_id", 1), ("lines.barcode", 1)], {}),
    ("api_keys", [("key_hash", 1)], {"unique": True}),
    ("api_keys", [("tenant_id", 1)], {}),
    # γέφυρα «πελάτης εμπορικού ↔ ασθενής»: μοναδική ανά φαρμακείο, + ανάστροφη αναζήτηση
    ("partner_customers", [("tenant_id", 1), ("customer_ref", 1)], {"unique": True}),
    ("partner_customers", [("tenant_id", 1), ("patient_ref", 1)], {}),
    # ιδεμποτεντικές πιστώσεις/εξαργυρώσεις ταμείου (dedup_key) — ο φύλακας του «ποτέ διπλά»
    ("loyalty_ledger", [("tenant_id", 1), ("dedup_key", 1)], {"sparse": True}),
    ("roles", [("tenant_id", 1), ("key", 1)], {"unique": True}),
    # back-office RBAC: ομάδες δικαιωμάτων + αναζήτηση μελών ανά ομάδα
    ("platform_groups", [("name", 1)], {"unique": True}),
    ("platform_admins", [("group_ids", 1)], {}),
    ("pharmacies", [("tenant_id", 1)], {}),
    ("prescription_executions", [("tenant_id", 1), ("source", 1), ("external_id", 1)], {"unique": True}),
    ("vaccinations", [("tenant_id", 1), ("source", 1), ("external_id", 1)], {"unique": True}),
    ("vaccinations", [("tenant_id", 1), ("executed_at", -1)], {}),
    ("vaccinations", [("tenant_id", 1), ("patient_ref", 1)], {}),
    ("vaccinations", [("tenant_id", 1), ("barcode", 1)], {}),
    ("vaccination_campaigns", [("tenant_id", 1), ("active", 1)], {}),
    ("patient_notes", [("tenant_id", 1), ("patient_ref", 1), ("at", -1)], {}),
    ("rx_requests", [("tenant_id", 1), ("status", 1), ("created_at", -1)], {}),
    ("rx_requests", [("account_id", 1)], {}),
    ("loyalty_ledger", [("tenant_id", 1), ("patient_ref", 1), ("at", -1)], {}),
    ("loyalty_config", [("tenant_id", 1)], {"unique": True}),
    ("loyalty_rewards", [("tenant_id", 1), ("active", 1)], {}),
    ("loyalty_members", [("tenant_id", 1), ("patient_ref", 1)], {"unique": True}),
    ("patient_measurements", [("tenant_id", 1), ("patient_ref", 1), ("kind", 1), ("at", -1)], {}),
    ("patient_ai_advice", [("tenant_id", 1), ("patient_ref", 1)], {"unique": True}),
    # ΑΠΟΘΗΚΗ (pharmacy_products): ΕΛΕΙΠΑΝ εντελώς μέχρι 18/11/2026 — 131.000 είδη χωρίς κανένα
    # ευρετήριο → κάθε αναζήτηση είδους διάβαζε ΟΛΗ τη συλλογή (Αποθήκη, e-shop, ενημέρωση καταλόγου:
    # ~13 εγγραφές/δευτ.). Τα ερωτήματα είναι πάντα ανά φαρμακείο + barcode ή + όνομα (ταξινόμηση).
    ("pharmacy_products", [("tenant_id", 1), ("barcode", 1)], {}),
    ("pharmacy_products", [("tenant_id", 1), ("name", 1)], {}),
    ("pharmacy_products", [("tenant_id", 1), ("type", 1)], {}),
    # Κύπρος — κοινός κατάλογος ειδών PharmacyOne
    ("cy_catalog_items", [("active", 1), ("raw.supergroup", 1)], {}),
    ("cy_catalog_items", [("seen_at", 1)], {}),
    ("pharmacy_duties", [("tenant_id", 1), ("date", 1)], {}),
    ("pharmacy_exceptions", [("tenant_id", 1), ("date", 1)], {"unique": True}),
    ("prescription_executions", [("tenant_id", 1), ("executed_at", -1)], {}),
    ("prescription_executions", [("tenant_id", 1), ("doctor_id", 1), ("executed_at", -1)], {}),
    ("prescription_executions", [("tenant_id", 1), ("fund_id", 1), ("executed_at", -1)], {}),
    ("prescription_executions", [("tenant_id", 1), ("icd10", 1)], {}),
    ("prescription_executions", [("tenant_id", 1), ("next_open_date", 1)], {}),
    ("prescription_executions", [("tenant_id", 1), ("patient_ref", 1)], {}),
    ("prescription_executions", [("tenant_id", 1), ("repeat_root", 1)], {}),
    # Ο Σύμβουλος: «επαναλήψεις που λήγουν» σαρώνει παράθυρο valid_until ανά φαρμακείο.
    ("prescription_executions", [("tenant_id", 1), ("valid_until", 1)], {}),
    # Loyalty v3 (03/12/2026): προσφορές, κινήσεις (μία ανά πώληση — idempotent), ιστορικό αλλαγών
    ("loyalty_offers", [("tenant_id", 1), ("sort_order", 1)], {}),
    ("loyalty_events", [("tenant_id", 1), ("source_ref", 1)], {"unique": True}),
    ("loyalty_events", [("tenant_id", 1), ("performed_at", -1)], {}),
    ("loyalty_audit_log", [("tenant_id", 1), ("at", -1)], {}),
    ("loyalty_ledger", [("tenant_id", 1), ("patient_ref", 1), ("kind", 1), ("offer_id", 1)], {"sparse": True}),
    # δίκτυα φαρμακείων (network_service): ένα δίκτυο ανά κεντρικό· υποκαταστήματα → κεντρικό
    ("pharmacy_networks", [("head_tenant_id", 1)], {"unique": True}),
    ("subscriptions", [("network_head", 1)], {"sparse": True}),
    # εγγραφές που περιμένουν το κουπόνι της φάσης τους (coupon_refresh) — μικρό, μόνο τα true
    ("prescription_executions", [("tenant_id", 1), ("coupons_stale", 1)],
     {"partialFilterExpression": {"coupons_stale": True}, "name": "coupons_stale_partial"}),
    # GLOBAL (cross-tenant) — powers the cross-tenant contamination guard in the ingestion engine:
    # a prescription barcode must live under exactly ONE tenant.
    ("prescription_executions", [("external_id", 1), ("source", 1)], {"name": "guard_external_id_source"}),
    ("prescription_items", [("tenant_id", 1), ("execution_id", 1)], {}),
    ("prescription_items", [("tenant_id", 1), ("product_id", 1), ("executed_at", -1)], {}),
    ("prescription_items", [("tenant_id", 1), ("category", 1), ("executed_at", -1)], {}),
    ("prescription_items", [("tenant_id", 1), ("executed_at", -1)], {}),
    ("prescription_items", [("tenant_id", 1), ("is_executed", 1)], {}),
    # GTIN κουπονιού QR → φάρμακο (όνομα δανεικού από το QR, ταύτιση δανεικού με συνταγή)
    ("prescription_items", [("details.coupons.qr_product_code", 1)], {}),
    ("doctors", [("tenant_id", 1), ("full_name", 1)], {}),
    ("patients_anonymized", [("tenant_id", 1), ("pseudo_id", 1)], {"unique": True}),
    ("patients_anonymized", [("tenant_id", 1), ("lifecycle", 1)], {}),
    ("patients_anonymized", [("tenant_id", 1), ("full_name", 1)], {}),
    ("patients_anonymized", [("tenant_id", 1), ("amka", 1)], {}),
    ("patients_anonymized", [("tenant_id", 1), ("last_seen_at", -1)], {}),
    # Ομάδες ασφαλισμένων (οικογένειες & — Φάση 2 — δομές φροντίδας)
    ("patient_groups", [("tenant_id", 1), ("kind", 1), ("name", 1)], {}),
    # «σε ποιες ομάδες ανήκει αυτός;» — το ρωτά η Εικόνα Πελάτη σε κάθε άνοιγμα
    ("patient_groups", [("tenant_id", 1), ("members.pseudo_id", 1)], {}),
    # Καθολικό δομών φροντίδας — εισπράξεις & χειροκίνητες χρεώσεις (οι συμμετοχές ΠΑΡΑΓΟΝΤΑΙ)
    ("care_ledger", [("tenant_id", 1), ("group_id", 1), ("at", -1)], {}),
    # Εξουσιοδοτήσεις φροντίδας — ποιος βλέπει ποιον στην πύλη (και οι δύο κατευθύνσεις)
    ("care_authorizations", [("tenant_id", 1), ("grantee_pseudo", 1), ("revoked_at", 1)], {}),
    ("care_authorizations", [("tenant_id", 1), ("grantor_pseudo", 1), ("revoked_at", 1)], {}),
    ("patient_contacts", [("tenant_id", 1), ("marketing_consent", 1)], {}),
    ("patient_contacts", [("tenant_id", 1), ("mobile", 1)], {}),
    ("patient_contacts", [("tenant_id", 1), ("email", 1)], {}),
    ("products", [("tenant_id", 1), ("barcode", 1)], {"unique": True}),
    ("products", [("tenant_id", 1), ("margin_pct", 1)], {}),
    ("products", [("tenant_id", 1), ("category", 1)], {}),
    ("price_changes", [("direction", 1), ("changed_at", -1)], {}),
    ("future_prescriptions", [("tenant_id", 1), ("expected_open_date", 1), ("status", 1)], {}),
    ("future_prescriptions", [("tenant_id", 1), ("patient_ref", 1)], {}),
    ("future_prescriptions", [("tenant_id", 1), ("source_execution_id", 1)], {}),
    ("coach_findings", [("tenant_id", 1), ("last_day", -1)], {}),
    ("coach_findings", [("tenant_id", 1), ("signal", 1)], {}),
    ("coach_days", [("tenant_id", 1), ("day", -1)], {"unique": True}),
    # Καμπάνιες: το unique key είναι Η ΕΓΓΥΗΣΗ ότι κανείς δεν λαμβάνει (και δεν χρεώνεται) δύο φορές.
    ("comm_recipients", [("key", 1)], {"unique": True}),
    ("comm_recipients", [("campaign_id", 1), ("status", 1)], {}),
    ("comm_recipients", [("status", 1), ("claimed_at", 1)], {}),
    ("comms_campaigns", [("tenant_id", 1), ("status", 1), ("created_at", -1)], {}),
    ("comms_campaigns", [("status", 1), ("scheduled_at", 1)], {}),
    ("patient_contacts", [("tenant_id", 1), ("unsubscribed_at", 1)], {}),
    ("comm_audiences", [("tenant_id", 1), ("updated_at", -1)], {}),
    ("comm_automations", [("tenant_id", 1), ("active", 1)], {}),
    ("comm_automation_runs", [("automation_id", 1), ("patient_ref", 1)], {"unique": True}),
    ("comm_events", [("tenant_id", 1), ("campaign_id", 1), ("kind", 1)], {}),
    ("announcements", [("active", 1), ("priority", -1)], {}),
    ("announcement_events", [("announcement_id", 1), ("tenant_id", 1), ("user_id", 1)], {"unique": True}),
    ("announcement_requests", [("status", 1), ("created_at", -1)], {}),
    ("profitability_snapshots", [("tenant_id", 1), ("period", 1), ("dimension", 1)], {}),
    ("sync_jobs", [("tenant_id", 1), ("source", 1), ("started_at", -1)], {}),
    # 08/12/2026 — από τα slow queries της παραγωγής (τεχνικός έλεγχος ταχύτητας):
    #  · ο φύλακας «κολλημένων» συγχρονισμών έκανε πλήρη σάρωση sync_jobs 292 φορές/ημέρα
    ("sync_jobs", [("status", 1), ("updated_at", 1)], {}),
    #  · η διαθεσιμότητα Profarm ενημερώνει ανά profarm_pid → 41.565 έγγραφα/ενημέρωση, 1.120/ημέρα
    ("pharmacy_products", [("tenant_id", 1), ("profarm_pid", 1)],
     {"partialFilterExpression": {"profarm_pid": {"$type": "string"}}}),
    #  · SoftOne ERP: κάθε σελίδα αποθέματος ενημερώνει ανά erp_mtrl (services/softone_erp.py)
    ("pharmacy_products", [("tenant_id", 1), ("erp_mtrl", 1)],
     {"partialFilterExpression": {"erp_mtrl": {"$type": "int"}}}),
    ("pharmacy_products", [("tenant_id", 1), ("erp_source", 1), ("erp_ref", 1)],
     {"partialFilterExpression": {"erp_source": {"$type": "string"}}}),
    #  · «νέοι πελάτες σήμερα»: ύπαρξη προηγούμενης εκτέλεσης ανά πελάτη
    ("prescription_executions", [("tenant_id", 1), ("patient_ref", 1), ("executed_at", -1)], {}),
    #  · self-heal «άυλη»: εκτελέσεις χωρίς details.intangible (ερώτημα `None` → χρησιμοποιεί index)
    ("prescription_executions", [("tenant_id", 1), ("details.intangible", 1), ("executed_at", -1)], {}),
    ("audit_logs", [("tenant_id", 1), ("at", -1)], {}),
    # Lead Engine (platform-level). Το `leads` ταξινομείται σχεδόν πάντα με σκορ μέσα σε καρτέλα.
    ("leads", [("stage", 1), ("status", 1), ("score.value", -1)], {}),
    ("leads", [("assigned_to", 1), ("status", 1)], {}),
    ("leads", [("next_action.due_at", 1)], {}),
    ("leads", [("tenant_id", 1)], {"sparse": True}),
    ("lead_events", [("lead_key", 1), ("at", -1)], {}),
    ("lead_events", [("kind", 1), ("at", -1)], {}),
    ("lead_notes", [("lead_key", 1), ("at", -1)], {}),
    ("lead_tasks", [("status", 1), ("due_at", 1)], {}),
    ("lead_tasks", [("lead_key", 1), ("due_at", 1)], {}),
    ("lead_status_history", [("lead_key", 1), ("at", -1)], {}),
    # Μόνιμο ημερολόγιο αλλαγών πακέτου (ποιος άλλαξε σε τι και πότε).
    ("plan_change_log", [("at", -1)], {}),
    ("plan_change_log", [("tenant_id", 1), ("at", -1)], {}),
    # Ιστορικό παύσης/επανεκκίνησης συγχρονισμού ΗΔΥΚΑ (ληγμένη συνδρομή).
    ("sync_events", [("tenant_id", 1), ("at", -1)], {}),
    # Προσωπικό μενού & μενού ανά ρόλο (_id = "u|<user>" ή "r|<tenant>|<role>").
    ("nav_prefs", [("tenant_id", 1), ("kind", 1)], {}),
    # Ιστορικό συνδέσεων (ΧΩΡΙΣ TTL — είναι το αρχείο· το user_sessions είναι το «τώρα»).
    ("session_log", [("started_at", -1)], {}),
    ("session_log", [("tenant_id", 1), ("started_at", -1)], {}),
    ("session_log", [("ended_at", 1)], {}),
    # Υγεία κόμβου (μία γραμμή ανά κόμβο) + ημερολόγιο αυτοδιορθώσεων (90 ημέρες).
    ("node_health", [("at", -1)], {}),
    ("node_health_events", [("at", -1)], {"expireAfterSeconds": 90 * 24 * 3600}),
    # ιστορικό βραδινού ελέγχου ακυρώσεων (ο νυχτερινός αυτοέλεγχος ελέγχει ότι έτρεξε για όλους)
    ("cancellation_runs", [("at", -1)], {"expireAfterSeconds": 90 * 24 * 3600}),
    ("cancellation_runs", [("tenant_id", 1), ("at", -1)], {}),
    ("module_settings", [("tenant_id", 1), ("module", 1)], {"unique": True}),
    ("subscriptions", [("tenant_id", 1)], {"unique": True}),
    ("tenants", [("slug", 1)], {"unique": True}),
    ("tenants", [("referral_code", 1)], {"unique": True, "sparse": True}),
    ("promotions", [("code", 1)], {"unique": True, "partialFilterExpression": {"code": {"$type": "string"}}}),
    ("promotion_redemptions", [("promotion_id", 1), ("at", -1)], {}),
    ("special_offer_afms", [("afm", 1), ("status", 1)], {}),
    ("special_offer_afms", [("promotion_id", 1), ("added_at", -1)], {}),
    ("sponsors", [("afm", 1)], {"unique": True}),
    ("sponsor_charges", [("sponsor_id", 1), ("at", -1)], {}),
    # concurrent-session tracking (seat cap): fast live-count per tenant + TTL reaper so a
    # closed/idle browser frees its seat (delete 15′ after last activity — well past the 10′ live window).
    ("user_sessions", [("tenant_id", 1), ("last_active_at", -1)], {}),
    ("user_sessions", [("last_active_at", 1)], {"expireAfterSeconds": 900}),
    # patient-registration OTP challenges — TTL-reaped at their own expiry (expires_at is a Date)
    ("patient_otp_challenges", [("expires_at", 1)], {"expireAfterSeconds": 0}),
    # CSP violation reports — bounded telemetry, auto-expire after 7 days
    ("csp_reports", [("at", 1)], {"expireAfterSeconds": 7 * 24 * 3600}),
    # Webhook replay-dedup keys (Revolut) — _id is the dedup key; reap after 24h
    ("webhook_dedup", [("at", 1)], {"expireAfterSeconds": 24 * 3600}),
    # Per-tenant daily LLM usage meters. ⚠ ΗΤΑΝ 2 ΗΜΕΡΕΣ — και αυτό ΑΚΥΡΩΝΕ ΤΑ ΦΡΕΝΑ ΤΟΥ AI.
    # Το TTL μπήκε όταν η συλλογή κρατούσε ΜΟΝΟ το ημερήσιο cap του Prescriptor (χρειάζεται μόνο
    # το «σήμερα»). Μετά χτίστηκε πάνω της ο ΠΡΟΫΠΟΛΟΓΙΣΜΟΣ σε ευρώ, που αθροίζει ΜΗΝΑ/ΕΤΟΣ
    # (`ai_quota.spent_cents_in_period`) — αλλά η Mongo έσβηνε κάθε εγγραφή μετά από 2 μέρες.
    # Αποτέλεσμα: το «ξοδεύτηκε» μηδενιζόταν διαρκώς, ο προϋπολογισμός ΔΕΝ γέμιζε ΠΟΤΕ και το
    # φρένο δεν έπιανε ποτέ — ούτε στις δοκιμαστικές συνδρομές. (Εντοπίστηκε 24/09/2026.)
    # 400 ημέρες: καλύπτει μήνα ΚΑΙ έτος, με φραγμένο μέγεθος (~1 έγγραφο/φαρμακείο/ημέρα).
    ("llm_daily_usage", [("at", 1)], {"expireAfterSeconds": 400 * 24 * 3600}),
    # Per-message delivery log (SMS/Viber/email via central Apifon): history UI + DLR lookup.
    ("sent_messages", [("tenant_id", 1), ("created_at", -1)], {}),
    ("sent_messages", [("provider_message_id", 1)], {"sparse": True}),
]


async def ensure_indexes() -> None:
    """Idempotent — runs on startup so deploys keep indexes in sync.

    ΠΡΟΣΟΧΗ ΣΤΑ TTL: η `create_index` ΔΕΝ αλλάζει το `expireAfterSeconds` ενός ευρετηρίου που
    υπάρχει ήδη — σκάει με σύγκρουση επιλογών. Χωρίς τον χειρισμό από κάτω, μια διόρθωση TTL
    στον κώδικα δεν έφτανε ΠΟΤΕ στην παραγωγή και το λάθος έμενε ζωντανό σιωπηλά.
    """
    from pymongo.errors import OperationFailure

    db = shared_db()
    for coll, keys, opts in INDEXES:
        try:
            await db[coll].create_index(keys, **opts)
        except OperationFailure as e:
            ttl = opts.get("expireAfterSeconds")
            if ttl is None or "IndexOptionsConflict" not in str(e) and e.code != 85:
                raise
            name = "_".join(f"{k}_{d}" for k, d in keys)
            await db.command({"collMod": coll,
                              "index": {"name": name, "expireAfterSeconds": ttl}})


async def reap_orphan_jobs() -> int:
    """Delete sync_jobs stuck in 'running' with a stale heartbeat (>15min, no live worker).
    Worker restarts orphan in-flight Celery tasks, leaving dead 'running' records that are
    pure noise (the data they ingested stays). Removed entirely so the history stays clean."""
    from datetime import datetime, timedelta, timezone
    cutoff = datetime.now(tz=timezone.utc) - timedelta(minutes=15)
    res = await shared_db()["sync_jobs"].delete_many(
        {"status": "running", "$or": [
            {"updated_at": {"$lt": cutoff}},
            {"updated_at": {"$exists": False}, "started_at": {"$lt": cutoff}},
        ]})
    return res.deleted_count
