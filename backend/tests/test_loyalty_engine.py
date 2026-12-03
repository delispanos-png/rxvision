"""Μηχανή κανόνων πιστότητας (Loyalty v3 Φάση 2). Καθαρή λογική — χωρίς βάση."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.services import loyalty_engine as le
from app.services.loyalty_engine import Line

NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
CFG = {"rx_earning_enabled": False, "stacking_policy": "stack_all"}


def offer(**kw):
    base = {"_id": kw.pop("_id", "o1"), "name": "Προσφορά", "status": "active", "type": "monetary_discount",
            "award": {"type": "percentage", "value": 4, "applied_on": "whole"}, "conditions": {},
            "limits": {}, "excluded": [], "sort_order": 0}
    base.update(kw)
    return base


BASKET = [
    Line(0, "5200000000001", 1, 1000, "para", "Πρόσωπο", "Vichy"),
    Line(1, "5200000000002", 2, 600, "otc", "Συμπληρώματα", "Solgar"),
    Line(2, "2800000000003", 1, 300, "rx", None, None),
]


def test_cosmetics_cashback_4pct_whole_purchase_excludes_rx():
    r = le.evaluate_purchase([offer()], BASKET, cfg=CFG, history={}, now=NOW)
    assert r["total_cents"] == 64                                  # 4% × (1000+600), όχι το φάρμακο
    assert {s["idx"] for s in r["awards"][0].lines} == {0, 1}


def test_rx_counts_only_when_pharmacist_and_offer_allow():
    o = offer(conditions={"include_rx": True})
    assert le.evaluate_purchase([o], BASKET, cfg=CFG, history={}, now=NOW)["total_cents"] == 64
    on = {**CFG, "rx_earning_enabled": True}
    assert le.evaluate_purchase([offer()], BASKET, cfg=on, history={}, now=NOW)["total_cents"] == 64
    assert le.evaluate_purchase([o], BASKET, cfg=on, history={}, now=NOW)["total_cents"] == 76   # 4%×1900


def test_products_discount_targets_category_and_excludes_brand():
    o = offer(type="products_discount", award={"type": "percentage", "value": 10},
              conditions={"product_rules": [{"field": "category", "values": ["πρόσωπο", "Συμπληρώματα"]}]},
              excluded=[{"field": "brand", "values": ["Solgar"]}])
    r = le.evaluate_purchase([o], BASKET, cfg=CFG, history={}, now=NOW)
    assert r["total_cents"] == 100 and [s["idx"] for s in r["awards"][0].lines] == [0]


def test_caps_max_per_transaction_and_contact_period():
    o = offer(award={"type": "percentage", "value": 50},
              limits={"max_per_transaction_cents": 500, "contact_cap": {"period": "month", "cents": 700}})
    hist = {"o1": [{"cents": 300, "at": NOW - timedelta(days=2)}, {"cents": 999, "at": NOW - timedelta(days=60)}]}
    r = le.evaluate_purchase([o], BASKET, cfg=CFG, history=hist, now=NOW)
    assert r["total_cents"] == 400                                 # 800 → 500 (συναλλαγή) → 400 (απομένουν μήνα)
    assert sum(s["cents"] for s in r["awards"][0].lines) == 400    # η κατανομή ακολουθεί το κόψιμο
    hist_full = {"o1": [{"cents": 700, "at": NOW - timedelta(days=1)}]}
    r2 = le.evaluate_purchase([o], BASKET, cfg=CFG, history=hist_full, now=NOW)
    assert r2["total_cents"] == 0 and r2["skipped"][0]["reason"] == "contact_cap"


def test_times_per_contact_and_validity():
    o = offer(limits={"times_per_contact": 1})
    assert le.evaluate_purchase([o], BASKET, cfg=CFG, history={"o1": [{"cents": 5, "at": NOW}]},
                                now=NOW)["skipped"][0]["reason"] == "times_per_contact"
    late = offer(valid_from=NOW + timedelta(days=1))
    assert le.evaluate_purchase([late], BASKET, cfg=CFG, history={}, now=NOW)["skipped"][0]["reason"] == "not_started"
    assert le.evaluate_purchase([offer(status="inactive")], BASKET, cfg=CFG, history={},
                                now=NOW)["total_cents"] == 0


def test_stacking_policies():
    a = offer(_id="a", award={"type": "percentage", "value": 4}, sort_order=2)
    b = offer(_id="b", award={"type": "amount", "value": 200}, sort_order=1)
    assert le.evaluate_purchase([a, b], BASKET, cfg=CFG, history={}, now=NOW)["total_cents"] == 264
    best = le.evaluate_purchase([a, b], BASKET, cfg={**CFG, "stacking_policy": "best_only"}, history={}, now=NOW)
    assert best["total_cents"] == 200
    prio = le.evaluate_purchase([a, b], BASKET, cfg={**CFG, "stacking_policy": "priority"}, history={}, now=NOW)
    assert [x.offer_id for x in prio["awards"]] == ["b"]


def test_returns_and_amount_per_quantity_and_min_purchase():
    ret = [Line(0, "5200000000001", -1, -1000, "para", "Πρόσωπο")]
    assert le.evaluate_purchase([offer()], ret, cfg=CFG, history={}, now=NOW)["total_cents"] == 0
    perq = offer(award={"type": "amount_per_quantity", "value": 25})
    assert le.evaluate_purchase([perq], BASKET, cfg=CFG, history={}, now=NOW)["total_cents"] == 75   # 3 τεμάχια μη-rx
    mn = offer(conditions={"min_purchase_cents": 5000})
    assert le.evaluate_purchase([mn], BASKET, cfg=CFG, history={}, now=NOW)["skipped"][0]["reason"] == "min_purchase"


def test_member_events_once_by_default():
    su = offer(_id="su", type="sign_up", award={"type": "amount", "value": 500})
    assert le.evaluate_member_event([su], "sign_up", history={}, now=NOW)["total_cents"] == 500
    again = le.evaluate_member_event([su], "sign_up", history={"su": [{"cents": 500, "at": NOW}]}, now=NOW)
    assert again["total_cents"] == 0
    assert le.evaluate_member_event([su], "referral", history={}, now=NOW)["total_cents"] == 0


def test_expiry():
    assert le.expires_at(offer(redemption={"expiry_months": 12}), NOW) == NOW + timedelta(days=360)
    assert le.expires_at(offer(), NOW) is None
