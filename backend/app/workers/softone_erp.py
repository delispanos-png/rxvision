"""Ελληνικά φαρμακεία ↔ SoftOne ERP: είδη + απόθεμα (λογική: services/softone_erp.py).
Δρόμος `sync` (εξωτερικό API, αργό — κανείς δεν περιμένει μπροστά στην οθόνη)."""

from __future__ import annotations

from app.workers.celery_app import celery_app
from app.workers.ingestion import _run_async


@celery_app.task(name="app.workers.softone_erp.sync_all", soft_time_limit=1500, time_limit=1620)
def sync_all(nightly: bool = False) -> dict:
    """Κάθε 5′ (ό,τι άλλαξε) · `nightly`: και πλήρες απόθεμα (διαγραμμένα παραστατικά)."""
    async def _run() -> dict:
        from app.services import softone_erp
        return await softone_erp.sync_all(nightly=nightly)
    return _run_async(_run())


@celery_app.task(name="app.workers.softone_erp.sync_one", soft_time_limit=3000, time_limit=3300)
def sync_one(tenant_id: str, full: bool = False) -> dict:
    """«Συγχρονισμός τώρα» από το adminpanel (`full`: όλα τα είδη και όλο το απόθεμα ξανά)."""
    async def _run() -> dict:
        from app.services import softone_erp
        try:
            return await softone_erp.sync_tenant(tenant_id, full=full, full_stock=full)
        except softone_erp.ErpError as exc:
            return {"ok": False, "error": exc.code}
    return _run_async(_run())
