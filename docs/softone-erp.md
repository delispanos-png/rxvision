# SoftOne ERP φαρμακείων (Ελλάδα) — τεχνική εικόνα

> Απόφαση: `docs/decisions.md` → ADR-2026-12-10-a. Κώδικας: `backend/app/services/softone_erp.py`.
> ΔΕΝ είναι το `softone_service.py` (το δικό μας SoftOne για τιμολόγηση/myDATA).

## Τι κάνει
Διαβάζει (ποτέ δεν γράφει) από το SoftOne του φαρμακείου, μέσω των custom JS `RxVision/get_params`,
`get_items`, `get_stocks`, `get_sales` στο `https://<domain>.oncloud.gr/s1services`, και ενημερώνει την Αποθήκη
(`pharmacy_products`).

## Ρύθμιση (adminpanel)
1. **SoftOne ERP φαρμακείων** (`/admin/softone-erp`): νέα σύνδεση = domain (μόνο ο υποτομέας του
   oncloud.gr — ποτέ ελεύθερο URL), χρήστης, κωδικός (κρυπτογραφημένος, δεν επιστρέφεται), appId, REFID,
   εταιρεία/υποκατάστημα ρύθμισης. Μία σύνδεση → πολλά φαρμακεία.
2. **Καρτέλα φαρμακείου → SoftOne ERP**: σύνδεση → «Φόρτωση επιλογών» → εταιρεία/υποκατάστημα/αποθήκη →
   Αποθήκευση (επικύρωση με το ίδιο το ERP + δοκιμαστική είσοδος) → πλήρης πρώτη λήψη στο παρασκήνιο.
   Αλλαγή εταιρείας/αποθήκης ⇒ μηδενίζονται οι συγχρονισμοί (πλήρης λήψη).
3. Αποσύνδεση: τα είδη μένουν με τις τελευταίες τιμές/απόθεμα και ξεκλειδώνουν (`$unset erp_mtrl`).

## Συγχρονισμός (Celery, δρόμος `sync`)
- `softone-erp-sync` κάθε 5′ (λεπτά 2,7,…): είδη με `timestamp=items_last_sync` (+ `stock:true`), μετά
  απόθεμα με `timestamp=stocks_last_sync`.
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
| `stock.available` (≥0) | `stock_qty`· και τα τρία στο `erp_stock` |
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

