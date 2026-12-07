"""Κυπριακά δεδομένα συνταγών (ΓεΣΥ) — ΜΟΝΟ συλλογές `cy_*`, πάντα μέσα από BaseRepository.

- `cy_dispensings`: μία εγγραφή ανά εκτέλεση (DispensingId), με τις γραμμές ενσωματωμένες.
- `cy_patients`: ένας δικαιούχος ανά φαρμακείο, κλειδί = ψευδώνυμο (HMAC ταυτότητας, pepper φαρμακείου).
  Η ΤΑΥΤΟΤΗΤΑ ΔΕΝ αποθηκεύεται· μόνο ονοματεπώνυμο (ο φαρμακοποιός πρέπει να ξέρει ποιος είναι),
  φύλο, ημερομηνία γέννησης, κωδικός ΟΑΥ.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.repositories.base import BaseRepository


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class CyPatientRepository(BaseRepository):
    collection_name = "cy_patients"

    async def upsert(self, pseudo_id: str, patient: dict, seen_at: datetime, *,
                     id_ref: str | None = None) -> None:
        name = f"{patient.get('first_name', '')} {patient.get('last_name', '')}".strip()
        await self.update_one(
            {"pseudo_id": pseudo_id},
            {"$set": {"full_name": name or None, "gender": patient.get("gender"),
                      **({"id_ref": id_ref} if id_ref else {}),
                      "dob": patient.get("dob"), "hio_code": patient.get("hio_code"),
                      "updated_at": _now()},
             "$min": {"first_seen": seen_at},
             "$max": {"last_seen": seen_at},
             # tenant_id + pseudo_id μπαίνουν από το φίλτρο (upsert)
             "$setOnInsert": {"created_at": _now()}},
            upsert=True)


#: Εκτέλεση που ΑΚΥΡΩΘΗΚΕ στην πύλη ΓεΣΥ (εξαφανίστηκε από την πηγή μέσα στις 10 ημέρες) — μένει για
#: ιστορικό, αλλά ΔΕΝ μετράει πουθενά. Το φίλτρο μπαίνει ΕΔΩ, μία φορά, για όλες τις οθόνες.
ACTIVE = {"cancelled": {"$ne": True}}
#: «όλες, και οι ακυρωμένες» — το `None` πιάνει και τις εγγραφές χωρίς το πεδίο
ANY_STATE = {"cancelled": {"$in": [True, False, None]}}


class CyDispensingRepository(BaseRepository):
    """Κάθε ανάγνωση/aggregation εξαιρεί ΑΥΤΟΜΑΤΑ τις ακυρωμένες εκτελέσεις (`ACTIVE`). Για να τις
    δεις κι αυτές: `include_cancelled=True` (μόνο ο συγχρονισμός/η συμφωνία με την πηγή)."""
    collection_name = "cy_dispensings"

    def __init__(self, *, tenant_id: str, include_cancelled: bool = False, **kw) -> None:
        super().__init__(tenant_id=tenant_id, **kw)
        self.include_cancelled = include_cancelled

    def _scope(self, query: dict[str, Any] | None = None) -> dict[str, Any]:
        base = super()._scope(query)
        if self.include_cancelled or "cancelled" in (query or {}):
            return base
        return {**ACTIVE, **base}

    async def aggregate(self, pipeline: list[dict]) -> list[dict]:
        if self.include_cancelled:
            return await super().aggregate(pipeline)
        return await super().aggregate([{"$match": ACTIVE}, *pipeline])

    async def save(self, doc: dict) -> str:
        """Αποθήκευση μιας εκτέλεσης με ΕΚΔΟΣΕΙΣ. Επιστρέφει "new" | "duplicate" | "updated" | "stale".

        Η πύλη ΓεΣΥ μπορεί να ξαναβγάλει την ΙΔΙΑ εκτέλεση (ίδιο DispensingId) με αλλαγμένο περιεχόμενο —
        διόρθωση ή ακύρωση γραμμής (QtyDisp που έπεσε στο 0). Το PharmacyOne Κύπρου το χειρίζεται
        συγκρίνοντας με τις προηγούμενες ποσότητες ανά γραμμή· εδώ: η ΝΕΟΤΕΡΗ έκδοση αντικαθιστά την
        παλιά και η παλιά μένει στο ιστορικό (`history`, τελευταίες 10).
        - ίδιο `content_hash` → "duplicate" (τίποτα δεν αλλάζει)
        - παλαιότερο `dispensed_at` από το αποθηκευμένο → "stale" (δεν γυρνάμε πίσω)
        """
        key = {"dispensing_id": doc["dispensing_id"], **ANY_STATE}    # και ακυρωμένη: ίδιο DispensingId
        cur = await self._coll.find_one(self._scope(key),
                                        {"content_hash": 1, "dispensed_at": 1, "totals": 1, "versions": 1})
        if cur is None:
            try:
                await self.insert_one({**doc, "versions": 1, "imported_at": _now()})
            except Exception as exc:  # noqa: BLE001 — ταυτόχρονο ανέβασμα: το unique index κερδίζει
                if "duplicate key" in str(exc).lower() or "E11000" in str(exc):
                    return "duplicate"
                raise
            return "new"
        if cur.get("content_hash") == doc["content_hash"]:
            return "duplicate"
        old_at, new_at = cur.get("dispensed_at"), doc.get("dispensed_at")
        if old_at and new_at and _aware(new_at) < _aware(old_at):
            return "stale"
        await self.update_one(
            key,
            # ήρθε ξανά από την πηγή → ΔΕΝ είναι ακυρωμένη
            {"$set": {**doc, "corrected_at": _now(), "cancelled": False},
             "$inc": {"versions": 1},
             "$push": {"history": {"$each": [{"at": _now(), "content_hash": cur.get("content_hash"),
                                              "totals": cur.get("totals")}], "$slice": -10}}})
        return "updated"

    async def reconcile_with_source(self, source_ids: set[str], *, since: datetime) -> dict[str, Any]:
        """Συμφωνία με την πηγή για τις εκτελέσεις από `since` (το «ανοιχτό» παράθυρο 10 ημερών).
        Η πύλη ΓεΣΥ δεν στέλνει «ακυρωμένη»: η εκτέλεση απλώς ΕΞΑΦΑΝΙΖΕΤΑΙ. Όσες έχουμε αλλά λείπουν από
        την πηγή → `cancelled` (όχι διαγραφή)· όσες είχαμε ακυρωμένες και ξαναφάνηκαν → πίσω ενεργές.
        ΦΡΕΝΟ: αν λείπει πάνω από το 30% (και >20) του παραθύρου, κάτι πάει στραβά στην πηγή → τίποτα."""
        ours = await self._coll.find(
            self._scope({"dispensed_at": {"$gte": since}, **ANY_STATE}),
            {"dispensing_id": 1, "cancelled": 1}).to_list(None)
        missing = [d["dispensing_id"] for d in ours
                   if str(d["dispensing_id"]) not in source_ids and not d.get("cancelled")]
        back = [d["dispensing_id"] for d in ours if str(d["dispensing_id"]) in source_ids and d.get("cancelled")]
        if len(missing) > 20 and len(missing) > 0.3 * len(ours):
            return {"cancelled": 0, "restored": 0, "skipped": True, "missing": len(missing)}
        now = _now()
        if missing:
            await self._coll.update_many(
                self._scope({"dispensing_id": {"$in": missing}, **ANY_STATE}),
                {"$set": {"cancelled": True, "cancelled_at": now, "cancel_reason": "missing_from_source"}})
        if back:
            await self._coll.update_many(
                self._scope({"dispensing_id": {"$in": back}, **ANY_STATE}),
                {"$set": {"cancelled": False, "restored_at": now}})
        return {"cancelled": len(missing), "restored": len(back), "skipped": False}

    async def overview(self) -> dict[str, Any]:
        """Σύνολα εκτελέσεων. Οι καταστάσεις συνταγών (ανοιχτές/χαμένες) ΔΕΝ υπολογίζονται εδώ —
        έρχονται από τον ΕΝΑ ορισμό στο services/cy/chains.py (βλ. chains.overview)."""
        tot = await self.aggregate([{"$group": {
            "_id": None, "dispensings": {"$sum": 1},
            "prescriptions": {"$addToSet": "$prescription_id"},
            "patients": {"$addToSet": "$patient_ref"},
            "hio": {"$sum": "$totals.hio"}, "beneficiary": {"$sum": "$totals.beneficiary"},
            "pc2": {"$sum": "$totals.pc2"}, "total": {"$sum": "$totals.total"},
            "drugs": {"$sum": {"$cond": [{"$eq": ["$kind", "drug"]}, 1, 0]}},
            "consumables": {"$sum": {"$cond": [{"$eq": ["$kind", "consumable"]}, 1, 0]}},
            "first": {"$min": "$dispensed_at"}, "last": {"$max": "$dispensed_at"},
            "last_import": {"$max": "$imported_at"}}}])
        t = tot[0] if tot else {}
        not_disp = await self.aggregate([
            {"$unwind": "$lines"}, {"$match": {"lines.qty_disp": 0}}, {"$count": "n"}])
        return {
            "dispensings": t.get("dispensings", 0), "drugs": t.get("drugs", 0),
            "consumables": t.get("consumables", 0),
            "prescriptions": len(t.get("prescriptions") or []),
            "patients": len(t.get("patients") or []),
            "lines_not_dispensed": not_disp[0]["n"] if not_disp else 0,
            "amounts": {k: t.get(k, 0) for k in ("hio", "beneficiary", "pc2", "total")},
            "first": t.get("first"), "last": t.get("last"), "last_import": t.get("last_import"),
        }


class CyLoanRepository(BaseRepository):
    """Προχορηγήσεις (δανεικά) Κύπρου: σκευάσματα που δόθηκαν ΠΡΙΝ από την εκτέλεση ΓεΣΥ.
    Ξεχωριστή συλλογή από την ελληνική (`advance_dispensings`), που στηρίζεται σε ΕΟΦ/ΗΔΥΚΑ."""
    collection_name = "cy_loans"


class CySettlementRepository(BaseRepository):
    """«Εκκαθάριση ΟΑΥ»: μία εγγραφή ανά φαρμακείο και μήνα πληρωμής («2026-10») — από τα αρχεία που
    λαμβάνει ο φαρμακοποιός (services/cy/settlement.py). Χωρίς ονόματα/ταυτότητες: αριθμοί εκτέλεσης + ποσά."""
    collection_name = "cy_settlements"


class CyPortalRequestRepository(BaseRepository):
    """Αιτήσεις εγγραφής στην πύλη από το QR του πάγκου (Κύπρος, 26/11/2026). Ο πελάτης τη στέλνει μόνος του·
    λογαριασμός ανοίγει ΜΟΝΟ όταν ο φαρμακοποιός την εγκρίνει (βλέπει την ταυτότητα στον πάγκο). Μετά την
    απόφαση τα στοιχεία ταυτότητας σβήνονται· οι εκκρεμείς λήγουν μόνες τους (TTL `expires_at`)."""
    collection_name = "cy_portal_requests"


async def find_all(repo: BaseRepository, query: dict, *, sort: list[tuple[str, int]] | None = None) -> list[dict]:
    """Συντόμευση για το `BaseRepository.find_all` (ο ΕΝΑΣ ορισμός: όλα, χωρίς όριο σελίδας)."""
    return await repo.find_all(query, sort=sort)
