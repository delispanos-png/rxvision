"""Celery app — ingestion sync, GDPR jobs, nightly snapshots."""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.core.config import settings

celery_app = Celery(
    "rxvision",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=["app.workers.ingestion", "app.workers.snapshots",
             "app.workers.billing", "app.workers.optical", "app.workers.reminders",
             "app.workers.ops_health", "app.workers.copilot_routines",
             "app.workers.capacity", "app.workers.cy_pharmacyone",
             "app.workers.contacts_backfill", "app.workers.death_sweep",
             "app.workers.area_canonical", "app.workers.supplier_photos",
             "app.workers.catalog_categories",
             "app.workers.coach", "app.workers.comms",
        "app.workers.leads",
        "app.workers.sessions",
        "app.workers.connect",
        "app.workers.integrity",
        "app.workers.intelligence_warm",
        "app.workers.self_heal",
        "app.workers.softone_erp",
    ],
)

# ── ΔΡΟΜΟΛΟΓΗΣΗ: χωριστοί δρόμοι ανά ΕΙΔΟΣ δουλειάς ─────────────────────────────────────
# ΤΟ ΠΡΟΒΛΗΜΑ (incident 19/09/2026): σχεδόν ΤΑ ΠΑΝΤΑ έτρεχαν σε ΜΙΑ ουρά με 6 θέσεις. Οι
# συγχρονισμοί ΗΔΥΚΑ (14 φαρμακεία × λεπτά ο καθένας, κάθε 5′) τις γέμιζαν και πίσω τους
# περίμεναν email ανάκτησης κωδικού, SMS, παραστατικά, παραγγελίες e-shop. Δηλαδή ΕΝΑ αργό
# φαρμακείο καθυστερούσε τον κωδικό ενός πελάτη — και όταν κόλλησε η ουρά, κόλλησαν ΟΛΑ.
#
# ΚΑΝΟΝΑΣ, ΟΧΙ ΛΙΣΤΑ: η δρομολόγηση γίνεται ανά module, ώστε κάθε ΝΕΑ εργασία που θα
# προσθέσουμε να μπαίνει ΑΥΤΟΜΑΤΑ στον σωστό δρόμο χωρίς να το θυμάται κανείς. Οι εξαιρέσεις
# είναι ρητές και λίγες — και κάθε μία έχει λόγο γραμμένο δίπλα της.
_QUEUE_BY_MODULE = {
    "ingestion": "sync",            # ΗΔΥΚΑ — αργά, κανείς δεν περιμένει μπροστά στην οθόνη
    "death_sweep": "sync",
    "contacts_backfill": "sync",
    "snapshots": "maintenance",     # νυχτερινά, βαριά
    "area_canonical": "maintenance",
    "catalog_categories": "maintenance",
    "supplier_photos": "maintenance",
    "leads": "maintenance",
    "integrity": "maintenance",     # νυχτερινός αυτοέλεγχος δεδομένων — κανείς δεν περιμένει
    "intelligence_warm": "maintenance",   # προετοιμασία Patient Intelligence — κανείς δεν περιμένει
    "cy_pharmacyone": "sync",       # Κύπρος: εξωτερικό API PharmacyOne — αργό, κανείς δεν περιμένει
    "softone_erp": "sync",          # SoftOne ERP φαρμακείων: εξωτερικό API — αργό, κανείς δεν περιμένει
    # Ό,τι δεν αναφέρεται εδώ → "fast": comms, reminders, billing, sessions, coach,
    # copilot_routines, ops_health, capacity. Κοινό τους: κάποιος ΑΝΘΡΩΠΟΣ περιμένει
    # (ο φύλακας διαθεσιμότητας κόμβου είναι ελαφρύς και το παράθυρο αποθέματος στενό).
}

_QUEUE_BY_TASK = {
    # Βαριά, με δικό τους δρόμο από παλιά — μένουν ως έχουν.
    "app.workers.ingestion.hdika_backfill": "backfill",
    "app.workers.optical.process_scan": "optical",
    # ΟΙ ΦΥΛΑΚΕΣ ΤΟΥ ΣΥΓΧΡΟΝΙΣΜΟΥ ΠΑΝΕ ΣΤΟΝ ΓΡΗΓΟΡΟ ΔΡΟΜΟ: αν έμπαιναν στο "sync", ένας
    # κολλημένος συγχρονισμός θα μπλόκαρε και το ίδιο το ξεκόλλημά του — ο φύλακας δεν
    # επιτρέπεται να περιμένει πίσω από αυτό που φυλάει.
    "app.workers.ingestion.reap_stalled_sync": "fast",
    "app.workers.ingestion.notify_hdika_auth_paused": "fast",
    "app.workers.ingestion.recheck_gateway_paused": "fast",   # μία γρήγορη σύνδεση — όχι πίσω από συγχρονισμούς
    "app.workers.ingestion.remind_monthly_hdika_password": "fast",
    # Νυχτερινά καθαρίσματα — δεν δικαιούνται θέση «γρήγορου».
    "app.workers.billing.purge_orphan_data": "maintenance",
    "app.workers.billing.purge_expired_trials": "maintenance",
    "app.workers.billing.verify_special_offers": "maintenance",
    "app.workers.reminders.purge_old_data": "maintenance",
    "app.workers.optical.purge_old_scans": "maintenance",
}


def _route_task(name, args=None, kwargs=None, options=None, task=None, **kw):
    """Ποιος δρόμος για κάθε εργασία. None → μένει στην προεπιλογή."""
    if not name or not name.startswith("app.workers."):
        return None
    explicit = _QUEUE_BY_TASK.get(name)
    if explicit:
        return {"queue": explicit}
    parts = name.split(".")
    module = parts[2] if len(parts) > 2 else ""
    return {"queue": _QUEUE_BY_MODULE.get(module, "fast")}


celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_default_retry_delay=60,
    # Long backfills (>1h) were being redelivered by Redis' default 1h visibility timeout,
    # spawning duplicate concurrent runs that raced over the same window. Raise to 12h.
    broker_transport_options={
        "visibility_timeout": 43200,
        # ΤΟ ΣΗΜΕΙΟ ΠΟΥ ΑΠΕΤΥΧΕ ΣΤΙΣ 19/09/2026: ο κόμβος του Redis έπεσε απότομα στη 01:11.
        # Ο beat ξανασυνδέθηκε· οι workers ΟΧΙ — έμειναν βουβοί 9 ώρες με «Broken pipe» και
        # κανένα φαρμακείο δεν συγχρονίστηκε. Χωρίς keepalive, η σπασμένη σύνδεση δεν
        # ανιχνεύεται ποτέ: η διεργασία «περιμένει» σε ένα socket που δεν υπάρχει πια.
        "socket_keepalive": True,
        "retry_on_timeout": True,
        "health_check_interval": 30,   # ενεργός έλεγχος — δεν περιμένουμε να «μιλήσει» ο άλλος
    },
    # Ξανασυνδέσου ΓΙΑ ΠΑΝΤΑ, και στην εκκίνηση και εν ώρα λειτουργίας. Η προεπιλογή τα
    # παρατά μετά από λίγες προσπάθειες — δηλαδή ακριβώς ό,τι δεν θέλουμε όταν ο broker
    # λείπει για δύο λεπτά.
    broker_connection_retry=True,
    broker_connection_retry_on_startup=True,
    broker_connection_max_retries=None,
    redis_socket_keepalive=True,
    redis_retry_on_timeout=True,
    task_default_queue="celery",
    # ── ΧΡΟΝΙΚΑ ΟΡΙΑ (safety net κατά του «wedge») ──────────────────────────────────
    # Χωρίς όριο, ένα κολλημένο task (π.χ. αργό Mongo query στο νυχτερινό maintenance) κρατά τη
    # θέση του worker ΓΙΑ ΠΑΝΤΑ· 2 τέτοια (concurrency=2) = νεκρός worker → σταματά όλη η ουρά
    # (incident 2026-09-05: 13ωρο κενό συγχρονισμού ΗΔΥΚΑ). Global default: 10′ soft / 15′ hard —
    # πολύ πάνω από κάθε incremental sync, αλλά εγγυάται ότι το χειρότερο wedge = 15′ (όχι 13h).
    # Τα βαριά tasks παίρνουν μεγαλύτερα όρια παρακάτω (task_annotations) ώστε να μη διακόπτονται.
    task_soft_time_limit=600,     # SoftTimeLimitExceeded (catchable) στα 10′
    task_time_limit=900,          # SIGKILL στα 15′ — ελευθερώνει τη θέση ό,τι κι αν συμβαίνει
    # Optical-audit scans (interactive) + heavy historical backfills get DEDICATED queues so they
    # never block the fast 5-min incrementals (and vice-versa).
    task_routes=(_route_task,),
    # Per-task overrides: μεγάλα ιστορικά backfills, οπτικές σαρώσεις & νυχτερινά snapshots/retention
    # δουλεύουν νόμιμα πολλή ώρα — τους δίνουμε άνετα όρια ώστε το global 15′ να μην τα σκοτώνει.
    task_annotations={
        "app.workers.ingestion.hdika_backfill":   {"soft_time_limit": 5400, "time_limit": 6000},  # 90′/100′
        "app.workers.optical.process_scan":        {"soft_time_limit": 1200, "time_limit": 1500},  # 20′/25′
        "app.workers.snapshots.compute_nightly":   {"soft_time_limit": 5400, "time_limit": 6000},
        "app.workers.snapshots.apply_retention":   {"soft_time_limit": 3600, "time_limit": 4200},
        "app.workers.ingestion.dispatch_deep_reconcile_weekly": {"soft_time_limit": 3600, "time_limit": 4200},
        # βραδινός έλεγχος ακυρώσεων: 40 ημέρες × αναζήτηση ΗΔΥΚΑ ανά ημέρα (02/11/2026, ως τότε 15)
        "app.workers.ingestion.reconcile_cancellations": {"soft_time_limit": 1800, "time_limit": 2100},  # 30′/35′
    },
)

# Periodic schedule (beat). Per-tenant incremental sync fans out from the dispatcher.
celery_app.conf.beat_schedule = {
    # Καμπάνιες: δίχτυ ασφαλείας — ξεκινά όσες περιμένουν, ξεκολλά παραλήπτες που έμειναν
    # στη μέση, συνεχίζει όσες πάγωσαν από έλλειψη υπολοίπου.
    "comms-sweep-campaigns": {
        "task": "app.workers.comms.sweep_campaigns",
        "schedule": crontab(minute="*/5"),
    },
    # Αυτοματισμοί: 09:00 Αθήνας (06:00 UTC) — ώρα που ένα μήνυμα δεν ενοχλεί.
    "comms-run-automations": {
        "task": "app.workers.comms.run_automations",
        "schedule": crontab(hour=6, minute=15),
    },
    # Ο Σύμβουλος — πρωινό μήνυμα 07:30 Αθήνας (04:30 UTC θέρος/05:30 χειμώνα· το task
    # ελέγχει από μόνο του ότι δεν έστειλε ήδη σήμερα).
    # Ο Σύμβουλος: το task χτυπά ΚΑΘΕ ΩΡΑ και στέλνει μόνο όταν είναι η ώρα που όρισε το
    # φαρμακείο (ρυθμίσεις ανά tenant, ώρα Αθήνας).
    # Ιστορικό συνδέσεων: κλείσιμο γραμμών που έμειναν ανοιχτές (κλειστός browser).
    # Κάθε 2΄: το TTL σβήνει τη συνεδρία 15΄ μετά την τελευταία κίνηση, οπότε υπάρχει άνετο
    # περιθώριο να προλάβει ο σαρωτής — και η διάρκεια βγαίνει από την ΤΕΛΕΥΤΑΙΑ ΚΙΝΗΣΗ, όχι
    # από την ώρα που το πρόσεξε.
    "sessions-sweep": {
        "task": "app.workers.sessions.sweep",
        "schedule": crontab(minute="*/2"),
    },
    # Lead Engine — προβολή leads· ΚΑΜΙΑ αποστολή σε φαρμακείο (Φάση 1)
    "leads-project": {
        "task": "app.workers.leads.project",
        "schedule": crontab(minute=10),
    },
    "leads-digest": {
        "task": "app.workers.leads.digest",
        "schedule": crontab(hour=6, minute=30),
    },
    "coach-daily-briefing": {
        "task": "app.workers.coach.daily_briefing",
        "schedule": crontab(minute=35),
    },
    "coach-escalate-stale": {
        "task": "app.workers.coach.escalate_stale",
        "schedule": crontab(hour=6, minute=20),
    },
    "hdika-incremental-dispatch": {
        "task": "app.workers.ingestion.dispatch_incremental_sync",
        "schedule": crontab(minute="*/5"),
    },
    "access-aggregate": {   # πολιτική πρόσβασης: μετρητές αιτημάτων/λεπτό → ιστόγραμμα (Φάση 0, μέτρηση)
        "task": "app.workers.sessions.aggregate_access",
        "schedule": crontab(minute="*/5"),
    },
    "reap-stalled-sync": {  # watchdog: kill sync jobs with no progress >10min
        "task": "app.workers.ingestion.reap_stalled_sync",
        "schedule": crontab(minute="*/2"),
    },
    # (Απενεργοποιημένο) rx φωτο-σάρωση Profarm — σχεδόν μηδενική απόδοση (τα φάρμακα δεν έχουν φωτο).
    # Οι φωτο έρχονται από την «Εισαγωγή OTC/παραφαρμάκων» (profarm-import). Ξανα-ενεργοποίησε αν χρειαστεί.
    # "profarm-photo-sync": {
    #     "task": "app.workers.supplier_photos.profarm_sync_tick",
    #     "schedule": crontab(minute="*/2"),
    # },
    # Εισαγωγή προϊόντων OTC/παραφαρμάκων από Profarm — ήπιο chunk κάθε 15 λεπτά (μόνο με ενεργό job).
    # ΓΙΑΤΙ ΟΧΙ ΚΑΘΕ 2΄ (ως 24/09/2026): ο importer έχει ΔΙΚΟ του κύκλο 6 ωρών ανά κατηγορία και
    # παραλείπει ό,τι συγχρονίστηκε πρόσφατα — άρα τα 720 περάσματα/μέρα δεν έφερναν τίποτα
    # νωρίτερα· έπιαναν θέση εργάτη και χτυπούσαν τον προμηθευτή χωρίς λόγο.
    # Κατάλογος φαρμάκων ΗΔΥΚΑ + τιμές συνταγογραφούμενων σε όλες τις αποθήκες — ΚΑΘΗΜΕΡΙΝΑ 04:30 Αθήνας
    # (ως 20/10/2026 είχε τρέξει ΜΙΑ φορά, 26/06· κανείς δεν το καλούσε)
    "hdika-medicine-catalog-daily": {
        "task": "app.workers.ingestion.refresh_medicine_catalog",
        "schedule": crontab(hour=1, minute=30),
    },
    # Πλήρης ενημέρωση τιμών Profarm (μία φορά· ενεργή μόνο όσο υπάρχει εργασία status=running)
    "profarm-price-refresh": {
        "task": "app.workers.supplier_photos.profarm_price_refresh_tick",
        "schedule": crontab(minute="*"),
    },
    "profarm-import": {
        "task": "app.workers.supplier_photos.profarm_import_tick",
        "schedule": crontab(minute="*/15"),
    },
    # AI-ταξινόμηση κατηγοριών εισαγμένων Profarm προϊόντων — ΜΙΑ φορά τη νύχτα (03:20).
    # ΓΙΑΤΙ ΟΧΙ ΚΑΘΕ 10΄ (ως 24/09/2026): οι κατηγορίες φτάνουν στον πελάτη με τον ΝΥΧΤΕΡΙΝΟ
    # συγχρονισμό καταλόγου — αρκεί να είναι έτοιμες πριν από αυτόν. Τα 144 περάσματα/μέρα δεν
    # έδειχναν τίποτα νωρίτερα στον φαρμακοποιό· απλώς ξόδευαν όποτε έβρισκαν δουλειά.
    "profarm-classify": {
        "task": "app.workers.supplier_photos.profarm_classify_tick",
        "schedule": crontab(hour=3, minute=20),
    },
    # self-heal: resume historical backfill for tenants with a history_from not yet reached
    # (a killed/stalled chunk → auto-continue from the current oldest record).
    "historical-continue-dispatch": {
        "task": "app.workers.ingestion.dispatch_historical_continue",
        "schedule": crontab(minute="*/20"),
    },
    "nightly-snapshots": {
        "task": "app.workers.snapshots.compute_nightly",
        "schedule": crontab(hour=2, minute=30),
    },
    "purge-old-scans": {  # GDPR retention: σαρώσεις συνταγών μόνο τρέχων + προηγούμενος μήνας
        "task": "app.workers.optical.purge_old_scans",
        "schedule": crontab(hour=4, minute=20),
    },
    "retention-cleanup": {
        "task": "app.workers.snapshots.apply_retention",
        "schedule": crontab(hour=3, minute=0),
    },
    # Προμήθειες συναλλαγής e-shop — τρέχει ΚΑΘΕ μέρα 04:40 UTC (~07:40 Αθήνα)· το task χρεώνει ΜΟΝΟ
    # την ρυθμισμένη ημέρα (charge_weekday) & όσους έχουν δεδουλευμένα ≥ κατώφλι (roll-over αλλιώς).
    "charge-eshop-fees": {
        "task": "app.workers.billing.charge_eshop_fees",
        "schedule": crontab(hour=4, minute=40),
    },
    # Έλεγχος ΑΚΥΡΩΣΕΩΝ — καθημερινά ΜΕΤΑ ΤΟ ΩΡΑΡΙΟ (19:00 UTC = 22:00 Αθήνα, μετά το κλείσιμο των
    # φαρμακείων & πριν το ΗΔΥΚΑ maintenance ~23:00). Ελαφρύ: βλέπει 15 μέρες πίσω τι επιστρέφει η ΗΔΥΚΑ
    # και ακυρώνει όσες δικές μας ΔΕΝ εμφανίζονται πλέον (η ΗΔΥΚΑ δεν δίνει λίστα ακυρωμένων). Χωρίς
    # re-download → φθηνό ώστε να τρέχει κάθε βράδυ για όλα τα φαρμακεία.
    "cancellation-reconcile-daily": {
        "task": "app.workers.ingestion.dispatch_cancellation_reconcile",
        "schedule": crontab(hour=19, minute=0),
    },
    # Deep reconciliation — re-download the window (correct cancelled-&-re-executed-differently:
    # changed lines/quantities/amounts) + cancel ones ΗΔΥΚΑ no longer returns. Daily over today,
    # weekly over 35 days back. 05:00 UTC = 07:00/08:00 Athens, clear of ΗΔΥΚΑ post-23:00 maintenance.
    "deep-reconcile-daily": {
        "task": "app.workers.ingestion.dispatch_deep_reconcile_daily",
        "schedule": crontab(hour=5, minute=0),
    },
    "deep-reconcile-weekly": {
        "task": "app.workers.ingestion.dispatch_deep_reconcile_weekly",
        "schedule": crontab(hour=4, minute=0, day_of_week=0),  # Sunday
    },
    # Gap-finder (daily): φθηνός έλεγχος 40 ημερών — εντοπίζει εκτελέσεις που ΥΠΑΡΧΟΥΝ στην ΗΔΥΚΑ αλλά
    # ΛΕΙΠΟΥΝ τοπικά (late registrations που το forward-only sync δεν ξαναπιάνει) & στοχευμένο recovery.
    "reconcile-gaps-daily": {
        "task": "app.workers.ingestion.dispatch_reconcile_gaps",
        "schedule": crontab(hour=6, minute=15),
    },
    # ΒΑΘΥΣ έλεγχος πληρότητας — Κυριακή 04:10. Το `reconcile_gaps` κοιτάζει 40 ημέρες πίσω·
    # αυτό συγκρίνει το `exec_count` της ΗΔΥΚΑ με όσες εκτελέσεις κρατάμε, ΑΝΕΞΑΡΤΗΤΑ ΗΛΙΚΙΑΣ.
    # Εβδομαδιαίο: σαρώνει όλο το ιστορικό και πυροδοτεί backfill — δεν έχει νόημα καθημερινά.
    "deep-gap-scan": {
        "task": "app.workers.ingestion.dispatch_deep_gap_scan",
        "schedule": crontab(day_of_week=0, hour=4, minute=10),
    },
    # GDPR: ΔΙΑΡΡΟΕΣ cross-tenant — εκτελέσεις που ανήκουν στον tenant (scoped feed) αλλά κάθονται σε
    # ΑΛΛΟΝ (raw ΑΜΚΑ σε λάθος φαρμακείο). Καθημερινή σάρωση + ΑΥΤΟΜΑΤΗ μεταφορά στον σωστό.
    "cross-tenant-leaks-daily": {
        "task": "app.workers.ingestion.dispatch_cross_tenant_leaks",
        "schedule": crontab(hour=6, minute=45),
    },
    # Amount audit vs ΗΔΥΚΑ printout (ground truth) — verify each execution's ποσά & correct any
    # ±λεπτό drift (repeats/partials). Hourly batch per tenant on the backfill queue: keeps up with
    # new executions & drains the historical backlog gradually. Minute 20 = offset from the syncs.
    "amount-audit": {
        "task": "app.workers.ingestion.dispatch_amount_audit",
        "schedule": crontab(minute=20),
    },
    # Ο φαρμακοποιός να ΜΑΘΕΙ ότι πάγωσε ο συγχρονισμός του — η in-app μπάρα δεν πιάνει όποιον
    # δεν μπαίνει καθόλου (δύο φαρμακεία έμειναν παγωμένα 10 & 14 ημέρες). Email αμέσως, SMS +24h.
    "hdika-auth-paused-notify": {
        "task": "app.workers.ingestion.notify_hdika_auth_paused",
        "schedule": crontab(minute=5),
    },
    # ΔΙΧΤΥ: παύση από ΑΓΝΩΣΤΗ σελίδα σφάλματος πύλης → μία δοκιμαστική σύνδεση/30′ (23/10/2026: διακοπή
    # ΗΔΥΚΑ πάγωσε λάθος 5 φαρμακεία).
    "hdika-recheck-gateway-paused": {
        "task": "app.workers.ingestion.recheck_gateway_paused",
        "schedule": crontab(minute="*/10"),
    },
    # ΠΡΟΛΗΨΗ: ο κωδικός ΗΔΥΚΑ αλλάζει μηνιαίως σε όλους — υπενθύμιση την 1η, πριν σπάσει.
    "hdika-monthly-password-reminder": {
        "task": "app.workers.ingestion.remind_monthly_hdika_password",
        "schedule": crontab(day_of_month=1, hour=7, minute=0),
    },
    # ΔΙΧΤΥ πληρωμών Viva — κάθε 10 λεπτά ρωτάμε ΕΜΕΙΣ ποιες εκκρεμείς παραγγελίες πληρώθηκαν, ώστε
    # μια χαμένη ειδοποίηση (webhook) να μη σημαίνει «ο πελάτης πλήρωσε και δεν έγινε τίποτα».
    "viva-reconcile": {
        "task": "app.workers.billing.reconcile_viva_payments",
        "schedule": crontab(minute="*/10"),
    },
    # Εμβολιασμοί ΗΔΥΚΑ (Influenza Registry) — ΚΑΘΕ 6 ΩΡΕΣ, όχι μία φορά την ημέρα.
    # ΓΙΑΤΙ: με ένα μόνο στιγμιότυπο στις 04:30, κάθε restart/deploy/κόλλημα του beat εκείνη την ώρα
    # σήμαινε ότι το φαρμακείο περίμενε άλλες 24 ώρες — και αν επαναλαμβανόταν, ΠΟΤΕ. Έτσι έμειναν 5
    # φαρμακεία με μηδέν εμβολιασμούς για εβδομάδες. Ο όγκος είναι μικρός (~12 σελίδες/φαρμακείο).
    "influenza-sync": {
        "task": "app.workers.ingestion.dispatch_influenza_sync",
        "schedule": crontab(minute=30, hour="*/6"),
    },
    # Self-heal ΗΔΥΚΑ CDA-πεδία που έλειψαν από παλιότερο parser (π.χ. «άυλη»/intangible) — κάθε 2 ώρες,
    # best-effort/throttled (σταματά αν η CDA είναι 503· ξαναδοκιμάζει). Offset από τους syncs.
    "heal-missing-cda": {
        "task": "app.workers.ingestion.heal_missing_cda",
        "schedule": crontab(minute=40, hour="*/2"),
    },
    # Κουπόνια που η ΗΔΥΚΑ κρέμασε ΑΡΓΟΤΕΡΑ από την εκτέλεση (coupon_refresh) — ανά 3 ώρες, ελαφρύ:
    # αγγίζει ΜΟΝΟ εγγραφές με coupons_stale (δεκάδες σε όλη την πλατφόρμα).
    # Δίκτυα φαρμακείων: υποκαταστήματα = καθρέφτης του κεντρικού (δίχτυ ασφαλείας πίσω από τα hooks)
    "sync-networks": {
        "task": "app.workers.billing.sync_networks",
        "schedule": crontab(minute="*/10"),
    },
    "refresh-stale-coupons": {
        "task": "app.workers.ingestion.refresh_stale_coupons",
        "schedule": crontab(minute=50, hour="*/3"),
    },
    # Κανονικοποίηση περιοχής — εβδομαδιαίο AI πέρασμα για νέες/άγνωστες τιμές (Κυριακή 04:10 UTC)
    "refresh-area-canonical": {
        "task": "app.workers.area_canonical.refresh_area_canonical",
        "schedule": crontab(hour=4, minute=10, day_of_week=0),
    },
    # Κατηγορίες παραφαρμάκων: ΚΑΘΗΜΕΡΙΝΑ, ώστε ό,τι μπήκε σήμερα να έχει κατηγορία αύριο.
    # Χωρίς αυτό, κάθε νέο είδος ξαναγύριζε στο «χωρίς κατηγορία» και το φίλτρο ξανασπούσε.
    "classify-parapharmacy": {
        "task": "app.workers.catalog_categories.classify_parapharmacy",
        "schedule": crontab(hour=3, minute=40),
    },
    # Ενημέρωση καταλόγου συνδρομητών — ΜΕΤΑ την κατηγοριοποίηση, ώστε τα νέα είδη να φτάνουν
    # στον πελάτη ήδη κατηγοριοποιημένα και όχι «χωρίς κατηγορία» για μία μέρα.
    "sync-subscriber-catalogs": {
        "task": "app.workers.catalog_categories.sync_catalogs",
        "schedule": crontab(hour=4, minute=30),
    },
    # Death-sweep ΗΔΥΚΑ — έλεγχος θανόντων (ΚΑΘΗΜΕΡΙΝΑ 03:20 UTC για γρήγορη αρχική κάλυψη· rotation
    # με death_checked_at → μετά την κάλυψη απλώς επανελέγχει τους πιο παλιά ελεγμένους/νέους θανόντες)
    "dispatch-death-sweep": {
        "task": "app.workers.death_sweep.dispatch_death_sweep",
        "schedule": crontab(hour=3, minute=20),
    },
    # Subscription billing — charge due trials/renewals; auto-suspend on failure (no-op w/o Revolut)
    "bill-subscriptions": {
        "task": "app.workers.billing.bill_subscriptions",
        "schedule": crontab(hour=6, minute=0),
    },
    # Ειδοποιήσεις συνδρομής — προειδοποίηση πριν τη λήξη + καθημερινά «έχει λήξει» μετά (08:00 UTC)
    "subscription-reminders": {
        "task": "app.workers.billing.subscription_reminders",
        "schedule": crontab(hour=8, minute=0),
    },
    # Connect: λήξη κρατήσεων. Κάθε 5΄ — ο συνεργάτης περιμένει να ελευθερωθεί το ράφι του και
    # μια κράτηση που δεν λήγει ποτέ εμφανίζεται ως «διαθέσιμα 0» χωρίς εξήγηση.
    "connect-expire-reservations": {
        "task": "app.workers.connect.expire_reservations",
        "schedule": crontab(minute="*/5"),
    },
    # Δοκιμές δυνατοτήτων — «σου λήγει σε X μέρες» + «έληξε» (09:00 UTC, μετά τις υπενθυμίσεις συνδρομής)
    "module-trial-reminders": {
        "task": "app.workers.billing.module_trial_reminders",
        "schedule": crontab(hour=9, minute=0),
    },
    # Κεντρικό υπόλοιπο Apifon — έλεγχος & ειδοποίηση admin αν πέσει χαμηλά (κάθε 6 ώρες)
    "check-central-balance": {
        "task": "app.workers.billing.check_central_balance",
        "schedule": crontab(minute=10, hour="*/6"),
    },
    # Εφαρμογή προγραμματισμένων υποβαθμίσεων πακέτου στο τέλος περιόδου/ανανέωση (καθημερινά 05:30 UTC)
    "apply-scheduled-plan-changes": {
        "task": "app.workers.billing.apply_scheduled_changes",
        "schedule": crontab(hour=5, minute=30),
    },
    # Email αξιολόγησης σε ληγμένα trials (10μ μετά, μη-ανανεωμένα) — καθημερινά 09:00 UTC
    "trial-feedback": {
        "task": "app.workers.billing.trial_feedback",
        "schedule": crontab(hour=9, minute=0),
    },
    # Καθαρισμός ληγμένων trials >20 ημ. → αρχειοθέτηση ΑΦΜ στη βάση leads + διαγραφή (καθημερινά 05:45 UTC)
    # Ειδικές προσφορές: ανάκληση όσων δεν επιβεβαιώθηκαν από την ΗΔΥΚΑ σε 30 ημέρες (06:05 UTC)
    "verify-special-offers": {
        "task": "app.workers.billing.verify_special_offers",
        "schedule": crontab(hour=6, minute=5),
    },
    "purge-expired-trials": {
        "task": "app.workers.billing.purge_expired_trials",
        "schedule": crontab(hour=5, minute=45),
    },
    # Self-healing: οριστικός καθαρισμός ορφανών δεδομένων (tenant χωρίς tenants doc) — «να μη μένει
    # τίποτα» μετά τη διαγραφή δοκιμαστικού (καθημερινά 05:55 UTC, μετά το trial purge).
    "purge-orphan-data": {
        "task": "app.workers.billing.purge_orphan_data",
        "schedule": crontab(hour=5, minute=55),
    },
    # Αυτόματη έκδοση παραστατικών: pending → SoftOne → myDATA (κάθε 5′· off χωρίς auto_invoicing)
    "process-pending-invoices": {
        "task": "app.workers.billing.process_pending_invoices",
        "schedule": crontab(minute="*/5"),
    },
    # Μετασχηματισμός: προτιμολόγιο → τελικό Τ.Π.Υ. → ΑΑΔΕ. Έλεγχος τελικής κατάστασης/MARK (κάθε 15′)
    "check-invoice-transformations": {
        "task": "app.workers.billing.check_invoice_transformations",
        "schedule": crontab(minute="*/15"),
    },
    # self-heal stuck optical scans (worker death/redeploy) — never leave one hanging
    "reap-stuck-scans": {
        "task": "app.workers.optical.reap_stuck_scans",
        "schedule": crontab(minute="*/2"),
    },
    # RxVision Loop — patient med-intake reminders (each hour, matches the therapy slot times)
    "med-reminders": {
        "task": "app.workers.reminders.dispatch_med_reminders",
        "schedule": crontab(minute=0),
    },
    # RxVision Loop — refill run-out radar (daily 07:00 UTC = 09:00/10:00 Athens)
    "refill-radar": {
        "task": "app.workers.reminders.dispatch_refill_radar",
        "schedule": crontab(hour=7, minute=0),
    },
    # Κύπρος — «η επόμενη φάση της συνταγής σου πλησιάζει» (καθημερινά 07:00 UTC = 09:00/10:00 Λευκωσία)
    "cy-next-step": {
        "task": "app.workers.reminders.dispatch_cy_next_step",
        "schedule": crontab(hour=7, minute=5),
    },
    # Κύπρος — PharmacyOne: εκτελέσεις ΓεΣΥ κάθε ώρα (ξαναδιαβάζει 7 ημέρες: Failed → Resent)
    "cy-pharmacyone-executions": {
        "task": "app.workers.cy_pharmacyone.sync_executions_all",
        "schedule": crontab(minute=20),
    },
    # Κύπρος — κεντρικός κατάλογος ειδών: αυξητικά κάθε ώρα, πλήρες πέρασμα 01:10 UTC (διαγραφές)
    "cy-pharmacyone-items": {
        "task": "app.workers.cy_pharmacyone.sync_items",
        "schedule": crontab(minute=50),
    },
    "cy-pharmacyone-items-full": {
        "task": "app.workers.cy_pharmacyone.sync_items",
        "schedule": crontab(hour=1, minute=10),
        "kwargs": {"full": True},
    },
    # Loyalty — «έχεις πόντους, εξαργύρωσε» εβδομαδιαία υπενθύμιση (Δευτέρα 08:00 UTC)
    "loyalty-rewards-nudge": {
        "task": "app.workers.reminders.dispatch_loyalty_rewards",
        "schedule": crontab(hour=8, minute=0, day_of_week=1),
    },
    # Loyalty — δώρο γενεθλίων (καθημερινά 08:10 UTC· dedup ανά έτος στον repo)
    "loyalty-birthday-bonus": {
        "task": "app.workers.reminders.dispatch_birthday_bonus",
        "schedule": crontab(hour=8, minute=10),
    },
    # Recurring order subscriptions — create the next order when due (daily 06:00 UTC)
    "order-subscriptions": {
        "task": "app.workers.reminders.dispatch_order_subscriptions",
        "schedule": crontab(hour=6, minute=0),
    },
    # Ξεχασμένο καλάθι — έλεγχος κάθε 30′ (το «πόσες ώρες» το ορίζει κάθε φαρμακείο)
    "abandoned-carts": {
        "task": "app.workers.reminders.dispatch_abandoned_carts",
        "schedule": crontab(minute="0,30"),
    },
    # Auto-cancel αιτημάτων πελατών που δεν αποδέχτηκε ο φαρμακοποιός εντός του ορίου (κάθε λεπτό)
    "auto-cancel-stale-requests": {
        "task": "app.workers.reminders.auto_cancel_stale_requests",
        "schedule": crontab(minute="*"),
    },
    # Copilot Routines — προγραμματισμένες αναφορές (Φάση 1)· due-check κάθε 10′ (ώρα Αθήνας ανά ρουτίνα)
    "copilot-routines": {
        "task": "app.workers.copilot_routines.run_due_routines",
        "schedule": crontab(minute="*/10"),
    },
    # Νυχτερινός αυτοέλεγχος συνέπειας δεδομένων — 04:40 Αθήνας (01:40 UTC), ΜΕΤΑ τα νυχτερινά
    # snapshots/καθαρισμούς, ΠΡΙΝ ανοίξουν τα φαρμακεία. Βρίσκουμε εμείς το λάθος, όχι ο πελάτης.
    # Κατάσταση πελάτη (νέος/ενεργός/σε κίνδυνο/χαμένος/ανενεργός) από την τελευταία επίσκεψη —
    # 04:20 Αθήνας, πριν από τον αυτοέλεγχο και τις πρωινές λίστες/καμπάνιες.
    "patient-lifecycle-refresh": {
        "task": "app.workers.integrity.refresh_patient_lifecycle",
        "schedule": crontab(hour=1, minute=20),
    },
    "integrity-nightly": {
        "task": "app.workers.integrity.nightly",
        "schedule": crontab(hour=1, minute=40),
    },
    # Ops watchdog — email admins on backup-fail / stale-backup / node-down (launch safety net)
    # Αυτοδιόρθωση (08/12/2026): επανεκκινήσεις βάσης, όριο συνδέσεων, αργά ερωτήματα → ευρετήρια,
    # γεμάτος δίσκος → prune. Ό,τι δεν είναι ασφαλές → SMS/email (services/self_heal.py).
    "self-heal": {
        "task": "app.workers.self_heal.run",
        "schedule": crontab(minute="*/5"),
    },
    # SoftOne ERP φαρμακείων: είδη + απόθεμα ό,τι άλλαξε κάθε 5′· τη νύχτα και ΠΛΗΡΕΣ απόθεμα
    # (διαγραμμένα παραστατικά δεν φαίνονται με timestamp — προδιαγραφή API §5).
    "softone-erp-sync": {
        "task": "app.workers.softone_erp.sync_all",
        "schedule": crontab(minute="2-59/5"),
    },
    "softone-erp-nightly": {
        "task": "app.workers.softone_erp.sync_all",
        "schedule": crontab(hour=1, minute=20),
        "kwargs": {"nightly": True},
    },
    "ops-health-check": {
        "task": "app.workers.ops_health.check",
        "schedule": crontab(minute="*/30"),
    },
    # Πρόσθετα που αφαίρεσε ο πελάτης → κλείνουν στη λήξη της περιόδου που πλήρωσε (20/10/2026)
    "billing-apply-addon-removals": {
        "task": "app.workers.billing.apply_addon_removals",
        "schedule": crontab(minute=7),
    },
    # Αποστολή email: δοκιμή σύνδεσης SMTP — αποτυχία = κόκκινη μπάρα στο adminpanel (19/10/2026)
    "ops-smtp-check": {
        "task": "app.workers.ops_health.smtp_check",
        "schedule": crontab(minute="*/10"),
    },
    # Φύλακας διαθεσιμότητας cx33 — ο τύπος όλου του στόλου είναι ΕΞΑΝΤΛΗΜΕΝΟΣ (8,49 € vs 35,49 €
    # για την επόμενη x86 επιλογή). Μόλις ξαναβγεί απόθεμα το αρπάζει· αυτο-απενεργοποιείται μετά.
    "capacity-watch-node-type": {
        "task": "app.workers.capacity.watch_node_type",
        "schedule": crontab(minute="*/10"),
    },
    # Ανανέωση Vault token (periodic) — να μη λήξει & σταματήσουν σιωπηλά οι ΗΔΥΚΑ syncs (01:00 UTC)
    "renew-vault-token": {
        "task": "app.workers.reminders.renew_vault_token",
        "schedule": crontab(hour=1, minute=0),
    },
    # Διατήρηση δεδομένων — 1η κάθε μήνα 03:30 UTC καθαρίζει ό,τι βγήκε εκτός παραθύρου ανά φαρμακείο
    "data-retention-purge": {
        "task": "app.workers.reminders.purge_old_data",
        "schedule": crontab(day_of_month=1, hour=3, minute=30),
    },
}
