# Project State — RxVision

> **10/12/2026 (deployed, κλάδος `feature/cyprus`).** Εμπορικό πρόγραμμα (SoftOne) = **μία πηγή αλήθειας** για
> τιμές/απόθεμα (Profarm/ΗΔΥΚΑ δεν τα αλλάζουν· είδη εκτός ERP → `erp_retired`)· **ελεύθερες πωλήσεις** στο ίδιο
> παράθυρο με την ΗΔΥΚΑ (API 1.3.1)· **πλήρης λήψη που συνεχίζεται** από κύκλο σε κύκλο (πριν δεν ολοκληρωνόταν
> ποτέ)· κουτιά Αποθήκης «Χαμηλό»/«Λήγοντα» μετρούν μόνο με min/ημερομηνία. ΕΚΚΡΕΜΕΙ: SoftOne `get_sales` κενό ·
> αντιστοίχιση πωλήσεων συνταγών↔ΗΔΥΚΑ · αυτόματο σημείο αναπαραγγελίας. Ημερολόγιο: `ai/journal/2026-12-10.md`.

> **25/11/2026 (deployed, κλάδος `feature/cyprus`).** **Πολιτική πρόσβασης κατά AI browsers / αυτοματισμών**
> (`docs/security-access-policy.md`): Φ0 μέτρηση αιτημάτων/λεπτό ανά χρήστη · Φ1 403 σε AI browsers (Claude
> Desktop κ.λπ.) σε σελίδες + API πριν από token, beacon `webdriver` → κλείδωμα 24ω, ξεκλείδωμα από adminpanel ·
> Φ2 όρια ρυθμού + strikes (σε ΜΕΤΡΗΣΗ — ο ιδιοκτήτης γυρνά σε επιβολή), εξαγωγές με άδεια/καταγραφή/SHA-256/
> υδατογράφημα/2.000 γραμμές. Adminpanel → Πρόσβαση & αυτοματισμοί. ΗΔΥΚΑ: μία αναζήτηση ανά μήνα (η ΗΔΥΚΑ
> επιστρέφει όλο τον μήνα) — τέλος στα «stalled» backfills · ο watchdog ξαναξεκινά αμέσως το ιστορικό. Πύλη ΓεΣΥ:
> βίντεο οδηγιών (GTIN-14). ΕΚΚΡΕΜΕΙ: Φ3 (διάρκεια συνεδρίας — απόφαση) · clamp 50 (σελιδοποίηση 7+ οθονών) ·
> νομικά κείμενα (`docs/drafts/access-policy-legal-2026-11-25.md`). Ημερολόγιο: `ai/journal/2026-11-25.md`.

> **18/11/2026 — v1.72.0 (deployed, κλάδος `feature/cyprus`).** RxVision Κύπρος (ΓεΣΥ), Φάσεις Α–Δ του οδικού
> χάρτη: Dashboard/Εκτελέσεις/Πελάτες/Εικόνα Πελάτη/καρτέλα γιατρού όπως η Ελλάδα · στοιχεία επικοινωνίας +
> συγκατάθεση · καμπάνιες (κοινή μηχανή, κυπριακό κοινό) · push «επόμενη φάση» · πιστότητα με κυπριακή πηγή ·
> αιτήματα πύλης/παραγγελίες e-shop/πιστότητα ανοιχτά στην Κύπρο · Partner API 1.2.0 `POST /v1/cy/dispensings` ·
> κανόνες αλυσίδων από adminpanel · Προχορηγήσεις CY · Πρόταση παραγγελίας · Κερδοφορία · σημειώσεις έκδοσης ανά
> χώρα. ΕΚΚΡΕΜΕΙ: push του branch (μπλοκαρίστηκε) · ⚠ ΦΠΑ 19% σε κυπριακά παραστατικά (λογιστής,
> `docs/cyprus-legal-tax-checklist.md`) · URL prescription_info · κατάλογος ΟΑΥ · νομικός έλεγχος · πιλότος.
> Τεχνικά: `docs/cyprus-gesy.md`. Ημερολόγιο: `ai/journal/2026-11-17.md`.

> **30/09/2026 — 28–30/09 (deployed, κλάδος `feature/loyalty-portal-build`).** Καθαρισμός αλήθειας δεδομένων:
> φαντάσματα προβλέψεων → `orphaned` (26.453, αναστρέψιμο) · πινγκ-πονγκ εκτελέσεων (ρωτάμε τον κάτοχο) ·
> μία πρόβλεψη ανά συνταγή · κάθε κάρτα = η λίστα της (66/66 νοημοσύνη, 62/62 Σύμβουλος, 308/308 cross-sell,
> μάρκετινγκ 438=438=438) · Segments 11s→2,5s · χάρτης προσοχής κερδοφορίας · διατροφή από αγωγή+μετρήσεις ·
> μενού καρτελών με βελάκια · **εισαγωγή επαφών από εμπορικό πρόγραμμα με αντιστοίχιση στηλών** (ADR-2026-09-30-a).
> ΕΚΚΡΕΜΕΙ: σημείωση έκδοσης + αριθμός (ιδιοκτήτης, /admin/release-notes) · γέφυρα SoftOne δεν επιβεβαιώνει
> παραστατικά (Κολέλης από 14/09, Helthea) · reconciliation παλιών μηνών (πινγκ-πονγκ) · 11 παλιά τεστ κόκκινα
> (route map release-notes + isolation checker σε services/). Ημερολόγια: `ai/journal/2026-09-28..30.md`.

> **25/09/2026 — v1.62.0 (deployed, c060100).** Νέο κύκλωμα ομάδων ασφαλισμένων:
> **Οικογένειες** (πρόσθετο 15 €/μ, λίστα με αναζήτηση & ανάλυση ανά μέλος) ·
> **Δομές Φροντίδας** (20 €/μ, δικό τους σημείο στην ΑΝΑΛΥΣΗ — `/care`: πέντε φύλλα εργασίας,
> λογαριασμός με μεταφορά υπολοίπου, λίστα & οδηγίες λήψης με εκτύπωση/email, στοιχεία δομής) ·
> **Πρόσβαση Πύλης** (γονική μέριμνα που παύει στα 18 μόνη της + εξουσιοδοτήσεις φροντίδας).
> Μηχανή λιστών κοινή: `services/group_lists.py`. Σχεδιασμός: `docs/patient-groups-design.md`.
> ΕΚΚΡΕΜΕΙ από 24/09: φύλακας πληρότητας εκτελέσεων (363 συνταγές / 521 εκτελέσεις λείπουν).

> **24/09/2026 — v1.57.1 (deployed).** Μεγάλος κύκλος «λέει την αλήθεια το RxVision;»:
> (α) `prescription_items.executed_qty` — η μερική εκτέλεση δεν είναι πια ανεκτέλεστη
> (backfill 1.055.828 γραμμών· −232.885 € ψεύτικης απώλειας)· (β) `services/recoverable.py` —
> «ανοιχτή» ≠ «ανακτήσιμη» (26.778 → 1.561)· (γ) νομική διόρθωση μηνυμάτων: το υπόλοιπο ΜΙΑΣ
> εκτέλεσης κλειδώνει στο φαρμακείο, οι επόμενες είναι ελεύθερες.
> Έλεγχος ΗΔΥΚΑ σε 25 ζωντανές συνταγές: **11/14 πεδία ταυτίζονται, μηδέν πραγματικά λάθη**.
> ΕΚΚΡΕΜΕΙ: φύλακας πληρότητας (363 συνταγές / 521 εκτελέσεις λείπουν). Απόθεμα: παγωμένο.

> Living snapshot for session continuity. Update at the end of each work session.
> Last updated: **2026-09-24**.

## 🗓️ 2026-09-24 — RxVision Connect (v1.51.0)

**Κλάδος:** `feature/loyalty-portal-build`. Ημερολόγιο: `docs/ai/journal/2026-09-24.md`.
Σχέδιο & αναφορά: `docs/connect/00-audit-and-design.md`, `docs/connect/01-reference.md`.

**Νέο πληρωμένο κύκλωμα (30 €/μ · 300 €/έτος):** δίκτυα συνεργασίας φαρμακείων. Δικά σου δίκτυα
με πρόσκληση **στο ΑΦΜ** και αποδοχή· αίτημα για σκεύασμα σε ένα ή περισσότερα δίκτυα· **μερική
κάλυψη** από πολλούς· κράτηση με λήξη· κίνηση που ενημερώνει το **υπάρχον** απόθεμα και το
ledger **και των δύο** φαρμακείων· ανοιχτά υπόλοιπα, επιστροφή σε είδος, τακτοποίηση αξίας,
διαφωνία.

**Το εύρημα που καθόρισε τον σχεδιασμό:** μόνο **13 από τα 41.127 είδη** έχουν καταχωρημένο
απόθεμα. Άρα η διαθεσιμότητα είναι **υβριδική**: ό,τι ξέρουμε απαντά αυτόματα (μέσα σε ποσοστό
ανά δίκτυο ∧ καθολικό όριο ∧ απόθεμα ασφαλείας ∧ κρατήσεις), τα υπόλοιπα ρωτούν τον άνθρωπο.
Άγνωστο απόθεμα = `None`, **ποτέ μηδέν**.

**Τεκμηριωμένη εξαίρεση:** διατενάντ συλλογές εκτός `BaseRepository` (ίδιο μοτίβο με το
`pharmacy_chat`), με ΜΙΑ δήλωση ορατότητας και τεστ που τη φυλάει.

**Επαλήθευση:** 34 έλεγχοι — όλα τα 20 σενάρια της προδιαγραφής — σε πραγματική βάση.

---

## 🗓️ 2026-09-23 — τρία νέα κυκλώματα + κλειστός κύκλος χρέωσης (v1.41 → v1.50.0)

**Κλάδος:** `feature/loyalty-portal-build`. Ημερολόγιο: `docs/ai/journal/2026-09-23.md`.

**Νέα κυκλώματα:** «Προχορηγήσεις (δανεικά)» 25 €/μ — πελάτης από λίστα, σάρωση **χωρίς κανένα
πάτημα** (QR & ταινία ΕΟΦ), ολόκληρο το GS1, «πότε θα φέρει τη συνταγή» + λίστα ημέρας + σήμα
Συμβούλου· «Έτοιμος κατάλογος ειδών» 15 €/μ — επιλογή προϊόντων ανά φαρμακείο, καθημερινός
συγχρονισμός που **δεν αγγίζει ποτέ** αποθέματα/εκπτώσεις/χειροκίνητες τιμές, αναφορά αλλαγών,
δείγμα αντί δοκιμής· «Συνεργαζόμενα φαρμακεία» — **δωρεάν σε όλους**, ομάδες, πρόσκληση με ΑΦΜ,
μήνυμα σε όλους ή σε έναν, εικονίδιο στο Topbar, ζει στις **Ρυθμίσεις**.

**Χρέωση προσθέτων — έκλεισε.** `billable_gate` (ένας φρουρός κάρτας) + **αναλογική χρέωση στην
ενεργοποίηση** (αποτυχία χρέωσης = δεν ανοίγει) + ανάκληση όσων ήταν ενεργά χωρίς πληρωμή. Το
κριτήριο ΔΕΝ είναι «δεν έχει κάρτα» αλλά **απουσία γραμμής τιμολογίου `addon:<id>`**.

**Επίσης:** «σε ποιον δώσαμε αυτό το κουτί;» (σάρωση → ασθενής/συνταγή· barcode → όλοι όσοι το
πήραν, για ανάκληση παρτίδας)· «Τι νέο υπάρχει» με **122 εκδόσεις** και «πού θα το βρεις»· ο
Σύμβουλος ως λίστα που αδειάζει· AI κατηγοριοποίηση παραφαρμάκων **28.296/28.349 (99,8%)**·
κρυπτογράφηση 18 μυστικών με ανεξάρτητο «Κλειδί Μυστικών».

**Συμβάν:** build ενώ έτρεχε deploy → μοιρασμένος στόλος, άστυλη εφαρμογή. Νέος μόνιμος κανόνας.

---

## 🗓️ 2026-09-21 — ορατότητα add-ons & δοκιμές δυνατοτήτων (v1.40.0)

**Κλάδος:** `feature/loyalty-portal-build`. Ημερολόγιο: `docs/ai/journal/2026-09-21.md`.

**Θέμα της ημέρας: η βάση είναι η αλήθεια, όχι ο κώδικας.** Ο Σύμβουλος («Ο Σύμβουλός σου») είχε
γίνει `active: True` στον κώδικα και είχε γίνει deploy, αλλά κανένας πελάτης δεν τον έβλεπε: ο
κατάλογος add-ons ζει στη **βάση** και το seed είναι `$setOnInsert` (σκόπιμα — προστατεύει τιμές
που άλλαξε ο admin). Δεύτερο, ανεξάρτητο φίλτρο: `packages.available_addons`. Και τα δύο
διορθώθηκαν σε επίπεδο δεδομένων — χωρίς deploy, δεν υπάρχει cache.

**Χρέωση ≠ πρόσβαση.** Ο ΜΠΙΝΙΚΟΣ χρεωνόταν 100 €/έτος για κύκλωμα κλειδωμένο στα
`tenants.modules`. Δύο χειριστήρια του adminpanel γράφουν διαφορετικά πράγματα και δεν
συνομιλούν· ο `resolve_modules` δεν κοιτάζει ποτέ το `subscriptions.addons`. Ξεκλειδώθηκε.
Έλεγχος σε όλο το πελατολόγιο: 1 «χρεώνεται χωρίς πρόσβαση», 2 «πρόσβαση χωρίς χρέωση».

**Νέο κύκλωμα — `/admin/module-trials`.** Ποιος δοκιμάζει τι, πότε το πήρε, πότε του λήγει, αν το
αγόρασε· + αυτόματη ενημέρωση αγοράς (beat 09:00 UTC, default 3 και 1 ημέρα πριν τη λήξη, dedup
ανά κατώφλι). Το `start_trial()` καταγράφει πλέον και την ΕΝΑΡΞΗ. Παγίδα που λύθηκε: η λήξη
είναι «τεμπέλικη» (μόνο στο login), οπότε η κατάσταση βγαίνει από την ημερομηνία.

**Ανοιχτό (απόφαση ιδιοκτήτη):** αναλογική χρέωση στο `activate()`· φύλακας στον πίνακα Modules·
καθαρισμός δωρεάν παραχωρήσεων. Λεπτομέρειες στο `docs/todo.md`.

---

## 🗓️ 2026-09-10 — κατάσταση κλεισίματος ημέρας

**Κλάδος:** `feature/loyalty-portal-build` · 12 commits (`be35f52` → `d4f0ed3`) · deployed σε
10.0.0.5/6/7. Ημερολόγιο: `docs/ai/journal/2026-09-10.md`.

**Θέμα της ημέρας: σιωπηλές αποτυχίες.** Τρία ανεξάρτητα προβλήματα ήταν το ίδιο μοτίβο —
αποτυχία που επιστρέφει «ok», έλεγχος σε μία μόνο διαδρομή, σημαία που μπήκε μετά τα δεδομένα της.

- **Εμβολιασμοί**: η ΗΔΥΚΑ θέλει `GET /users/me` (server-side session) πριν από κάθε κλήση μητρώου·
  8/9 φαρμακεία είχαν ΜΗΔΕΝ. Backfill +4.431 εγγραφές. Σύγχρονισμός τώρα κάθε 6 ώρες, με ίχνος
  στο `sync_jobs` και σφάλματα που ΡΙΧΝΟΥΝ αντί να σιωπούν.
- **Ειδοποιήσεις ασθενή**: νέο `notify_prefs` (SMS/Viber/email/push) με τον έλεγχο ΜΕΣΑ στους
  αποστολείς· μπλοκαρισμένο μήνυμα = μηδέν χρέωση.
- **AI credits**: ενοποίηση σε ευρώ· η αγορά ήταν σπασμένη (πεδίο `questions` vs `credit_cents`).
- **Onboarding**: `POST /ingestion/hdika/setup` — μόνο κωδικοί ΗΔΥΚΑ, όλα τα υπόλοιπα αυτόματα,
  ιστορικό 2 έτη + τρέχον.
- **Παγωμένος συγχρονισμός**: 1 email/ημέρα έως 5 ημέρες + μηνιαία πρόληψη· KPI στο adminpanel.

**Υγεία υποδομής:** 9/11 φαρμακεία συγχρονίζονται εντός 20λέπτου. 2 παγωμένα (CLINICAL 350h
κλείδωμα, ΚΑΙΣΑΣ 245h/401) — θέλουν τηλέφωνο. Demo tenant έτοιμο για την παρουσίαση 11/09.


## 🆕 Feature additions (2026-08, τεχνικό)

Νέα υποσυστήματα μετά το 2026-06 (app v1.37.x). Λεπτομέρειες: memory files + docs.

- **e-commerce / eShop** — κατάλογος `pharmacy_products` (PharmacyCatalogRepository· τύποι Rx/OTC/parapharma,
  κατηγορίες string, `images[]` gallery, `deals()`), προσφορές: `shop_campaigns` / `shop_coupons` / `shop_bundles`
  / `shop_service_offers` (νέο, → ραντεβού), pricing engine `services/shop_pricing.py` (Rx ποτέ έκπτωση),
  παραγγελίες `orders_delivery` (+ `order_settings` hero banner, Viva κάρτα/IRIS, `order_subscriptions`,
  `shop_carts` abandoned). Customer: `/patient/shop*` (+ `/shop/offers`, `/shop/product/{barcode}` PDP),
  frontend `components/portal/ShopTab.tsx` + `(app)/catalog` + `(app)/orders-delivery`.
- **Loyalty v2** — `repositories/loyalty.py`: earnings recomputed από `prescription_executions` (per-execution),
  `loyalty_ledger` (redeem/adjust/welcome/referral/birthday). Self-redeem (request/confirm reward + 6ψήφιος κωδικός),
  referral (`apply_referral`), γενέθλια (`award_birthdays` από ΑΜΚΑ, beat daily), καμπάνιες/expiry (config +
  `_refills_since` weighted), tier multipliers, analytics (overview kpis). Workers: `dispatch_loyalty_rewards`,
  `dispatch_birthday_bonus`.
- **Μενού/UX** — `components/layout/Sidebar.tsx`: ομάδες eShop / Πύλη πελατών / Κάρτες πιστότητας, πτυσσόμενες
  (localStorage), εσωτερικές καρτέλες → αυτόνομα hash entries (`#tab`, hash-driven pages).
- **Responsive** — `KpiCard` (χωρίς truncate, flex-wrap, responsive font), dashboard KPI grid, Topbar PharmaCat
  (centered ≥xl, in-flow σε tablet), auth screens `min-h-screen`→`min-h-dvh` (iOS toolbar fix).

## ✅ Status (2026-06-08, end of day)
**All quick-wins work is MERGED into `main` (`9bb5f25`) and LIVE-VALIDATED.** PR #1 merged.
The full stack was brought up via Docker and proven: Mongo (--auth + keyFile + replica set),
Redis (requirepass), api connected with auth, `mongo-init {ok:1}`, seed = 1000 execs through the
engine, **smoke 32/32 endpoints PASS** (tenant + platform-admin). CVE bump Next→14.2.35. So #7/#8
(previously static-only) are now proven live. Next priorities: §🟠 below — verify ΗΔΥΚΑ mapping vs
real spec; GDPR retention/export (needs a policy decision). Older sections below are historical.

## Backlog sweep (2026-06-08) — done vs deferred
**Cleared this session (all CI-green on `quick-wins`, pushed):**
- Merge-integrated the concurrent ΗΔΥΚΑ work (8 conflicts resolved) + fixed ruff + a stale test.
- Responsive QA (real browser, 186 checks) + 2 overflow fixes (`/orders`, `/admin/noeton`).
- **M2 SSRF guard** on tenant ΗΔΥΚΑ `base_url` (`app/utils/net.py` wired into ingestion) + test.
- **python-multipart** CVE floor bump (≥0.0.18).
- **IngestionEngine e2e tests** (persist/pseudonymize/dedup/tenant-scope, mongomock) — audit gap #4.

**Deferred — needs a decision / live env / browser (NOT safe to auto-ship):**
- `apply_retention` worker — **beat-scheduled nightly + DESTRUCTIVE** (deletes executions beyond
  `subscription.limits.history_months`). Needs product policy: hard-delete vs archive? grace
  period? which collections? → must confirm before enabling.
- `compute_nightly` snapshots — needs aggregation + snapshot schema design + **live** validation
  (mongomock can't run the pipelines).
- T-08 MFA enrollment, T-09 per-tenant random pepper — sizeable features (Vault + UX + migration).
- Billing checkout, myDATA/ΑΑΔΕ, GESY automation, order recompute, export polling — need provider
  /spec/product decisions.
- ΗΔΥΚΑ repeat-mapping verification — needs the real ΗΔΥΚΑ spec (other agent's domain).
- Observability stack, Mongo HA, lockfiles+live `docker compose up` smoke — infra/ops work.
- T-15b (toast migration, react-hook-form, broad contrast) + seed-data/device QA — need a browser.
- Next.js ≥14.2.25 / python-jose→PyJWT / Motor→PyMongo — dependency migrations (build-risk).

## Integration status (2026-06-08)
The concurrent agent's ΗΔΥΚΑ work landed on `main` (`→ 0a03a9d`: HL7 CDA enrichment,
per-pharmacy identity, barcode search, DateInput, detail pages). It has now been **merged into
`quick-wins`** (merge `40db87a`, not rebase — non-destructive). 8 conflicts resolved keeping
both intents; ruff + a stale ΗΔΥΚΑ test fixed. **CI GREEN on the integrated tree** (tsc·lint·build
+ ruff·pytest 38/38). **PR #1 = MERGEABLE / CLEAN**, ready for human review/merge. Details:
journal §Session 26. (`net.py` M2 SSRF still frozen/uncommitted — wire after merge.)

## Audit snapshot (2026-06-07)
Full audit complete (docs only). Scores: **overall 64** · arch 78 · security 68* · code 60
· maintainability 62 · scalability 55 · responsive 62 · UX 64 (a11y 45). *(\*security
provisional until live-validated.)* See `docs/audit-summary.md` (top-20) +
`docs/execution-roadmap.md`. **#1 next move: live validation** (push→CI pytest +
`docker compose up`) — all code changes this session are static-checked only.

## Git

- Default branch: `main` @ `f0f494e` ("Branding: use the official RxVision logo PNG everywhere").
- **Active working branch: `quick-wins`** — committed (9 commits) and **PUSHED** to
  `origin/quick-wins` (2026-06-08). `origin/main` unchanged at `f0f494e`; NOT merged.
- **CI is GREEN** on `origin/quick-wins`: ✅ Frontend (tsc·lint·build) ✅ Backend (ruff·pytest).
  mypy runs advisory (continue-on-error). So pytest + the production build pass in a real
  environment — the work is now validated, not just static-checked.
- Open a PR with: `gh pr create --base main --head quick-wins` (not yet created).
- **Still pending** before merge: a live `docker compose up` smoke + a browser/device
  responsive pass (CI doesn't spin up the full stack or a browser).

## How to work here (AI Tech Lead)

Persistent environment lives in **`docs/ai/`** (operating manual) + **`scripts/ai/`** (tools).
New session: follow `docs/ai/RESUME.md` (or run `bash scripts/ai/session-start.sh`).
End session: follow `docs/ai/HANDOFF.md`. Run everything inside the `rxvision` tmux session
(`bash scripts/ai/rxvision-tmux.sh`) so work survives SSH disconnects.

**Resuming the live chat (not just the work):** Claude Code stores this conversation at
`~/.claude/projects/-home-agent/<id>.jsonl`. To continue the exact chat inside tmux:
`tmux attach -t rxvision` → in window `0:claude`: `cd ~ && claude --continue`
(or `claude --resume` to pick). The project memory in this repo makes a *fresh* session
able to resume the work even without the chat. See journal 2026-06-07 §Session 9.

## Maturity: MVP stage

Solid architectural foundation (multi-tenancy by construction, canonical
ingestion, RBAC, real pseudonymization). Gaps are mostly **feature completeness,
security hardening, and missing automation/tests** — not design flaws.

## What works

- Tenant-scoped CRUD + analytics (prescriptions, doctors, patients, icd10,
  profitability, future, orders, monthly closing) via tenant-isolated repos.
- Auth (Argon2, JWT access+refresh), RBAC, module gating.
- Platform back-office (`admin/`) with separate `padmin` identity + impersonation.
- ΗΔΥΚΑ ingestion: synthetic demo mode + provisional real client; idempotent by
  content hash. ΓΕΣΥ: manual XML upload (`gesy/upload`).
- Frontend: full tenant + admin UIs, ECharts dashboards, PWA shell, in-app dialogs.
- Smoke test (`scripts/smoke-test.sh`) exercises ~40 endpoints end-to-end.

## What is STUBBED / non-functional (looks done but isn't)

| Area | Location | State |
|---|---|---|
| Profitability snapshots | `workers/snapshots.py` `compute_nightly` | stub → always live-fallback / empty |
| Data retention (GDPR) | `workers/snapshots.py` `apply_retention` | stub → nothing deleted |
| GESY automation | `workers/ingestion.py` `gesy_xml_ingest` | stub (manual upload only) |
| Order-suggestion recompute | `orders.py` | calls non-existent task; fake "accepted" |
| Tenant data export (GDPR) | `tenants.py` | calls non-existent task; fake "accepted" |
| myDATA / ΑΑΔΕ | `admin.py` | placeholder MARK |
| MFA | `auth_service.py:53` | `mfa_code` accepted & ignored |
| Billing checkout | `subscriptions.py:36` | hardcoded fake URL, no provider |
| Region mapping | `utils/anonymization.py` | placeholder split |
| Live HDIKA wholesale price | `hdika_client.py:274` | hardcoded `0` → **profitability wrong for real ΗΔΥΚΑ tenants** |
| Frontend export polling | `components/export/ExportButton.tsx` | single fetch, not real polling |

## Testing & CI

- Only 3 backend test files; **no integration tests**; `IngestionEngine` and
  `admin.py` untested. No frontend tests.
- CI added on `quick-wins` branch (`.github/workflows/ci.yml`): ruff+pytest
  blocking; mypy/tsc/lint advisory; frontend build. **Not yet run** (needs push).
- No lockfiles (`uv.lock`/`package-lock.json` absent) → non-reproducible builds.

## Changes made on `quick-wins` (2026-06-07) — 10 quick wins

Backend (`#1` config fail-fast on default secrets; `#2` regex escape in doctor
search; `#3` hardened lxml/XXE parser; `#4` page-size caps; `#5` hashed+atomic
single-use reset tokens; `#6` reject `padmin` in tenant context), infra (`#7`
Mongo/Redis bound to localhost in dev; `#8` Portainer bound to localhost),
frontend (`#9` `sandbox` on newsletter iframe), tooling (`#10` CI workflow).

**`#7`/`#8` now fully implemented (2026-06-07, supersedes the earlier stopgaps):**
- Mongo auth: `--auth --keyFile` (keyfile auto-generated into `mongo_keyfile` volume),
  root user via `MONGO_INITDB_ROOT_*`, `mongo-init` authenticates for `rs.initiate`.
- Redis auth: `requirepass` + authenticated healthcheck.
- Creds live in `.env` (`MONGO_ROOT_*`, `REDIS_PASSWORD`, embedded in URIs); `.env.example`
  updated; prod-secrets gate now also rejects dev creds in `MONGODB_URI`/`REDIS_URL`.
- Vault TLS: self-signed cert via `infra/scripts/gen-vault-tls.sh` (gitignored),
  `vault.hcl` `tls_disable=0`, hvac CA verification (`VAULT_CACERT`), unseal scripts on
  https, `mongo-backup.sh` authenticated, systemd `ExecStartPre` + Makefile `up` gen cert.

Verification done locally: `py_compile`, both compose files + ci.yml parse (yaml),
`bash -n` on all scripts, real `gen-vault-tls.sh` run (correct SANs, idempotent),
extended prod-gate logic test — all passed.
⚠️ **NOT verified with a live `docker compose up`** — the dev environment has no
Docker/pip/npm. Before deploying, run the checklist below.

### Test checklist before deploying #7/#8 (run where Docker IS available)
1. `cp .env.example .env`; set strong `MONGO_ROOT_PASSWORD`/`REDIS_PASSWORD` and keep
   `MONGODB_URI`/`REDIS_URL` in sync with them.
2. `docker compose up --build` → confirm `mongo` healthy, `mongo-init` exits 0
   (replica set initiated **with auth**), `redis` healthy, `api` connects (no auth errors).
3. `make seed && make smoke` → all green.
4. Prod: `make vault-tls` (or rely on systemd ExecStartPre), `make up`, then
   `make unseal`; confirm api reads secrets from Vault over https (no cert errors).

## Top risks (see security-review.md for full list)

1. Default `JWT_SECRET`/pepper (`change-me-dev-only`) — mitigated by `#1` fail-fast.
2. Mongo/Redis without auth; Vault TLS off; (Portainer exposure mitigated by `#8`).
3. Wrong profitability numbers on real ΗΔΥΚΑ data (wholesale=0).
4. Critical ingestion path has no end-to-end tests.
5. Provisional ΗΔΥΚΑ contract ("ASSUMED") may break ingestion when the real spec lands.
