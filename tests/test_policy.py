import pytest

from app import policy


@pytest.mark.parametrize("question, cite", [
    ("already refunded", "Refund Processing §3"),  # every word is common, so all scores are close to zero
    ("duplicate refund on the same order", "Refund Processing §3"),
    ("Do Enterprise customers pay the restocking fee?", "Account Tier Rules §2"),
    ("Is the shipping fee refunded when an order is late?", "Shipping and SLA §3"),
    ("return window for electronics ordered in December", "Refund Addendum §1"),
])
def test_search_finds_the_section_that_answers(db, question, cite):
    assert cite in [section["cite"] for section in policy.search(db, question)]


@pytest.mark.parametrize("rule, changed_by", [
    ("Refund Policy §1", {"Refund Addendum §1", "Account Tier Rules §1", "Regional Exceptions §2", "Refund Policy §5"}),
    ("Refund Policy §3", {"Warranty §2", "Account Tier Rules §2"}),
    ("Refund Policy §4", {"Warranty §2", "Shipping and SLA §3"}),
    ("Refund Policy §5", {"Warranty §2"}),
    ("Refund Addendum §1", {"Account Tier Rules §1", "Regional Exceptions §2"}),
    ("Warranty §1", {"Warranty §3", "Warranty §4"}),
])
def test_a_rule_arrives_with_the_rules_that_change_it(db, rule, changed_by):
    heading = db.execute("SELECT heading FROM sections WHERE cite = ?", [rule]).fetchone()["heading"]
    found = {section["cite"] for section in policy.search(db, heading)}
    assert {rule} | changed_by <= found


def test_the_addendum_is_found_even_when_nobody_asks_for_it(db):
    found = {section["cite"] for section in policy.search(db, "Return window Remote regions Extra days to return")}
    assert "Refund Addendum §1" in found  # an eval failed here: the agent answered with the old 30 days


def test_search_without_words_finds_nothing(db):
    assert policy.search(db, "?!") == []
