# SoftOne ERP φαρμακείων (Ελλάδα) — τεχνική εικόνα

> Απόφαση: `docs/decisions.md` → ADR-2026-12-10-a. Κώδικας: `backend/app/services/softone_erp.py`.
> ΔΕΝ είναι το `softone_service.py` (το δικό μας SoftOne για τιμολόγηση/myDATA).

## Τι κάνει
Διαβάζει (ποτέ δεν γράφει) από το SoftOne του φαρμακείου, μέσω των custom JS `RxVision/get_params`,
`get_items`, `get_stocks`, `get_sales` στο `https://<domain>.oncloud.gr/s1services`, και ενημερώνει την Αποθήκη
(`pharmacy_products`).

## Ρύθμιση (αναθεώρηση 10/12/2026: admin = εγκατάσταση, φαρμακοποιός = τι και πώς)
1. **Adminpanel → SoftOne ERP φαρμακείων** (`/admin/softone-erp`): νέα σύνδεση = όνομα, domain (μόνο ο υποτομέας
   του oncloud.gr), χρήστης, κωδικός (κρυπτογραφημένος, δεν επιστρέφεται), appId, REFID. Χωρίς εταιρεία ρύθμισης:
   η είσοδος για τις επιλογές γίνεται `login` → `objs` → `authenticate` (εταιρεία του REFID, αλλιώς η πρώτη).
2. **Καρτέλα φαρμακείου → Εμπορικό πρόγραμμα = SoftOne → Ανάθεση** εγκατάστασης (`assign`). Δεν συγχρονίζεται
   τίποτα ακόμη (`due_tenants` θέλει `company`).
3. **Φαρμακοποιός → Ρυθμίσεις → Εμπορικό πρόγραμμα → «Ρύθμιση συγχρονισμού»** (`configure`, `settings:write`):
   εταιρεία/υποκατάστημα, **μία ή περισσότερες αποθήκες**, `sync_items`/`sync_stock`/`sync_sales`, `stock_basis`
   (`available` | `stock`). Επικύρωση με το ίδιο το ERP· αλλαγή εταιρείας/αποθηκών/τρόπου ⇒ μηδενισμός συγχρονισμών.
   Απόθεμα κλειστό ⇒ `erp_stock_free` στα είδη (ο φαρμακοποιός κινεί απόθεμα· τιμές μένουν κλειδωμένες).
4. Αποσύνδεση: τα είδη μένουν με τις τελευταίες τιμές/απόθεμα και ξεκλειδώνουν (`$unset erp_mtrl, erp_wh, …`).

## Απόθεμα πολλών αποθηκών
Η `get_items` καλείται με `stock:false`· το απόθεμα έρχεται ΜΟΝΟ από `get_stocks`, μία φορά ανά αποθήκη, με δικό
της `timestamp` (`stocks_last_syncs[<whouse>]`). Ανά είδος: `erp_wh{<whouse>: {stock,reserved,available}}` →
`erp_stock` (άθροισμα) → `stock_qty` = max(0, άθροισμα `available` ή `stock`). Αποθήκη που αφαιρείται βγαίνει από το
άθροισμα στην επόμενη ενημέρωση. Οι πωλήσεις ζητούνται ανά αποθήκη (ίδιο FINDOC = ίδιο `external_id`).

## Συγχρονισμός (Celery, δρόμος `sync`)
- `softone-erp-sync` κάθε 5′ (λεπτά 2,7,…): ό,τι έχει επιλέξει ο φαρμακοποιός — είδη (`timestamp=items_last_sync`),
  απόθεμα ανά αποθήκη, πωλήσεις.
- `softone-erp-nightly` 01:20: επιπλέον ΠΛΗΡΕΣ απόθεμα (διαγραμμένα παραστατικά δεν φαίνονται με timestamp).
- `last_sync` = `server_time` της ΠΡΩΤΗΣ σελίδας· αποθηκεύεται μόνο αν πέτυχαν ΟΛΕΣ οι σελίδες.
- Μία δουλειά ανά ERP τη φορά (Redis `softone_erp:lock:<conn>`)· σελίδες σειριακά, 1.000/σελίδα.
- Σφάλμα συνεδρίας → νέα είσοδος + ΜΙΑ επανάληψη. clientID μόνο στη μνήμη της διεργασίας.

## Αντιστοίχιση είδους
| ERP | pharmacy_products |
|---|---|
| `id` (MTRL) | `erp_mtrl` (int) — σταθερό κλειδί |
| `code1` → πρώτο `barcodes` → `code` | `barcode` (κύριο)· τα υπόλοιπα → `barcodes` |
| `retail_price` / `wholesale_price` | `price_cents` / `wholesale_cents` (λεπτά) |
| `vat_percent` | `vat_rate` |
| `get_stocks` ανά αποθήκη | `erp_wh` → `erp_stock` (άθροισμα) → `stock_qty` (διαθέσιμο ή φυσικό, ≥0) |
| `active=false` | `active=false` (ποτέ διαγραφή) |

Ταίριασμα: `erp_mtrl` → αλλιώς barcode υπάρχοντος είδους (το «αναλαμβάνει», κρατά φωτο/e-shop)· barcode
που ανήκει ήδη σε ΑΛΛΟ είδος του ERP = σύγκρουση (παραλείπεται, μετριέται). Νέο είδος: τύπος/κατηγορία/φωτο
από τον κύριο κατάλογο αν υπάρχει το barcode, αλλιώς ΦΠΑ 6% → συνταγογραφούμενο, αλλιώς παραφάρμακο.
Πλήρης λήψη: ό,τι είχαμε από το ERP και δεν ήρθε → ανενεργό (ΟΧΙ αν η λίστα ήρθε άδεια).

## Κλείδωμα (`ERP_OWNED`)
`name, price_cents, wholesale_cents, vat_rate, price_includes_vat, stock_qty, active, barcodes` — τα αγνοεί το
`upsert` (χειροκίνητα, Excel/XML), το `catalog_sync` (νυχτερινός κατάλογος) δεν τα γράφει, `apply_stock` →
None (Connect παραλείπει), `/warehouse/move` → 409 `erp_managed`, `set_flags(active)`/`delete` → `erp_managed`.
Ο έτοιμος κατάλογος (λήξη `catalog_seed`) δεν σβήνει/κλειδώνει είδη με `erp_mtrl`.

## Πλήρης λήψη που συνεχίζεται (10/12/2026)
Το πρώτο πλήρες απόθεμα ενός μεγάλου καταλόγου (44.807 είδη, ~860/λεπτό) θέλει ~55′, ενώ η εργασία του
κύκλου κόβεται στα 25′ — και η πρόοδος γραφόταν μόνο στο τέλος, άρα κάθε κύκλος ξανάρχιζε από το 0 και η λήψη
δεν ολοκληρωνόταν ΠΟΤΕ (σιωπηλά). Τώρα:
- `items_full_progress` / `stocks_full_progress[<whouse>]` = `{offset, started}` γράφονται μετά από ΚΑΘΕ
  σελίδα· ο επόμενος κύκλος συνεχίζει από το ίδιο offset. Δρομέας μετά το τέλος = `server_time` της ΑΡΧΗΣ.
- Ποια είδη ήρθαν στο πέρασμα: `erp_seen_at = pass_at` (όχι λίστα στη μνήμη)· στο τέλος απενεργοποιούνται
  όσα έχουν παλαιότερο/κανένα `erp_seen_at`, και ακολουθεί η απόσυρση ειδών εκτός ERP.
- `CYCLE_BUDGET_S` (20′, κοινός για όλα τα φαρμακεία του κύκλου): όταν τελειώσει, `_Paused` → ήπια διακοπή,
  `last_result.paused = items|stocks`. Οι πωλήσεις τρέχουν μόνο αν είδη/απόθεμα ολοκληρώθηκαν.
- `due_tenants`: όποιο περιμένει περισσότερο (`last_run_at`) πρώτο — κανένα φαρμακείο δεν μένει πίσω.
- Διακοπή από το όριο της εργασίας ή απρόσμενο σφάλμα → `last_result = {ok: False, error: timeout|internal}`
  (ποτέ σιωπηλά)· `warehouse_status.full_in_progress` δείχνει ότι η πρώτη λήψη συνεχίζεται.

## Μία πηγή αλήθειας (10/12/2026, ADR-2026-12-10-e)
`commercial_systems.owns_catalog(tenant)` = γέφυρα ρυθμισμένη με `sync_items`, ή πρόγραμμα API που έχει
στείλει είδη. Όταν ισχύει:
- **Profarm** (`profarm_service._upsert_profarm_product`, ίδιο σημείο για εισαγωγή και ανανέωση τιμών): σε
  είδος `is_erp` γράφει μόνο σύνδεσμο Profarm + φωτογραφία/περιγραφή όπου λείπουν· ΝΕΟ είδος → `skip`.
- **Νυχτερινός κατάλογος** (`catalog_sync`): δεν προσθέτει είδη (τα πεδία `ERP_OWNED` τα παρέλειπε ήδη).
- **Τιμές ΗΔΥΚΑ** (`hdika_catalog.apply_rx_prices`): δεν γράφει τιμή/χονδρική σε είδος `is_erp`· όταν η
  τιμή διαφέρει κρατά `hdika_price_cents` (ένδειξη «⚠ ΗΔΥΚΑ» στην Αποθήκη), αλλιώς `None`.
- **Χειροκίνητα/Excel/XML/ενεργοποίηση ΗΔΥΚΑ/έτοιμος κατάλογος/δείγμα** (`PharmacyCatalogRepository.upsert`,
  `copy_from`, `load_sample`): νέο είδος → `erp_managed_catalog`.
- **Απόσυρση**: μετά από ΠΛΗΡΗ, μη-κενή λίστα ειδών, ό,τι ενεργό δεν ανήκει στο ERP → `active=False`,
  `erp_retired=True` (`retire_foreign_items`). Επαναφορά (`restore_retired`) σε αποσύνδεση, αλλαγή
  προγράμματος ή `sync_items=False`. Αν το είδος μπει στο ERP με ίδιο barcode, το `apply_items` το δένει
  και σβήνει το σημάδι. Επεξεργασία από τον φαρμακοποιό ΔΕΝ το ξαναζωντανεύει.
- Για προγράμματα μέσω API δεν υπάρχει ακόμη «πλήρης λίστα» → δεν γίνεται απόσυρση (μόνο τα υπόλοιπα).

## Endpoints (adminpanel, RBAC στο `platform_rbac._ADMIN`)
`GET/POST /admin/softone-erp/connections` · `PUT/DELETE …/{id}` · `POST …/{id}/test` (integrations:*)
`GET/PUT/PATCH/DELETE /admin/tenants/{id}/softone-erp` · `POST …/params` · `POST …/sync?full=` (tenants:credentials)
Φαρμακοποιός: `GET /catalog/warehouse` → `erp` (κατάσταση, χωρίς στοιχεία σύνδεσης).

Τεστ: `backend/tests/test_softone_erp.py` (ψεύτικο ERP με httpx.MockTransport).

## Πωλήσεις (`get_sales`) και σχέση με το «Εμπορικό πρόγραμμα» (10/12/2026)
Η γέφυρα είναι η μορφή «softone_bridge» του εμπορικού προγράμματος (docs/commercial-systems.md). Μετά τα
είδη/απόθεμα τραβά και πωλήσεις → `pos_sales` μέσω `services/pos_sales.upsert` (ίδιο σημείο με το Partner API).
Προδιαγραφή για τον διαχειριστή του ERP: docs/softone-get-sales-spec.md. Σφάλμα πωλήσεων δεν ρίχνει τον
συγχρονισμό· φαίνεται στο `last_result.sales`.

