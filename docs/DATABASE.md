# RxVision — MongoDB Schema

Σύμβαση: **κάθε** collection (πλην `tenants`, `subscriptions`, global reference) έχει
`tenant_id` ως πρώτο πεδίο compound index. Χρόνοι σε UTC ISODate. Χρηματικά σε **minor
units** (λεπτά, integer) για ακρίβεια — όχι float.

Νaming: snake_case fields, `_id` ObjectId εκτός αν δηλώνεται natural key.

---

## Πίνακας collections

| Collection | Σκοπός |
|---|---|
| `tenants` | φαρμακεία (root του multi-tenancy) |
| `users` | χρήστες ανά tenant |
| `roles` | σύνολα permissions ανά tenant |
| `permissions` | global κατάλογος permission keys (tenant-side RBAC) |
| `platform_admins` | προσωπικό CloudOn (back-office) — ξεχωριστή ταυτότητα από τους `users` |
| `platform_groups` | ομάδες δικαιωμάτων του back-office |
| `pharmacies` | φυσικά σημεία/καταστήματα ενός tenant (chain support) |
| `prescription_executions` | εκτελεσμένες συνταγές (head) |
| `prescription_items` | γραμμές συνταγής (σκευάσματα) |
| `doctors` | ιατροί |
| `patients_anonymized` | ανωνυμοποιημένοι ασφαλισμένοι |
| `insurance_funds` | ασφαλιστικά ταμεία |
| `icd10_codes` | διαγνώσεις (global reference + tenant overlay) |
| `products` | σκευάσματα |
| `active_substances` | δραστικές ουσίες |
| `future_prescriptions` | μελλοντικές/επαναλαμβανόμενες |
| `profitability_snapshots` | precomputed κερδοφορία |
| `sync_jobs` | εργασίες ingestion |
| `audit_logs` | audit trail |
| `erp_connections` | εγκαταστάσεις SoftOne ERP φαρμακείων (platform, χωρίς tenant_id· κωδικός κρυπτογραφημένος) — σύνδεση ανά φαρμακείο στο `tenants.softone_erp`· είδη με `pharmacy_products.erp_mtrl` — βλ. docs/softone-erp.md |
| `commercial_systems` | κατάλογος εμπορικών προγραμμάτων (platform· `_id` = softone/ilyda/csa/other/…, `method` partner_api\|softone_bridge, `free_sales` free\|charged, `scopes`, `instructions`) — επιλογή ανά φαρμακείο στο `tenants.commercial_system {id, set_at, set_by}` + `tenants.modules.free_sales`· είδη μέσω API με `pharmacy_products.erp_source`+`erp_ref` (ευρετήριο partial) — βλ. docs/commercial-systems.md |
| `selfheal_events` / `selfheal_state` / `selfheal_query_stats` / `selfheal_indexes` | μηχανισμός αυτοδιόρθωσης (platform, χωρίς tenant_id· μόνο σχήματα ερωτημάτων, ποτέ τιμές) — βλ. OPERATIONS.md |
| `module_settings` | ρυθμίσεις module ανά tenant |
| `subscriptions` | συνδρομές/plans |

---

## 1. `tenants`
**Σκοπός:** ρίζα του multi-tenancy· κρατά settings, plan ref, modules, isolation tier.

```json
{
  "_id": "ObjectId",
  "name": "Φαρμακείο Παπαδόπουλος",
  "slug": "papadopoulos-athina",
  "country": "GR",                         // GR | CY
  "status": "active",                      // trial|active|suspended|pending_deletion
  "isolation_tier": "shared",              // shared|dedicated_db|dedicated_cluster
  "settings": {
    "locale": "el-GR", "timezone": "Europe/Athens",
    "currency": "EUR", "fiscal_month_close_day": 31
  },
  "subscription_id": "ObjectId(subscriptions)",
  "modules": {                             // override πάνω από το plan
    "profitability": "enabled",            // enabled|trial|locked
    "pharmacyone": "trial"
  },
  "credentials_ref": {                     // ΔΕΝ αποθηκεύονται raw creds
    "hdika": "vault://tenants/<id>/hdika",
    "gesy": null
  },
  "created_at": "ISODate", "updated_at": "ISODate", "deleted_at": null
}
```
**Indexes:** `{slug:1}` unique· `{status:1}`· `{country:1}`.
**Σχέσεις:** 1‑N → users, pharmacies, prescription_*. 1‑1 → subscriptions.

## 2. `users`
**Σκοπός:** λογαριασμοί ανά tenant.
```json
{
  "_id":"ObjectId","tenant_id":"ObjectId","email":"owner@pharm.gr",
  "password_hash":"argon2id$...","full_name":"Γ. Παπαδόπουλος",
  "role_ids":["ObjectId(roles)"],"pharmacy_ids":["ObjectId(pharmacies)"],
  "status":"active","mfa_enabled":true,
  "last_login_at":"ISODate","refresh_token_version":3,
  "created_at":"ISODate","updated_at":"ISODate"
}
```
**Indexes:** `{tenant_id:1, email:1}` unique· `{tenant_id:1, status:1}`.
**Σχέσεις:** N‑1 tenant· N‑N roles.

## 3. `roles`
```json
{"_id":"ObjectId","tenant_id":"ObjectId","key":"manager","name":"Διαχειριστής",
 "permissions":["prescriptions:read","doctors:read","profitability:read","settings:write"],
 "is_system":false,"created_at":"ISODate"}
```
**Indexes:** `{tenant_id:1, key:1}` unique.

## 4. `permissions` (global reference)
```json
{"_id":"prescriptions:read","resource":"prescriptions","action":"read",
 "description":"Ανάγνωση συνταγών","module":"prescription_analytics"}
```
**Indexes:** `{resource:1, action:1}`. **Σημ.:** seed-only, read-mostly.

## 4β. `platform_admins` + `platform_groups` (back-office RBAC)

Ξεχωριστό σύστημα από το tenant RBAC παραπάνω: άλλη ταυτότητα (`padmin` token), άλλος
κατάλογος ενεργειών. Ο κατάλογος **δεν** αποθηκεύεται σε collection — ζει στον κώδικα
(`app/services/platform_rbac.py`), ώστε χάρτης διαδρομών και δικαιώματα να μένουν
συγχρονισμένα και να ελέγχονται από test.

```json
// platform_admins
{"_id":"ObjectId","email":"…@cloudon.gr","full_name":"…","password_hash":"argon2…",
 "status":"active","super_admin":false,"group_ids":["ObjectId"],
 "refresh_token_version":0,"permissions":[]}
```
Το `permissions[]` είναι **legacy** (παλιά section keys) — διατηρείται για rollback και
αγνοείται από τον κώδικα. Τα ενεργά δικαιώματα προκύπτουν από τα `group_ids`.

```json
// platform_groups
{"_id":"ObjectId","key":"support","name":"Υποστήριξη πελατών","description":"…",
 "permissions":["tenants:read","subscriptions:read"],
 "is_system":true,"customized":false,"tenant_scope":null}
```
`is_system` = προεπιλεγμένη ομάδα (ενημερώνεται από το seed)· μόλις την πειράξει
άνθρωπος μπαίνει `customized:true` και το seed δεν την ξαναγράφει.
`tenant_scope:null` = όλοι οι πελάτες — **δεσμευμένο** για μελλοντικό περιορισμό ανά
πελάτη (μοντέλο account manager), ώστε να μπει χωρίς migration.

**Indexes:** `platform_groups {name:1}` unique · `platform_admins {group_ids:1}`.

## 5. `pharmacies`
**Σκοπός:** φυσικά καταστήματα (υποστήριξη αλυσίδας κάτω από έναν tenant).
```json
{"_id":"ObjectId","tenant_id":"ObjectId","name":"Κατάστημα Κέντρο",
 "external_codes":{"hdika_pharmacy_id":"GR12345","afm":"099..."},
 "address":{"city":"Αθήνα","postal":"10434","region":"Αττική"},
 "is_primary":true,"created_at":"ISODate"}
```
**Indexes:** `{tenant_id:1}`· `{tenant_id:1,"external_codes.hdika_pharmacy_id":1}`.

## 6. `prescription_executions` (head)
**Σκοπός:** μία εκτελεσμένη συνταγή. Καρδιά των analytics.
```json
{
  "_id":"ObjectId","tenant_id":"ObjectId","pharmacy_id":"ObjectId",
  "source":"HDIKA",                        // HDIKA|GESY
  "external_id":"GR-RX-2026-00098765",     // natural key από πηγή
  "executed_at":"ISODate",                 // ημερομηνία+ώρα εκτέλεσης
  "fund_id":"ObjectId(insurance_funds)",
  "doctor_id":"ObjectId(doctors)",
  "patient_ref":"ObjectId(patients_anonymized)",
  "repeat_current":1,"repeat_total":3,     // τρέχουσα/συνολικές επαναλήψεις
  "icd10":["E11.9"],                        // διαγνώσεις
  "amount_total":4250,                      // αξία συνταγής (cents)
  "amount_claimed":3800,                    // αιτούμενο προς ταμείο (cents)
  "patient_share":450,                      // συμμετοχή ασφαλισμένου (cents)
  "wholesale_cost":3100,                    // χονδρική αξία ειδών (cents, για κερδοφορία)
  "status":"executed",                      // executed|partial|cancelled
  "has_unexecuted_substances":false,
  "next_open_date":"ISODate|null",          // πότε ανοίγει η επόμενη επανάληψη
  "ingested_at":"ISODate","sync_job_id":"ObjectId(sync_jobs)",
  "hash":"sha256(...)"                      // για dedup/idempotency
}
```
**Indexes:**
- `{tenant_id:1, source:1, external_id:1}` **unique** (dedup)
- `{tenant_id:1, executed_at:-1}` (timeline/dashboard)
- `{tenant_id:1, doctor_id:1, executed_at:-1}` (doctor analytics)
- `{tenant_id:1, fund_id:1, executed_at:-1}` (ανά ταμείο)
- `{tenant_id:1, icd10:1}` (multikey, ICD analytics)
- `{tenant_id:1, next_open_date:1}` (future prescriptions)

**Σχέσεις:** 1‑N → prescription_items· N‑1 → doctor, fund, patient.

## 7. `prescription_items` (γραμμές)
```json
{"_id":"ObjectId","tenant_id":"ObjectId","execution_id":"ObjectId",
 "product_id":"ObjectId(products)","active_substance_id":"ObjectId",
 "quantity":2,"retail_price":1200,"wholesale_price":900,
 "margin":300,                              // retail - wholesale (cents)
 "amount_claimed":1080,"patient_share":120,
 "is_executed":true,"category":"FYK",       // FYK|vaccine|narcotic|special|normal
 "executed_at":"ISODate"}                    // denormalized για aggregation χωρίς join
```
**Indexes:** `{tenant_id:1, execution_id:1}`· `{tenant_id:1, product_id:1, executed_at:-1}`·
`{tenant_id:1, active_substance_id:1}`· `{tenant_id:1, category:1, executed_at:-1}`.
**Σημ.:** denormalize `executed_at`, `doctor_id` (optional) για να αποφεύγουμε `$lookup`.

## 8. `doctors`
```json
{"_id":"ObjectId","tenant_id":"ObjectId","full_name":"Δρ. Α. Ιωάννου",
 "specialty":"Παθολόγος","external_codes":{"etaa_id":"..."},
 "first_seen_at":"ISODate","created_at":"ISODate"}
```
**Indexes:** `{tenant_id:1, full_name:1}`· `{tenant_id:1,"external_codes.etaa_id":1}`.
**Σημ.:** αξία/πλήθος/κερδοφορία/νέοι-πελάτες υπολογίζονται με aggregation (όχι αποθηκευμένα),
ή precomputed σε snapshot.

## 9. `patients_anonymized`
**Σκοπός:** ασφαλισμένος χωρίς PII — μόνο pseudonymous id + αδρά χαρακτηριστικά.
```json
{
  "_id":"ObjectId","tenant_id":"ObjectId",
  "pseudo_id":"hmac_sha256(amka, tenant_pepper)",  // σταθερό ανά tenant, μη αντιστρέψιμο
  "sex":"F",                                        // M|F|U
  "age_group":"65-74",                              // bucket, ΟΧΙ ημ. γέννησης
  "residence_area":"Αττική",                        // region-level, ΟΧΙ διεύθυνση
  "first_seen_at":"ISODate","last_seen_at":"ISODate",
  "rx_count":42,"rx_value_total":182000,            // denormalized counters
  "lifecycle":"active",                             // new|active|inactive
  "created_at":"ISODate"
}
```
**Indexes:** `{tenant_id:1, pseudo_id:1}` unique· `{tenant_id:1, lifecycle:1}`·
`{tenant_id:1, age_group:1, sex:1}`.
**GDPR:** δεν περιέχει AMKA/όνομα/ΑΦΜ/ημ.γέννησης. Βλ. [SECURITY_GDPR.md](SECURITY_GDPR.md).

## 10. `insurance_funds`
```json
{"_id":"ObjectId","tenant_id":"ObjectId","code":"EOPYY","name":"ΕΟΠΥΥ",
 "country":"GR","created_at":"ISODate"}
```
**Indexes:** `{tenant_id:1, code:1}` unique.

## 11. `icd10_codes` (global reference + tenant counters)
```json
{"_id":"E11.9","chapter":"E","title_el":"Σακχ. διαβήτης τύπου 2, χωρίς επιπλοκές",
 "title_en":"Type 2 diabetes mellitus without complications"}
```
**Indexes:** `{chapter:1}`· text index σε `title_el`. Global read-only seed.

## 12. `products` (σκευάσματα)
```json
{
  "_id":"ObjectId","tenant_id":"ObjectId",
  "barcode":"5201234567890","name":"Glucophage 850mg",
  "active_substance_id":"ObjectId","icd10_links":["E11.9"],
  "retail_price":420,"wholesale_price":310,
  "margin":110,"margin_pct":26.19,
  "category":"normal",                      // FYK|vaccine|narcotic|special|normal
  "flags":{"is_fyk":false,"is_vaccine":false,"is_narcotic":false},
  "rx_frequency":318,                       // συχνότητα εμφάνισης (denormalized)
  "updated_at":"ISODate"
}
```
**Indexes:** `{tenant_id:1, barcode:1}` unique· `{tenant_id:1, active_substance_id:1}`·
`{tenant_id:1, category:1}`· `{tenant_id:1, margin_pct:1}` (low-profitability queries).

## 13. `active_substances`
```json
{"_id":"ObjectId","tenant_id":"ObjectId","name":"Metformin","atc":"A10BA02",
 "created_at":"ISODate"}
```
**Indexes:** `{tenant_id:1, atc:1}`· `{tenant_id:1, name:1}`.

## 14. `future_prescriptions`
**Σκοπός:** συνταγές που ανοίγουν, για demand forecast & order suggestions.
```json
{"_id":"ObjectId","tenant_id":"ObjectId","patient_ref":"ObjectId",
 "source_execution_id":"ObjectId","expected_open_date":"ISODate",
 "products":[{"product_id":"ObjectId","expected_qty":1}],
 "confidence":0.92,"status":"pending",     // pending|opened|missed
 "created_at":"ISODate"}
```
**Indexes:** `{tenant_id:1, expected_open_date:1, status:1}`· `{tenant_id:1, patient_ref:1}`.

## 15. `profitability_snapshots`
**Σκοπός:** precomputed κερδοφορία ανά περίοδο/διάσταση (dashboard speed).
```json
{"_id":"ObjectId","tenant_id":"ObjectId","period":"2026-05","grain":"month",
 "dimension":"fund","dimension_id":"ObjectId(insurance_funds)",
 "rx_count":1240,"amount_claimed":4250000,"wholesale_cost":3100000,
 "gross_profit":1150000,"margin_pct":27.06,"computed_at":"ISODate"}
```
**Indexes:** `{tenant_id:1, period:1, dimension:1}`· `{tenant_id:1, grain:1, period:-1}`.

## 16. `sync_jobs`
```json
{"_id":"ObjectId","tenant_id":"ObjectId","source":"HDIKA","type":"incremental",
 "status":"success",                       // queued|running|success|failed|partial
 "cursor":{"from":"ISODate","to":"ISODate"},
 "stats":{"fetched":320,"inserted":300,"duplicates":18,"invalid":2},
 "attempts":1,"error":null,
 "started_at":"ISODate","finished_at":"ISODate"}
```
**Indexes:** `{tenant_id:1, source:1, started_at:-1}`· `{status:1}`.

## 17. `audit_logs`
```json
{"_id":"ObjectId","tenant_id":"ObjectId","actor_user_id":"ObjectId",
 "action":"prescriptions:export","resource":"prescription_executions",
 "request_id":"uuid","ip":"…","outcome":"success",
 "meta":{"filters":{...},"count":1240},"at":"ISODate"}
```
**Indexes:** `{tenant_id:1, at:-1}`· `{tenant_id:1, actor_user_id:1, at:-1}`·
TTL προαιρετικό (π.χ. retention 24 μήνες) ανάλογα με πολιτική.

## 18. `module_settings`
```json
{"_id":"ObjectId","tenant_id":"ObjectId","module":"order_suggestions",
 "config":{"lead_time_days":3,"safety_stock_pct":15,"include_area_oncall":true},
 "updated_at":"ISODate"}
```
**Indexes:** `{tenant_id:1, module:1}` unique.

## 19. `subscriptions`
```json
{"_id":"ObjectId","tenant_id":"ObjectId","plan":"pro",       // free_trial|basic|pro|enterprise
 "status":"active","trial_ends_at":"ISODate|null",
 "seats":5,"price_per_pharmacy":4900,"currency":"EUR",
 "addons":["pharmacyone"],
 "modules_included":["dashboard","prescription_analytics","doctor_analytics",
                     "patient_analytics","icd10_analytics","profitability"],
 "limits":{"pharmacies":3,"history_months":24,"api_sync":true},
 "current_period_end":"ISODate","created_at":"ISODate"}
```
**Indexes:** `{tenant_id:1}` unique· `{status:1, current_period_end:1}`.

---

## 20. Συλλογές εβδομάδας 20–27/09/2026

Όλες φέρουν **`tenant_id`** και προσπελαύνονται **μόνο** μέσω repository που επεκτείνει το
`BaseRepository` (ο ΕΝΑΣ κανόνας). Ελέγχονται από `scripts/ci/check_tenant_isolation.py`.

### `advance_dispensings` — προχορηγήσεις («δανεικά»)
| πεδίο | τι είναι |
|---|---|
| `patient_ref` | **pseudo_id** του πελάτη — επιλέγεται από λίστα, ποτέ ελεύθερο κείμενο |
| `items[]` | `{barcode, gs1, name, qty}` — **μία φόρμα → πολλά σκευάσματα** |
| `gs1` | **ΟΛΟΚΛΗΡΟΣ** ο κωδικός GS1, όχι μόνο το σειριακό |
| `expected_at` | πότε θα φέρει τη συνταγή → τροφοδοτεί τη λίστα ημέρας & το σήμα Συμβούλου |
| `closed_at`, `closed_by` | κλείσιμο όταν έρθει η συνταγή |

### `patient_groups` — Οικογένειες & Δομές Φροντίδας
| πεδίο | τι είναι |
|---|---|
| `kind` | `"family"` ή `"care"` — **ίδια συλλογή, δύο κυκλώματα** |
| `members[]` | `{pseudo_id, role, joined_at, left_at, charges_from}` — **ποτέ ΑΜΚΑ** |
| `members[].role` | `parent` → γονική μέριμνα σε ανήλικα μέλη, **παύει αυτόματα στα 18** |
| `charges_from` | αφετηρία χρεώσεων της δομής (μέλος που μπήκε Μάιο δεν χρωστά για Μάρτιο) |

### `care_ledger` — καθολικό χρεώσεων δομής
`group_id` · `at` · `amount_cents` · `month`. Η δομή χρωστά **μόνο τη συμμετοχή** του
ασφαλισμένου· ό,τι καλύπτει το ταμείο δεν την αφορά.
⚠ Τα όρια μήνα υπολογίζονται σε **UTC**, όχι ώρα Αθήνας (βλ. `deep-audit-2026-09-27.md` Β4).

### `care_authorizations` — εξουσιοδοτήσεις πύλης
`patient_ref` (ποιος εξουσιοδοτεί) · `grantee_ref` (ποιος βλέπει) · `reason` · `revoked_at`.
**Ρητή συγκατάθεση ενήλικα** — ανεξάρτητη από συγγένεια. Η γονική μέριμνα ΔΕΝ γράφεται εδώ:
προκύπτει από `patient_groups.members[].role="parent"` + ηλικία.

### `connect_policies` + κρατήσεις — RxVision Connect
`network_id` · `afm` των μελών · `share_stock` · `reservations[]` με λήξη (beat
`connect.expire_reservations`). ⚠ **`None` ≠ `0`**: άγνωστο απόθεμα δεν εμφανίζεται ως μηδέν.

### `catalog_sync_events` — αποστολές έτοιμου καταλόγου
`tenant_id` · `at` · `added/updated/skipped` · `by`.
> ℹ Ορίζεται στο `repositories/catalog_sync_events.py` αλλά **δεν υπάρχει ακόμη στην παραγωγή**
> (καμία αποστολή δεν έχει τρέξει· η MongoDB δημιουργεί τη συλλογή στο πρώτο insert). Νυχτερινή αποστολή
(`catalog_categories.sync_catalogs`) — ο φαρμακοποιός διαλέγει, εμείς στέλνουμε.

### `addon_grants` — ΙΣΤΟΡΙΚΟ δοκιμών δυνατοτήτων
`module` · `days` · `at` (έναρξη) · `expires_at` · `by` (`self-service`/`announcement`/admin).

> ⚠ **ΔΥΟ ΠΗΓΕΣ — μην τις μπερδέψεις.** Η **ζωντανή** λήξη ζει στο
> **`tenants.module_trials`** (από εκεί χτίζεται το `mtrl` του JWT και γίνεται ο έλεγχος σε
> κάθε αίτημα). Το `addon_grants` είναι **ιστορικό** με **πολλές** εγγραφές ανά module.
> Για το «πότε ξεκίνησε η δοκιμή που ισχύει» πάρε **`max(at)`**, ΟΧΙ `max(expires_at)` —
> πραγματικό παράδειγμα: εγγραφή με `expires_at=22/10` ενώ ίσχυε **03/10**.

### `release_notes` — «Τι νέο υπάρχει»
`version` · `title` · `date` · `items[]` (`{title, body, where, icon}`) · `published`.
Το **`where`** είναι υποχρεωτικό: κάθε δυνατότητα λέει **πού θα τη βρει** ο πελάτης.
⚠ Σειρά εκδόσεων με **`vsort`** (συμβολοσειρά με μηδενικά) — η MongoDB συγκρίνει πίνακες με
το **μέγιστο στοιχείο**, οπότε `[1,10,0]` δεν ταξινομείται όπως περιμένεις.

### `session_log` — μόνιμο ημερολόγιο συνδέσεων
`started_at` · `last_seen_at` · `ended_at` · `ended_reason` · `duration_seconds` ·
`impersonation`. Γράφεται στο **ΑΝΟΙΓΜΑ** (όχι στο κλείσιμο) — αλλιώς κάθε συνεδρία που
τελειώνει με «έκλεισα τον browser» δεν θα καταγραφόταν ποτέ. Το `user_sessions` απαντά
«ποιος είναι **τώρα** μέσα» και σβήνεται από TTL 10΄· το `session_log` κρατά το ιστορικό.

### `api_keys` — κλειδιά Partner API (ανά φαρμακείο)
`{_id, tenant_id, name, prefix, key_hash (SHA-256), scopes[], ip_allowlist[], gdpr_ack,
created_at, expires_at, created_by, last_used_at, last_used_ip, calls, revoked_at, revoked_by}`
Ευρετήρια: `key_hash` **unique**, `tenant_id`.
⚠ Το **ωμό κλειδί δεν αποθηκεύεται ποτέ** — μόνο hash + ορατό πρόθεμα. Χαμένο κλειδί ⇒ ανάκληση
και νέο, ποτέ ανάκτηση.

### `pos_sales` — πωλήσεις ταμείου από εμπορικό πρόγραμμα
`{_id, tenant_id, external_id, sold_at, total_cents, computed_cents, total_mismatch,
payment_method, operator, till, customer_ref, lines[{barcode, quantity, unit_price_cents,
discount_cents, vat_pct, kind, line_total_cents, erp_ref?}], source (partner_api|softone), api_key_id,
received_at, cancelled, doc_no, doc_kind (sale|return), fingerprint, revision, updated_at, deleted_in_erp?}`
**10/12/2026:** ΕΝΑ σημείο εγγραφής `services/pos_sales.upsert` (API + γέφυρα SoftOne): ίδιο `fingerprint` →
duplicate· διαφορετικό → αντικατάσταση (`revision`+1)· `cancelled` → εκτός κάθε συνόλου. SoftOne: `external_id` =
`softone:<FINDOC>`, `customer_ref` = `softone:<TRDR>`.
Ευρετήρια: `tenant_id+external_id` **unique** (ιδεμποτεντία), `tenant_id+sold_at`,
`tenant_id+lines.barcode`.
`kind`: `rx` | `otc` | `para` | `service`. **Επιστροφή = αρνητικό `quantity`**, όχι άλλος τύπος.
⚠ Οι ελεύθερες πωλήσεις **δεν αναμειγνύονται** με τα αναλυτικά εκτελέσεων/ΕΟΠΥΥ.

### `partner_customers` — γέφυρα «πελάτης εμπορικού ↔ ασθενής» (27/09/2026)
`{_id, tenant_id, customer_ref, patient_ref, method (amka|phone), api_key_id, linked_at}`
Ευρετήρια: `tenant_id+customer_ref` **unique**, `tenant_id+patient_ref`.

Είναι **δείκτης και τίποτα άλλο**: η διαγραφή του δεν αγγίζει κανένα δεδομένο υγείας (GDPR —
δικαίωμα διαγραφής χωρίς παρενέργειες). Χάρη σ' αυτόν, **κανένα δικό μας id δεν φεύγει ποτέ από
το API** και το ΑΜΚΑ ταξιδεύει **μία φορά**, στη σύνδεση.

### `loyalty_ledger` — προσθήκη πεδίου `dedup_key` (27/09/2026)
Νέο **sparse** ευρετήριο `tenant_id+dedup_key`. Κάθε κίνηση αξίας που έρχεται από **μηχανή**
(ταμείο μέσω API) φέρει κλειδί ιδεμποτεντίας: `pos:earn:{external_id}` για πίστωση,
`pos:redeem:{external_id}` για εξαργύρωση. Χωρίς αυτό, ένα timeout και μια επανάληψη ξοδεύουν
δύο φορές το πορτοφόλι του πελάτη.

### `loyalty_config` — νέες ρυθμίσεις πόντων ταμείου
`pos_earn_enabled` (**false** εξ ορισμού) · `pos_earn_pct` (0–100, clamp στο `save_config`).
Μετρά **μόνο** η αξία μη-συνταγογραφούμενων — τα rx έχουν κρατική διατίμηση.

### Loyalty v3 — προσφορές & κινήσεις (03/12/2026)
- `loyalty_config`: `source_mode` (`executions` εξ ορισμού | `executions_and_sales`), `stacking_policy`
  (`stack_all`|`best_only`|`priority`), `rx_earning_enabled` (false), `rx_earning_accepted {by, at}`.
- `loyalty_offers` — `{type, name, short_desc, long_desc, terms, tags, is_featured, status, valid_from, valid_to,
  conditions{product_rules[{field,values}], channels, branches, include_rx, min_purchase_cents},
  award{type, value, applied_on, free_product_barcode}, limits{max_per_transaction_cents, times_per_contact,
  contact_cap{period,cents}}, excluded[], redemption{instant:false, expiry_months}, sort_order, deleted_at}`.
  Ευρετήριο `(tenant_id, sort_order)`. Διαγραφή = soft (`deleted_at`).
- `loyalty_events` — μία ανά αξιολογημένη πώληση/γεγονός μέλους: `source_ref` (unique ανά tenant,
  `sale:{dedup_key}`), `type`, `channel`, `patient_ref`, `performed_at`, `spend_cents`, `award_cents`,
  `lines[]` (**rx γραμμές χωρίς barcode/κατηγορία/μάρκα**), `breakdown[]`, `skipped[]`.
  Στο `_PATIENT_RELATIONS` (συγχώνευση ασθενών) και στο GDPR export.
- `loyalty_audit_log` — ποιος άλλαξε ποια προσφορά, πότε.
- `loyalty_ledger`: οι απονομές γράφονται ως `type:"adjust"` + `kind:"award"`, `offer_id`, `event_ref`,
  `lines`, `expires_at`, `dedup_key = {event_ref}:{offer_id}` → μετρούν ήδη σε κάθε υπόλοιπο.
  Ευρετήριο sparse `(tenant_id, patient_ref, kind, offer_id)`.

## 21. Δίκτυο φαρμακείων & παραστατικά (01/12/2026)

### `pharmacy_networks` — ένα έγγραφο ανά δίκτυο (unique `head_tenant_id`)
```
{ _id, head_tenant_id, owner_user_id, count: N, afm_mode: "same"|"different",
  billing_mode: "single"|"per_pharmacy",
  slots: [{ n, tenant_id|null, status: "active"|"pending", activated_at, activated_by,
            company?: {afm, name, title, doy, address, postal_code, city},   // δηλωμένα στην εγγραφή
            joined?: true }],                                                // φαρμακείο που εντάχθηκε
  pending_count?: int,            // μείωση κενών θέσεων στην ανανέωση
  pending_removals?: [tenant_id], // ενεργά φαρμακεία που φεύγουν στην ανανέωση
  pending_joins?: [{tenant_id, at, requested_at, by}],
  converted_from_single?: true, created_at, updated_at }
```
Η θέση 1 είναι ΠΑΝΤΑ το κεντρικό.

### Νέα πεδία σε υπάρχουσες συλλογές
- **`subscriptions`**: `network_count` (κεντρικό — πόσα φαρμακεία πληρώνει)· `network_head` (υποκατάστημα —
  tenant του κεντρικού· index sparse)· στο υποκατάστημα `payment_status: "network"` και ΚΑΜΙΑ κάρτα. Τα `seats`
  είναι ΑΝΑ φαρμακείο (ο καθρέφτης δεν τα αγγίζει). `left_network_at` όταν αφαιρείται.
- **`tenants`**: `network_id`, `network_role` (`head`|`branch`), `network_slot`.
- **`pending_registrations`**: `network_count`, `network: {afm_mode, billing_mode, members[]}`.
- **`prescription_executions`**: `coupons_stale` (index partial `true`), `coupons_refreshed_at`,
  `coupon_refresh_attempts` — βλ. `ARCHITECTURE.md` §10ζ.
- **`invoices`** (αυτόματα): `lines[]` `{description, item_key, mtrl, qty, unit_net, net, gross, vat_rate}` +
  `subtotal_net` + `discount` — όπως τα χειροκίνητα. `source_ref` με κατάληξη `#n` (ένα παραστατικό ανά φαρμακείο
  της ίδιας πληρωμής). `customer` = το φαρμακείο-λήπτης όταν η τιμολόγηση είναι ανά φαρμακείο.

## Index bootstrap
Όλα τα indexes δημιουργούνται idempotent στο app startup (`core/db.py:ensure_indexes()`),
ώστε deployment = αυτόματο index sync. Sharding key (Phase 2): `tenant_id` (hashed) στα
μεγάλα collections (`prescription_executions`, `prescription_items`).

### `vaccinations` — ταμείο ασφαλισμένου (07/12/2026)
Νέα πεδία από το Μητρώο Εμβολιασμών ΗΔΥΚΑ (`patient.socialInsurance`): `fund_code` (σύντομο όνομα,
ΙΔΙΟ με το `insurance_funds.code` των συνταγών, π.χ. «Τ.Υ.Π.Ε.Τ.»), `fund_name`, `fund_hdika_id`. Το ΑΜΑ
δεν αποθηκεύεται. Η υποβολή όπου πάει ένας εμβολιασμός «92…» αποφασίζεται σε ΕΝΑ σημείο:
`ReimbursementRepository.vacc_group` — ταμείο ομάδας ΕΟΠΥΥ → «ΕΟΠΥΥ - Εμβόλια», άλλο ταμείο → η δική
του ομάδα, χωρίς ταμείο → ΕΟΠΥΥ (εγγραφές πριν τον επόμενο συγχρονισμό, κάθε 6 ώρες).

### `cy_dispensings.effective_date` — πρόγραμμα φάσεων (07/12/2026)
Η ημερομηνία συνταγογράφησης (`PrescriptionEffectiveDate`) είναι σταθερή ανά συνταγή και είναι η ΜΟΝΗ άγκυρα
του προγράμματος φάσεων (κανόνας ΟΑΥ, επιβεβαιωμένος): φάση k≥2 ανοίγει `effective + 11 + 30·(k−2)`
(`services/cy/chains.py::phase_opens`). Η καθυστέρηση μιας φάσης δεν μετακινεί τις επόμενες. Το `next_due`
των `chains()` (πύλη, υπενθυμίσεις, Σύμβουλος, ομάδες, νοημοσύνη) και η συμμόρφωση (`adherence`) βγαίνουν
από εδώ. Εφεδρικά, μόνο αν λείπει το `effective_date`: τελευταία εκτέλεση + διάρκεια θεραπείας.

### `cy_dispensings` — ακυρωμένες εκτελέσεις ΓεΣΥ (07/12/2026)
Η πύλη ΓεΣΥ επιτρέπει αλλαγή/ακύρωση εκτέλεσης έως 10 ημέρες μετά. Αλλαγή = ΙΔΙΟ `dispensing_id`, όλη η
εκτέλεση με νέα ημερομηνία (→ `save` ενημερώνει, `versions`/`history`). Ακύρωση = η εκτέλεση λείπει από την
πηγή (το PharmacyOne δίνει μόνο `Sent`). Νέα πεδία: `cancelled` (bool), `cancelled_at`, `cancel_reason`
(`missing_from_source`), `restored_at`. Ο `CyDispensingRepository` εξαιρεί ΑΥΤΟΜΑΤΑ τις ακυρωμένες σε κάθε
ανάγνωση/aggregation (`ACTIVE`)· `include_cancelled=True` μόνο για τον συγχρονισμό. Η συμφωνία
(`reconcile_with_source`) τρέχει μετά από κάθε επιτυχή συγχρονισμό, για τις τελευταίες `LOCK_DAYS=10`
ημέρες (ανάγνωση `RECENT_DAYS=11`), με φρένο: >30% και >20 λείπουν → καμία αλλαγή.

