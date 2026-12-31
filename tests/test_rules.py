"""Expected amounts were worked out by hand from the policy documents."""

import re
from datetime import date

import pytest

from app import rules
from app.db import load_order
from app.grounding import numbers


@pytest.mark.parametrize("order_id, reason, outcome, rupees", [
    ("ORD-1001", "no_longer_wanted", "allow", 2499.00),  # day 12, no fee
    ("ORD-1002", "no_longer_wanted", "allow", 4499.10),  # day 20, 4999 - 10%
    ("ORD-1003", "no_longer_wanted", "deny", 0),  # day 41 of 30
    ("ORD-1004", "no_longer_wanted", "allow", 12499.00),  # Enterprise: day 40 of 60, no fee
    ("ORD-1005", "no_longer_wanted", "deny", 0),  # addendum: day 23 of 15
    ("ORD-1006", "no_longer_wanted", "allow", 2519.10),  # ordered before the addendum: day 27 of 30
    ("ORD-1007", "no_longer_wanted", "allow", 8099.10),  # last day of the 15-day window, fee applies
    ("ORD-1008", "no_longer_wanted", "allow", 3149.10),  # Ladakh: day 21 of 15 + 10
    ("ORD-1009", "no_longer_wanted", "allow", 3869.10),  # Andaman: day 37 of 30 + 10
    ("ORD-1010", "defective", "allow", 1998.00),  # day 77 of 180, item 1899 + shipping 99
    ("ORD-1010", "no_longer_wanted", "deny", 0),
    ("ORD-1011", "no_longer_wanted", "deny", 0),  # final sale
    ("ORD-1011", "defective", "allow", 3098.00),  # final sale, but defective wins
    ("ORD-1012", "defective", "deny", 0),  # day 225: repair only
    ("ORD-1013", "late_shipping_fee", "allow", 149.00),  # 6 days late: shipping fee only
    ("ORD-1013", "no_longer_wanted", "allow", 1448.00),  # late return also gets the shipping fee back
    ("ORD-1014", "late_shipping_fee", "deny", 0),  # 1 day behind is not late
    ("ORD-1015", "no_longer_wanted", "allow", 7499.00),  # Enterprise beats the addendum
    ("ORD-1016", "no_longer_wanted", "allow", 10598.00),  # still in the warehouse: shipping fee back
    ("ORD-1017", "no_longer_wanted", "allow", 1799.00),  # already shipped: item price only
    ("ORD-1018", "no_longer_wanted", "allow", 2528.00),  # late and on its way: cancel, everything back
    ("ORD-1018", "late_shipping_fee", "allow", 129.00),  # late, but the customer still wants it
    ("ORD-1017", "late_shipping_fee", "deny", 0),  # on its way and not late
    ("ORD-1017", "defective", "deny", 0),  # cannot be defective before it arrives
    ("ORD-1001", "accidental_damage", "deny", 0),  # Warranty §4, although the return window is open
    ("ORD-1019", "no_longer_wanted", "review", 84990.00),  # above 50,000
    ("ORD-1020", "no_longer_wanted", "review", 0),  # fraud hold
    ("ORD-1021", "no_longer_wanted", "review", 1199.00),  # 3 refunds in 90 days
    ("ORD-1025", "defective", "deny", 0),  # already refunded
    ("ORD-1028", "no_longer_wanted", "deny", 0),
    ("ORD-1029", "no_longer_wanted", "deny", 0),
    ("ORD-1030", "no_longer_wanted", "deny", 0),
])
def test_decision(db, order_id, reason, outcome, rupees):
    decision = rules.decide(load_order(db, order_id), reason)
    assert (decision.outcome, decision.refund / 100) == (outcome, rupees)
    for cite in re.findall(r"\[(.+?)\]", " ".join(decision.because)):
        assert db.execute("SELECT 1 FROM sections WHERE cite = ?", [cite]).fetchone(), cite


@pytest.mark.parametrize("order_id, reason, today, outcome, rupees", [
    ("ORD-1001", "no_longer_wanted", date(2027, 1, 2), "allow", 2499.00),  # day 14, last day without a fee
    ("ORD-1001", "no_longer_wanted", date(2027, 1, 3), "allow", 2249.10),  # day 15
    ("ORD-1001", "no_longer_wanted", date(2027, 1, 18), "allow", 2249.10),  # day 30 of 30
    ("ORD-1001", "no_longer_wanted", date(2027, 1, 19), "deny", 0),
    ("ORD-1005", "no_longer_wanted", date(2026, 12, 23), "allow", 6299.10),  # addendum: day 15 of 15
    ("ORD-1005", "no_longer_wanted", date(2026, 12, 24), "deny", 0),
    ("ORD-1008", "no_longer_wanted", date(2027, 1, 4), "allow", 3149.10),  # Ladakh: day 25 of 15 + 10
    ("ORD-1008", "no_longer_wanted", date(2027, 1, 5), "deny", 0),
    ("ORD-1004", "no_longer_wanted", date(2027, 1, 20), "allow", 12499.00),  # Enterprise: day 60 of 60
    ("ORD-1004", "no_longer_wanted", date(2027, 1, 21), "deny", 0),
    ("ORD-1010", "defective", date(2027, 4, 13), "allow", 1998.00),  # warranty: day 180 of 180
    ("ORD-1010", "defective", date(2027, 4, 14), "deny", 0),
    ("ORD-1017", "late_shipping_fee", date(2027, 1, 4), "deny", 0),  # 2 days behind is not late
    ("ORD-1017", "late_shipping_fee", date(2027, 1, 5), "allow", 99.00),  # 3 days is late
])
def test_last_day_and_the_day_after(db, order_id, reason, today, outcome, rupees):
    decision = rules.decide(load_order(db, order_id), reason, today)
    assert (decision.outcome, decision.refund / 100) == (outcome, rupees)


def test_a_late_fee_refund_does_not_stop_the_shipment(db):
    order = load_order(db, "ORD-1018")
    assert rules.decide(order, "no_longer_wanted").cancels_shipment
    assert not rules.decide(order, "late_shipping_fee").cancels_shipment


@pytest.mark.parametrize("order_id, reason, breakdown", [
    ("ORD-1001", "no_longer_wanted", "₹2,499.00: ₹2,499.00 for the item"),
    ("ORD-1002", "no_longer_wanted", "₹4,499.10: ₹4,999.00 for the item, minus the ₹499.90 restocking fee"),
    ("ORD-1018", "no_longer_wanted", "₹2,528.00: ₹2,399.00 for the item, plus the ₹129.00 shipping fee"),
    ("ORD-1013", "late_shipping_fee", "₹149.00: the ₹149.00 shipping fee"),
])
def test_breakdown_names_every_amount(db, order_id, reason, breakdown):
    assert rules.decide(load_order(db, order_id), reason).breakdown == breakdown


@pytest.mark.parametrize("change, outcome", [
    ({"price": 50_000_00}, "allow"), ({"price": 50_000_01}, "review"),
    ({"recent_refunds": 2}, "allow"), ({"recent_refunds": 3}, "review"),
])
def test_review_limits(db, change, outcome):
    order = load_order(db, "ORD-1001").model_copy(update=change)
    assert rules.decide(order, "no_longer_wanted").outcome == outcome


@pytest.mark.parametrize("cite, values", [
    ("Refund Policy §1", [rules.RETURN_DAYS]),
    ("Refund Policy §3", [rules.FEE_PERCENT, rules.FEE_AFTER_DAYS]),
    ("Refund Addendum §1", [rules.ELECTRONICS_DAYS]),
    ("Account Tier Rules §1", [rules.ENTERPRISE_DAYS]),
    ("Regional Exceptions §2", [rules.REMOTE_EXTRA_DAYS]),
    ("Shipping and SLA §2", [rules.LATE_AFTER_DAYS]),
    ("Warranty §1", [rules.WARRANTY_DAYS]),
    ("Fraud Escalation §2", [rules.REVIEW_ABOVE / 100]),
    ("Fraud Escalation §3", [rules.REVIEW_REFUNDS, rules.REVIEW_REFUND_DAYS]),
])
def test_code_and_documents_agree(db, cite, values):
    body = db.execute("SELECT body FROM sections WHERE cite = ?", [cite]).fetchone()["body"]
    assert set(values) <= {value for value, unit in numbers(body)}


def test_addendum_date_and_remote_regions_match_the_documents(db):
    bodies = dict(db.execute("SELECT cite, body FROM sections").fetchall())
    assert f"on or after {rules.ELECTRONICS_FROM.day} {rules.ELECTRONICS_FROM:%B %Y}" in bodies["Refund Addendum §1"]
    assert all(region in bodies["Regional Exceptions §1"] for region in rules.REMOTE_REGIONS)
