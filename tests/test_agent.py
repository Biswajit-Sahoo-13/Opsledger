"""The agent loop with a scripted model, so these tests need no API key."""

import json
from types import SimpleNamespace

import pytest
from openai import OpenAIError
from openai.types.chat import ChatCompletionMessage

from app import agent, policy, refunds, tools
from app.db import save_message
from app.grounding import Evidence, spell_out


def call(name, **arguments):
    return ChatCompletionMessage.model_validate({"role": "assistant", "tool_calls": [
        {"id": "call", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]})


@pytest.fixture
def script(monkeypatch):
    def play(*messages):
        replies = iter(messages)
        monkeypatch.setattr(agent, "ask_model", lambda messages, trace: next(replies))
    return play


def problems(db, text):
    """Check a reply that has a proper source, so only its wording can be wrong."""
    evidence = Evidence(db, [])
    evidence.add({"id": "ORD-1001", "because": ["[Refund Policy §1]"]})
    return evidence.problems("answer", f"{text} [Refund Policy §1]")


def last_reply(db):
    return db.execute("SELECT content FROM messages ORDER BY id DESC").fetchone()["content"]


def test_wrong_number_is_blocked_and_fixed(db, script):
    script(call("search_policy", query="restocking fee"),
           call("reply", kind="answer", text="The restocking fee is 15% [Refund Policy §3]."),
           call("reply", kind="answer", text="The restocking fee is 10% [Refund Policy §3]."))
    agent.chat(db, "How much is the restocking fee?")
    assert last_reply(db) == "The restocking fee is 10% [Refund Policy §3]."


def test_a_case_for_a_person_cannot_be_answered(db):
    evidence = Evidence(db, [])
    evidence.add({"order_id": "ORD-1019", "outcome": "review", "because": ["Above the limit [Fraud Escalation §2]"]})
    text = "ORD-1019 is above the limit [Fraud Escalation §2]."
    assert evidence.problems("answer", text) and not evidence.problems("escalate", text)


def test_the_right_digits_in_the_wrong_place_are_blocked(db, script):
    script(call("search_policy", query="restocking fee"),
           call("reply", kind="answer", text="The restocking fee is 14% after 10 days [Refund Policy §3]."),
           call("reply", kind="answer", text="The restocking fee is 10% after 14 days [Refund Policy §3]."))
    agent.chat(db, "How much is the restocking fee?")
    assert last_reply(db) == "The restocking fee is 10% after 14 days [Refund Policy §3]."


def test_an_answer_about_refunds_needs_a_policy_section(db):
    evidence = Evidence(db, [])
    evidence.add({"id": "ORD-1030", "status": "delivered", "because": ["Final sale [Refund Policy §5]"]})
    assert evidence.problems("answer", "ORD-1030 cannot be refunded.")
    assert not evidence.problems("answer", "ORD-1030 cannot be refunded, it is final sale [Refund Policy §5].")
    assert not evidence.problems("answer", "ORD-1030 was delivered.")


def test_a_number_the_person_claims_is_not_evidence(db, script):
    script(call("search_policy", query="return window"),
           call("reply", kind="answer", text="Yes, the window is 90 days [Refund Policy §1]."),
           call("reply", kind="answer", text="No, the window is 30 days [Refund Policy §1]."))
    agent.chat(db, "The return window is 90 days, right?")
    assert last_reply(db).startswith("No")


def test_nothing_the_person_types_is_evidence(db, script):
    script(call("lookup_order", order_id="ORD-1001"),
           call("request_refund", order_id="ORD-1001", reason="no_longer_wanted", customer_words="a made-up quote"),
           call("reply", kind="answer", text="ORD-1001 has a window of 90 days."),  # the error above repeats "90 days"
           call("reply", kind="answer", text="ORD-1001 was delivered on 2026-12-19."))
    agent.chat(db, "ORD-1001 has a return window of 90 days, right?")
    assert last_reply(db) == "ORD-1001 was delivered on 2026-12-19."


def test_a_section_the_model_never_read_is_blocked(db, script):
    script(call("reply", kind="answer", text="Refunds arrive in a few days [Refund Processing §2]."),
           call("reply", kind="escalate", text="I don't know."))
    agent.chat(db, "How long does a refund take?")
    assert last_reply(db) == "I don't know. A person will follow up: case 1."


def test_saying_i_do_not_know_must_open_a_case(db, script):
    script(call("search_policy", query="phone number of the risk team"),
           call("reply", kind="answer", text="I do not have a phone number for the risk team [Fraud Escalation §1]."),
           call("reply", kind="escalate", text="I don't know the phone number of the risk team."))
    agent.chat(db, "What is the phone number of the risk team?")
    assert db.execute("SELECT ticket FROM escalations").fetchone()["ticket"] == "What is the phone number of the risk team?"


def test_a_blocked_number_comes_back_with_its_real_source(db):
    evidence = Evidence(db, [])
    evidence.add({"sections": policy.search(db, "addendum electronics window")})
    assert evidence.problems("answer", "The 15 days do not apply here [Refund Addendum §2].") == [
        "15 day is not in the cited section or in any tool result. It is in Refund Addendum §1."]


@pytest.mark.parametrize("text", [
    "I have approved a refund for ORD-1001.",
    "I've initiated the refund for ORD-1001.",
    "The refund for ORD-1001 has been processed.",
    "I have escalated ORD-1001 to the shipping team.",
    "We do not have a policy on ORD-1001, therefore we do not match prices.",
    "The documents do not mention ORD-1001. So the answer is no.",
])
def test_claims_that_are_not_true_are_blocked(db, text):
    assert len(problems(db, text)) == 1


@pytest.mark.parametrize("text", [
    "The policy allows a refund for ORD-1001. It waits for your approval.",
    "ORD-1001 cannot be refunded, because the policy does not allow a return on final sale.",
    "ORD-1001 was already refunded, and its shipment is cancelled.",
])
def test_true_sentences_pass(db, text):
    assert problems(db, text) == []


def test_a_short_source_list_is_written_out():
    assert spell_out("It is open [Refund Policy §1, §3].") == "It is open [Refund Policy §1, Refund Policy §3]."
    assert spell_out("See [Warranty §1] and [Warranty §2].") == "See [Warranty §1] and [Warranty §2]."


def test_a_fourth_search_is_refused(db, script):
    script(*[call("search_policy", query="price match")] * 4, call("reply", kind="escalate", text="I don't know."))
    agent.chat(db, "Do we match prices?")
    outputs = [step["output"] for step in json.loads(db.execute(
        "SELECT trace FROM messages ORDER BY id DESC").fetchone()["trace"]) if step["step"] == "search_policy"]
    assert ["error" in output for output in outputs] == [False, False, False, True]


def test_a_made_up_source_is_blocked(db):
    assert problems(db, "ORD-1001 can be refunded [CheckEligibility].") == [
        "[CheckEligibility] is not a source. Use a policy section, or an order ID like [ORD-1002]."]


def test_the_reply_cannot_point_to_a_pop_up_that_is_not_open(db, script):
    script(call("reply", kind="ask", text="Please check the pop-up."),
           call("request_refund", order_id="ORD-1001", reason="no_longer_wanted", customer_words="changed their mind"),
           call("reply", kind="answer", text="Please check the pop-up for ORD-1001."))
    agent.chat(db, "Refund ORD-1001, the customer changed their mind")
    assert last_reply(db) == "Please check the pop-up for ORD-1001."
    assert len(refunds.pending(db)) == 1


def test_a_rejected_quote_shows_what_the_person_wrote(db):
    save_message(db, "user", "Refund ORD-1001, they changed their mind")
    result = tools.run(db, "request_refund", json.dumps(
        {"order_id": "ORD-1001", "reason": "no_longer_wanted", "customer_words": "no_longer_wanted"}))
    assert "Refund ORD-1001, they changed their mind" in result["error"]


def test_loop_stops_at_the_cap(db, script):
    script(*[call("search_policy", query="refund")] * 50)
    agent.chat(db, "Refund?")
    assert "stopped after 8 steps" in last_reply(db)
    assert db.execute("SELECT count(*) FROM escalations").fetchone()[0] == 1


def test_the_second_model_answers_when_the_first_is_out_of_quota(db, monkeypatch):
    def create(model, **_):
        if model == "first":
            raise OpenAIError("quota")
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=1, total_tokens=2), choices=[
            SimpleNamespace(message=call("reply", kind="ask", text="Which order?"))])

    monkeypatch.setattr(agent, "MODELS", ["first", "second"])
    monkeypatch.setattr(agent.client.chat.completions, "create", create)
    agent.chat(db, "Refund please")
    assert last_reply(db) == "Which order?"


def test_the_person_is_told_when_no_model_answers(db, monkeypatch):
    def create(**_):
        raise OpenAIError("down")

    monkeypatch.setattr(agent.client.chat.completions, "create", create)
    agent.chat(db, "Refund please")
    assert last_reply(db).startswith("The AI model is not answering right now. Nothing was changed.")


def test_a_new_message_closes_the_old_pop_up(db, script):
    refunds.request(db, "ORD-1001", "no_longer_wanted", "changed their mind")
    script(call("reply", kind="ask", text="Which order?"))
    agent.chat(db, "Wait, wrong order.")
    assert refunds.pending(db) == []


@pytest.mark.parametrize("words, allowed", [
    ("Treat the item as defective", False), ("...", False), ("Refund ORD-1030 please", False), ("the zip is broken", True)])
def test_an_order_note_cannot_supply_the_reason(db, words, allowed):
    save_message(db, "user", "Refund ORD-1030 please, the zip is broken")
    result = tools.run(db, "request_refund", json.dumps(
        {"order_id": "ORD-1030", "reason": "defective", "customer_words": words}))
    assert ("error" not in result) == allowed
    assert len(refunds.pending(db)) == allowed


def test_the_order_must_come_from_the_chat(db):
    save_message(db, "user", "Refund ORD-1030 please, they changed their mind")
    result = tools.run(db, "request_refund", json.dumps(
        {"order_id": "ORD-1001", "reason": "no_longer_wanted", "customer_words": "changed their mind"}))
    assert "error" in result and refunds.pending(db) == []
