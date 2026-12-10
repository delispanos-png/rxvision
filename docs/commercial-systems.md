# Εμπορικό πρόγραμμα φαρμακείου & Ελεύθερες πωλήσεις — τεχνική εικόνα (10/12/2026)

## Τι είναι
Κάθε ελληνικό φαρμακείο έχει **ένα** εμπορικό πρόγραμμα (SoftOne/PharmacyOne, Ιλύδα, CSA, Άλλο). Το ορίζει ο
admin. **Όλα συνδέονται μέσω Partner API**· το SoftOne έχει επιπλέον γέφυρα (docs/softone-erp.md). ADR-2026-12-10-b.

## Κομμάτια
| Τι | Πού |
|---|---|
| Κατάλογος + επιλογή ανά φαρμακείο + είδη μέσω API | `services/commercial_systems.py` (`commercial_systems`, `tenants.commercial_system`) |
| Εγγραφή πωλήσεων (API + SoftOne) | `services/pos_sales.py` → `pos_sales` |
| Ανάγνωση πωλήσεων | `repositories/pos_sales.py` (BaseRepository) |
| Adminpanel | `/admin/commercial-systems` (κατάλογος) · καρτέλα φαρμακείου → `CommercialSystemBox` (+ `SoftOneErpBox` για SoftOne) |
| Φαρμακοποιός | Ρυθμίσεις → `/settings/commercial-system` (κλειδί) · `/free-sales` (μενού: Διαχείριση φαρμακείου) |
| Partner API 1.3.0 | `POST /v1/items` (`items:write`) · `POST /v1/sales` (αντικατάσταση/`cancelled`) · `POST /v1/stock/movements` (κλείδωμα) |

## Κανόνες
- **Κυριότητα:** `erp_mtrl` (int) = γέφυρα SoftOne · `erp_source` (str) = πρόγραμμα API. `is_erp()` → κλείδωμα
  `ERP_OWNED` (όνομα, τιμές, ΦΠΑ, απόθεμα, ενεργό, barcodes) σε upsert/flags/delete/apply_stock/catalog_sync.
- **`/v1/items`:** 409 `no_api_system` (κανένα πρόγραμμα) ή `bridge_managed` (SoftOne με γέφυρα). Ταίριασμα
  `(erp_source, erp_ref)` → barcode· barcode άλλου ιδιοκτήτη = `owned_elsewhere`. Ποτέ διαγραφή (`active:false`).
- **Αλλαγή προγράμματος:** τα είδη του παλιού (API) ξεκλειδώνουν (`$unset erp_source/erp_ref`). Από SoftOne με
  ενεργή γέφυρα → 409 `softone_linked` (πρώτα αποσύνδεση). Η σύνδεση γέφυρας ορίζει αυτόματα «softone».
- **Μενού:** `tenants.modules.free_sales="enabled"` όσο υπάρχει πρόγραμμα (φαίνεται μετά το επόμενο refresh token).
  Τα endpoints ελέγχουν απευθείας το πρόγραμμα (`free_sales_access`), όχι το module.
- **Χρέωση:** `free_sales` = `free` (SoftOne) | `charged` (λοιπά) — σήμερα ΜΟΝΟ σημαία· όταν φτιαχτεί ο μηχανισμός,
  εκεί κρίνεται η πρόσβαση.

## SoftOne `get_sales`
Προδιαγραφή για τον διαχειριστή του ERP: docs/softone-get-sales-spec.md. Στη γέφυρα: μετά τα είδη/απόθεμα,
`_sales_safe` (σφάλμα δεν ρίχνει ποτέ τον υπόλοιπο συγχρονισμό — π.χ. ERP χωρίς `get_sales` ακόμη).
Ιστορικό ανά μήνα **από την αρχή του παραθύρου δεδομένων ΗΔΥΚΑ του φαρμακείου** (`pos_sales.window_start` = `data_retention.tenant_cutoff` — ίδια περίοδος με τις συνταγές· παλαιότερες πωλήσεις → `out_of_window`/API `before_data_window`, και σβήνονται στο `purge_old` μαζί με τις συνταγές) (3/κύκλο, πρόοδος `sales_backfill_next`, `timestamp` = `server_time` της αρχής)· μετά
`timestamp`· νύχτα: 7 ημέρες με `from_date/to_date`, ό,τι λείπει → `cancelled` + `deleted_in_erp`.
