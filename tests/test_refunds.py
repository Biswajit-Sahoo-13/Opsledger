import sqlite3
from threading import Thread

import pytest

from app import refunds
from app.db import connect, load_order


def open_action(db, order_id):
    refunds.request(db, order_id, "no_longer_wanted", "changed their mind")
    return refunds.pending(db)[0]["id"]


def count(db, table):
    return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_nothing_moves_before_the_click(db):
    before = count(db, "refunds")
    open_action(db, "ORD-1017")
    assert count(db, "refunds") == before
    assert load_order(db, "ORD-1017").status == "in_transit"


def test_five_clicks_at_once_refund_once(db, path):
    action_id, before = open_action(db, "ORD-1017"), count(db, "refunds")

    def click():
        with connect(path) as other:
            refunds.approve(other, action_id)

    clicks = [Thread(target=click) for _ in range(5)]
    for thread in clicks:
        thread.start()
    for thread in clicks:
        thread.join()
    assert count(db, "refunds") == before + 1
    assert count(db, "messages") == 1
    order = load_order(db, "ORD-1017")
    assert (order.refunded, order.status) == (179900, "cancelled")


def test_a_second_approval_cannot_start_while_the_first_is_running(db):
    open_action(db, "ORD-1017")
    with db:  # another tab approved this order and is waiting for the payment service
        db.execute("UPDATE actions SET status = 'running', shipment_was = 'in_transit'")
    before = count(db, "refunds")
    refunds.approve(db, open_action(db, "ORD-1017"))
    assert count(db, "refunds") == before
    assert load_order(db, "ORD-1017").status == "in_transit"


def test_approve_and_decline_at_the_same_moment_agree(db, path):
    for order_id in ("ORD-1001", "ORD-1002", "ORD-1004", "ORD-1006", "ORD-1007", "ORD-1008", "ORD-1009", "ORD-1015"):
        action_id = open_action(db, order_id)

        def click(action):
            with connect(path) as other:
                action(other, action_id)

        clicks = [Thread(target=click, args=[action]) for action in (refunds.approve, refunds.reject)]
        for thread in clicks:
            thread.start()
        for thread in clicks:
            thread.join()
        kind = db.execute("SELECT kind FROM messages ORDER BY id DESC").fetchone()["kind"]
        assert (kind == "done") == (load_order(db, order_id).refunded is not None)
    assert count(db, "messages") == 8


def test_database_refuses_a_second_refund(db):
    refunds.approve(db, open_action(db, "ORD-1001"))
    assert refunds.request(db, "ORD-1001", "defective", "it broke").outcome == "deny"
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO refunds (order_id, idempotency_key, amount, created_on) "
                   "VALUES ('ORD-1001', 'another-key', 100, '2026-12-31')")


def test_temporary_503_recovers(db):
    refunds.approve(db, open_action(db, "ORD-5030"), chaos=True)
    assert load_order(db, "ORD-5030").refunded == 349900
    assert db.execute("SELECT trace FROM messages").fetchone()["trace"].count("503 Service Unavailable") == 2


def test_refund_timeout_restarts_the_shipment_and_tells_a_person(db):
    refunds.approve(db, open_action(db, "ORD-5040"), chaos=True)
    order = load_order(db, "ORD-5040")
    assert (order.refunded, order.status) == (None, "in_transit")
    assert count(db, "escalations") == 1


def test_timeout_after_the_money_moved_is_a_success(db, monkeypatch):
    real_pay = refunds.pay

    def pay_then_time_out(db, action, chaos, attempt):
        real_pay(db, action, chaos, attempt)
        raise refunds.BackendError("Timed out")

    monkeypatch.setattr(refunds, "pay", pay_then_time_out)
    refunds.approve(db, open_action(db, "ORD-1017"))
    order = load_order(db, "ORD-1017")
    assert (order.refunded, order.status) == (179900, "cancelled")
    assert count(db, "escalations") == 0


def test_crash_between_the_two_steps_is_undone_on_restart(db):
    open_action(db, "ORD-1017")
    with db:  # what the database looks like if the server dies after stopping the shipment
        db.execute("UPDATE actions SET status = 'running', shipment_was = 'in_transit'")
        db.execute("UPDATE shipments SET status = 'cancelled' WHERE order_id = 'ORD-1017'")
    refunds.recover(db)
    order = load_order(db, "ORD-1017")
    assert (order.refunded, order.status) == (None, "in_transit")
    assert count(db, "escalations") == 1


def test_cancel_changes_nothing(db):
    action_id, before = open_action(db, "ORD-1001"), count(db, "refunds")
    refunds.reject(db, action_id)
    refunds.approve(db, action_id)
    assert count(db, "refunds") == before


def test_extra_clicks_are_counted_and_change_nothing(db, path):
    action_id, before = open_action(db, "ORD-5030"), count(db, "refunds")
    real_pay = refunds.pay

    def pay_while_the_person_clicks_again(db, action, chaos, attempt):
        with connect(path) as other_tab:
            refunds.approve(other_tab, action_id)
        real_pay(db, action, chaos, attempt)

    refunds.pay = pay_while_the_person_clicks_again
    try:
        refunds.approve(db, action_id)
    finally:
        refunds.pay = real_pay
    assert count(db, "refunds") == before + 1
    assert db.execute("SELECT content FROM messages").fetchone()["content"] == (
        "Refunded ₹3,499.00 for ORD-5030. 1 extra click changed nothing.")

