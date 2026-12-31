"""Refund rules. Pure functions: no database, no network, no model."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, PlainSerializer

TODAY = date(2026, 12, 31)  # fixed, so the demo orders and the evals never go out of date

# Each number comes from a policy section. tests/test_rules.py checks that the two agree.
RETURN_DAYS = 30
ELECTRONICS_DAYS = 15
ELECTRONICS_FROM = date(2026, 12, 1)
ENTERPRISE_DAYS = 60
REMOTE_REGIONS = {"Ladakh", "Lakshadweep", "Andaman and Nicobar Islands"}
REMOTE_EXTRA_DAYS = 10
FEE_AFTER_DAYS = 14
FEE_PERCENT = 10
LATE_AFTER_DAYS = 2
WARRANTY_DAYS = 180
REVIEW_ABOVE = 50_000_00  # paise
REVIEW_REFUNDS = 3
REVIEW_REFUND_DAYS = 90


def rupees(paise: int) -> str:
    return f"₹{paise / 100:,.2f}"


Money = Annotated[int, PlainSerializer(rupees, when_used="json")]  # paise in code, rupees in JSON
Reason = Literal["no_longer_wanted", "defective", "accidental_damage", "late_shipping_fee"]


class Order(BaseModel):
    id: str
    customer: str
    tier: Literal["standard", "enterprise"]
    region: str
    fraud_hold: bool
    recent_refunds: int
    item: str
    category: str
    final_sale: bool
    price: Money
    shipping: Money
    ordered_on: date
    status: Literal["processing", "in_transit", "delivered", "cancelled"]
    promised_on: date
    delivered_on: date | None
    refunded: Money | None
    refunded_on: date | None
    customer_notes: str


class Decision(BaseModel):
    outcome: Literal["allow", "deny", "review"]
    because: list[str]
    breakdown: str = ""
    refund: Money = 0
    item_refund: Money = 0
    restocking_fee: Money = 0
    shipping_refund: Money = 0
    cancels_shipment: bool = False


def deny(*because: str) -> Decision:
    return Decision(outcome="deny", because=list(because))


def return_window(order: Order) -> tuple[int, list[str]]:
    if order.tier == "enterprise":
        days = ENTERPRISE_DAYS
        because = [f"Enterprise accounts have {days} days to return an item, not {RETURN_DAYS} [Account Tier Rules §1]"]
    elif order.category == "electronics" and order.ordered_on >= ELECTRONICS_FROM:
        days = ELECTRONICS_DAYS
        because = [f"Electronics ordered on or after {ELECTRONICS_FROM.day} {ELECTRONICS_FROM:%B %Y} have {days} days to return, "
                   f"which replaces the older {RETURN_DAYS} days [Refund Addendum §1]"]
    else:
        days = RETURN_DAYS
        because = [f"An item can be returned within {days} days of delivery [Refund Policy §1]"]
    if order.region in REMOTE_REGIONS:
        days += REMOTE_EXTRA_DAYS
        because.append(f"{order.region} is a remote region and gets {REMOTE_EXTRA_DAYS} extra days "
                       "[Regional Exceptions §2]")
    return days, because


def decide(order: Order, reason: Reason, today: date = TODAY) -> Decision:
    """Apply the policies to one order. `because` lists the rules used, each with its source."""
    if order.refunded:
        return deny(f"{order.id} was already refunded {rupees(order.refunded)} on {order.refunded_on}, "
                    "and an order is refunded once [Refund Processing §3]")
    if order.fraud_hold:
        return Decision(outcome="review",
                        because=["The account has a fraud hold, so the risk team decides [Fraud Escalation §1]"])
    if reason == "accidental_damage":
        return deny("Accidental damage, misuse and repairs by an outside shop are not covered [Warranty §4]")

    because = []
    goods, fee = order.price, 0
    days_late = ((order.delivered_on or today) - order.promised_on).days
    late = days_late > LATE_AFTER_DAYS
    shipping = order.shipping if late else 0

    if reason == "late_shipping_fee":
        if not late:
            return deny(f"It was promised for {order.promised_on}. An order is late only when it is more than "
                        f"{LATE_AFTER_DAYS} days behind [Shipping and SLA §2]")
        if not order.shipping:
            return deny("Late delivery refunds the shipping fee, and none was paid [Shipping and SLA §3]")
        goods = 0
    elif order.delivered_on is None:
        if reason == "defective":
            return deny("The order is not delivered yet, so no defect can be reported. "
                        "It can be cancelled [Cancellation Policy §1]")
        because.append("The order is not delivered, so it can be cancelled for the full item price "
                       "with no restocking fee [Cancellation Policy §2]")
        if order.status == "processing":
            shipping = order.shipping
            because.append("It has not left the warehouse, so the shipping fee is refunded too [Cancellation Policy §2]")
        elif not late:
            because.append("It has left the warehouse, so the shipping fee is not refunded [Cancellation Policy §2]")
    else:
        days = (today - order.delivered_on).days
        if reason == "defective":
            if days > WARRANTY_DAYS:
                return deny(f"Reported {days} days after delivery. After {WARRANTY_DAYS} days a defective item "
                            "is repaired, not refunded [Warranty §3]")
            shipping = order.shipping
            because.append(f"Reported {days} days after delivery, inside the {WARRANTY_DAYS} days "
                           "for defective items [Warranty §1]")
            because.append("A defective item has no restocking fee and its shipping fee is refunded, "
                           "even on final sale [Warranty §2]")
        else:
            if order.final_sale:
                return deny("Final sale items cannot be returned or refunded [Refund Policy §5]")
            window, because = return_window(order)
            if days > window:
                return deny(*because, f"It was delivered {days} days ago, so the {window}-day window is closed")
            because.append(f"It was delivered {days} days ago, so the {window}-day window is open")
            if order.tier == "enterprise":
                because.append("Enterprise accounts pay no restocking fee [Account Tier Rules §2], "
                               "which overrides [Refund Policy §3]")
            elif days > FEE_AFTER_DAYS:
                fee = order.price * FEE_PERCENT // 100
                because.append(f"More than {FEE_AFTER_DAYS} days have passed since delivery, so a {FEE_PERCENT}% "
                               "restocking fee applies [Refund Policy §3]")

    if late and shipping:
        because.append(f"It is {days_late} days late, so the shipping fee is refunded [Shipping and SLA §3]")

    refund = goods - fee + shipping
    outcome = "allow"
    if refund > REVIEW_ABOVE:
        outcome = "review"
        because.append(f"The refund is above {rupees(REVIEW_ABOVE)}, so a person decides [Fraud Escalation §2]")
    if order.recent_refunds >= REVIEW_REFUNDS:
        outcome = "review"
        because.append(f"The account had {order.recent_refunds} refunds in the last {REVIEW_REFUND_DAYS} days, "
                       "so a person decides [Fraud Escalation §3]")
    parts = [f"{rupees(goods)} for the item"] if goods else []
    if fee:
        parts.append(f"minus the {rupees(fee)} restocking fee")
    if shipping:
        parts.append(f"{'plus ' if goods else ''}the {rupees(shipping)} shipping fee")
    if len(parts) == 1:
        breakdown = f"{rupees(refund)}, the {'full item price' if goods else 'shipping fee'}"
    else:
        breakdown = f"{rupees(refund)}: {', '.join(parts)}"
    return Decision(outcome=outcome, because=because, breakdown=breakdown,
                    refund=refund, item_refund=goods, restocking_fee=fee, shipping_refund=shipping,
                    cancels_shipment=bool(goods) and order.status in ("processing", "in_transit"))
