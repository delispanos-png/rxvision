"""Ελεύθερες πωλήσεις του φαρμακείου (`pos_sales`) — ανάγνωση για την οθόνη «Ελεύθερες πωλήσεις».

Οι εγγραφές γίνονται ΜΟΝΟ από `services/pos_sales.upsert` (Partner API + γέφυρα SoftOne).
Ακυρωμένες πωλήσεις (`cancelled`) δεν μετρούν σε κανένα σύνολο.
"""

from __future__ import annotations

from datetime import datetime

from app.repositories.base import BaseRepository

TZ = "Europe/Athens"


class PosSalesRepository(BaseRepository):
    collection_name = "pos_sales"

    @staticmethod
    def _range(date_from: datetime | None, date_to: datetime | None) -> dict:
        q: dict = {}
        if date_from or date_to:
            q["sold_at"] = {**({"$gte": date_from} if date_from else {}), **({"$lt": date_to} if date_to else {})}
        return q

    async def page(self, *, date_from: datetime | None, date_to: datetime | None, kind: str | None,
                   q: str | None, page: int, size: int) -> dict:
        query: dict = self._range(date_from, date_to)
        if kind:
            query["lines.kind"] = kind
        if q:
            s = q.strip()
            query["$or"] = [{"lines.barcode": s}, {"external_id": s}, {"doc_no": s}]
        total = await self.count(query)
        items = await self.find(query, sort=[("sold_at", -1)], skip=(page - 1) * size, limit=size)
        for d in items:
            d.pop("fingerprint", None)
            d.pop("api_key_id", None)
        return {"items": items, "total": total, "page": page, "size": size}

    async def summary(self, *, date_from: datetime | None, date_to: datetime | None) -> dict:
        match = {**self._range(date_from, date_to), "cancelled": {"$ne": True}}
        head = await self.aggregate([
            {"$match": match},
            {"$group": {"_id": None, "sales": {"$sum": 1}, "cents": {"$sum": "$total_cents"},
                        "returns": {"$sum": {"$cond": [{"$lt": ["$total_cents", 0]}, 1, 0]}}}}])
        by_kind = await self.aggregate([
            {"$match": match}, {"$unwind": "$lines"},
            {"$group": {"_id": "$lines.kind", "cents": {"$sum": "$lines.line_total_cents"},
                        "units": {"$sum": "$lines.quantity"}}},
            {"$sort": {"cents": -1}}])
        by_day = await self.aggregate([
            {"$match": match},
            {"$group": {"_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$sold_at", "timezone": TZ}},
                        "sales": {"$sum": 1}, "cents": {"$sum": "$total_cents"}}},
            {"$sort": {"_id": 1}}])
        by_hour = await self.aggregate([
            {"$match": match},
            {"$group": {"_id": {"$hour": {"date": "$sold_at", "timezone": TZ}},
                        "sales": {"$sum": 1}, "cents": {"$sum": "$total_cents"}}},
            {"$sort": {"_id": 1}}])
        top = await self.aggregate([
            {"$match": match}, {"$unwind": "$lines"}, {"$match": {"lines.kind": {"$ne": "rx"}}},
            {"$group": {"_id": "$lines.barcode", "cents": {"$sum": "$lines.line_total_cents"},
                        "units": {"$sum": "$lines.quantity"}}},
            {"$sort": {"cents": -1}}, {"$limit": 20}])
        h = head[0] if head else {}
        return {"sales": h.get("sales", 0), "cents": h.get("cents", 0), "returns": h.get("returns", 0),
                "by_kind": [{"kind": r["_id"] or "otc", "cents": r["cents"], "units": r["units"]} for r in by_kind],
                "by_day": [{"day": r["_id"], "sales": r["sales"], "cents": r["cents"]} for r in by_day],
                "by_hour": [{"hour": r["_id"], "sales": r["sales"], "cents": r["cents"]} for r in by_hour],
                "top": [{"barcode": r["_id"], "cents": r["cents"], "units": r["units"]} for r in top]}
