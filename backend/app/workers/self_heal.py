"""Αυτοδιόρθωση πλατφόρμας — κάθε 5′ (λογική: services/self_heal.py).

Δρόμος «fast» (όπως ο ops_health): ένας φύλακας δεν περιμένει πίσω από συγχρονισμούς ή νυχτερινές
δουλειές — αν κολλήσει η ουρά maintenance, ακριβώς τότε πρέπει να βλέπει."""

from __future__ import annotations

from app.workers.celery_app import celery_app
from app.workers.ingestion import _fresh_db, _run_async


@celery_app.task(name="app.workers.self_heal.run", soft_time_limit=120, time_limit=150)
def run() -> dict:
    async def _run() -> dict:
        from app.services import self_heal
        client, db = _fresh_db()
        try:
            return await self_heal.run(db, db.client.admin)
        finally:
            client.close()

    return _run_async(_run())
