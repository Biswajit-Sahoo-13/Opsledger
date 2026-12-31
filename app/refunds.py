"""Approvals and money. The model can only request a refund. `approve` runs when a person clicks."""

import time
from uuid import uuid4

from app import rules
from app.db import escalate, load_order, save_message
from app.trace import timed

ATTEMPTS = 3
BACKOFF = 0.5  # seconds, doubled after each failed attempt

# Chaos Mode breaks the payment call for two orders: how many attempts fail, and the error.
CHAOS = {"ORD-5030": (2, "503 Service Unavailable"), "ORD-5040": (ATTEMPTS, "Timed out")}


class BackendError(Exception):
    """A shipping or payment call that failed and may be tried again."""


def request(db, order_id, reason, customer_words):
    """If the rules allow the refund, open a pop-up for it. It replaces an older pop-up for the same order."""
    decision = rules.decide(load_order(db, order_id), reason)
    if decision.outcome == "allow":
        with db:
            expire(db, order_id)
            db.execute("INSERT INTO actions (id, order_id, reason, customer_words, amount) VALUES (?, ?, ?, ?, ?)",
                       [uuid4().hex, order_id, reason, customer_words, decision.refund])
    return decision


def expire(db, order_id="%"):
    """Close open pop-ups, for one order or for all of them. The caller commits."""
    db.execute("UPDATE actions SET status = 'expired' WHERE status = 'pending' AND order_id LIKE ?", [order_id])


def pending(db):
    """Refunds waiting for a click, with everything the pop-up shows."""
    waiting = []
    for action in db.execute("SELECT * FROM actions WHERE status = 'pending' ORDER BY rowid").fetchall():
        order = load_order(db, action["order_id"])
        waiting.append({"id": action["id"], "reason": action["reason"], "customer_words": action["customer_words"],
                        "order": order, "decision": rules.decide(order, action["reason"])})
    return waiting


def reject(db, action_id):
    with db:  # one statement, so an approval cannot slip in between
        for action in db.execute("UPDATE actions SET status = 'rejected' WHERE id = ? AND status = 'pending' "
                                 "RETURNING *", [action_id]).fetchall():
            close(db, action, "rejected", f"You declined the refund for {action['order_id']}. Nothing was changed.")


def approve(db, action_id, chaos=False):
    """Run an approved refund once, however many times this is called."""
    with db:  # one statement, so only one click can start the action
        started = db.execute(
            "UPDATE actions SET status = 'running', "
            "shipment_was = (SELECT status FROM shipments WHERE order_id = actions.order_id) "
            "WHERE id = ? AND status = 'pending' AND NOT EXISTS "
            "(SELECT 1 FROM actions other WHERE other.order_id = actions.order_id AND other.status = 'running') "
            "RETURNING *", [action_id]).fetchall()
    if not started:
        with db:
            db.execute("UPDATE actions SET repeats = repeats + 1 WHERE id = ? AND status = 'running'", [action_id])
        return

    [action] = started
    decision = rules.decide(load_order(db, action["order_id"]), action["reason"])
    if decision.outcome != "allow" or decision.refund != action["amount"]:
        close(db, action, "expired", f"{action['order_id']} changed after the pop-up opened. Nothing was refunded.")
        return

    trace = []
    try:
        if decision.cancels_shipment:
            with_retries("cancel_shipment", lambda attempt: cancel_shipment(db, action), trace)
        with_retries("refund", lambda attempt: pay(db, action, chaos, attempt), trace)
    except BackendError:
        pass  # settle() finds out what really happened
    finally:
        settle(db, action, trace)


def settle(db, action, trace=()):
    """Finish an action from what the ledger says. Works after success, failure or a crash."""
    order_id, amount = action["order_id"], rules.rupees(action["amount"])
    if db.execute("SELECT 1 FROM refunds WHERE idempotency_key = ?", [action["id"]]).fetchone():
        text = f"Refunded {amount} for {order_id}."
        if load_order(db, order_id).status == "cancelled":
            text += " The shipment is cancelled."
        if repeats := db.execute("SELECT repeats FROM actions WHERE id = ?", [action["id"]]).fetchone()["repeats"]:
            text += f" {repeats} extra click{'s' if repeats > 1 else ''} changed nothing."
        close(db, action, "done", text, trace)
        return
    with db:
        restarted = db.execute("UPDATE shipments SET status = ? WHERE order_id = ? AND status = 'cancelled'",
                               [action["shipment_was"], order_id]).rowcount
        text = f"The {amount} refund for {order_id} did not go through. No money moved."
        if restarted:
            text += " The shipment had been cancelled, so it was started again."
        close(db, action, "undone", f"{text} A person will follow up: case {escalate(db, text)}.", trace)


def recover(db):
    """A crash can leave an action half done. Finish it, and tell people, before anything else runs."""
    for action in db.execute("SELECT * FROM actions WHERE status = 'running'").fetchall():
        settle(db, action)


def close(db, action, status, text, trace=()):
    with db:
        db.execute("UPDATE actions SET status = ? WHERE id = ?", [status, action["id"]])
        save_message(db, "assistant", text, status, trace)


def with_retries(step, call, trace):
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with timed(trace, step, attempt=attempt):
                return call(attempt)
        except BackendError:
            if attempt == ATTEMPTS:
                raise
            with timed(trace, "backoff"):
                time.sleep(BACKOFF * 2 ** (attempt - 1))


def cancel_shipment(db, action):
    """Stand-in for the shipping service."""
    with db:
        db.execute("UPDATE shipments SET status = 'cancelled' WHERE order_id = ?", [action["order_id"]])


def pay(db, action, chaos, attempt):
    """Stand-in for the payment service. Repeating a call with the same key changes nothing."""
    failures, error = CHAOS.get(action["order_id"], (0, "")) if chaos else (0, "")
    if attempt <= failures:
        raise BackendError(error)
    with db:
        db.execute("INSERT INTO refunds (order_id, idempotency_key, amount, created_on) VALUES (?, ?, ?, ?) "
                   "ON CONFLICT (idempotency_key) DO NOTHING",
                   [action["order_id"], action["id"], action["amount"], str(rules.TODAY)])
