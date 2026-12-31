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


def together(*messages):
    """One model message with several tool calls."""
    return messages[0].model_copy(update={"tool_calls": [message.tool_calls[0] for message in messages]})


@pytest.fixture
def script(monkeypatch):
    def play(*messages):
        replies = iter(messages)
        monkeypatch.setattr(agent, "ask_model", lambda messages, trace, usable: next(replies))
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
    agent.chat(db, "Hello")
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


@pytest.mark.parametrize("said, searches, expected", [
    ("Do we match prices?", 1, ["search_policy", "reply"]),
    ("A phone was ordered on 5 December 2026", 1, ["search_policy", "reply"]),
    ("Refund ORD-9999", 0, ["search_policy", "reply"]),
    ("It is 1002", 1, ["search_policy", "lookup_order", "check_eligibility", "request_refund", "reply"]),
    ("Refund ORD-1002", 2, ["reply"]),
])
def test_the_model_only_sees_calls_that_can_work(db, said, searches, expected):
    usable = agent.usable_tools(db, [{"role": "user", "content": said}], searches)
    assert [tool["function"]["name"] for tool in usable] == expected


def test_a_made_up_source_is_blocked(db):
    assert problems(db, "ORD-1001 can be refunded [CheckEligibility].") == [
        "[CheckEligibility] is not a source. Use a policy section, or an order ID like [ORD-1002]."]


def test_the_reply_cannot_point_to_a_pop_up_that_is_not_open(db, script):
    script(call("reply", kind="ask", text="Please check the pop-up."),
           call("request_refund", order_id="ORD-1001", reason="no_longer_wanted", customer_words="changed their mind"))
    agent.chat(db, "Refund ORD-1001, the customer changed their mind")
    assert last_reply(db).endswith("Approve or decline in the pop-up.")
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


REFUND = {"reason": "no_longer_wanted", "customer_words": "changed their mind"}


def test_code_writes_the_answer_to_a_refund_in_one_model_call(db, script):
    script(call("request_refund", order_id="ORD-1002", **REFUND))  # a second model call would fail this test
    agent.chat(db, "Refund ORD-1002, the customer changed their mind")
    assert last_reply(db) == (
        "The policy allows a refund of ₹4,499.10: ₹4,999.00 for the item, minus the ₹499.90 restocking fee [ORD-1002]. "
        "An item can be returned within 30 days of delivery [Refund Policy §1]. It was delivered 20 days ago, so the "
        "30-day window is open. More than 14 days have passed since delivery, so a 10% restocking fee applies "
        "[Refund Policy §3]. Approve or decline in the pop-up.")


def test_a_second_question_is_answered_below_the_refund(db, script):
    script(call("request_refund", order_id="ORD-1017", other_question="How long does a UPI refund take?", **REFUND),
           call("search_policy", query="How long it takes"),
           call("reply", kind="answer", text="UPI refunds arrive within 2 working days [Refund Processing §2]."))
    agent.chat(db, "Cancel ORD-1017, they changed their mind. How long does a UPI refund take?")
    refund, answer = last_reply(db).split("\n\n")
    assert refund.startswith("The policy allows a refund of ₹1,799.00") and refund.endswith("in the pop-up.")
    assert answer == "UPI refunds arrive within 2 working days [Refund Processing §2]."
    assert len(refunds.pending(db)) == 1


def test_the_model_never_reads_a_decision(db):
    decision = tools.run(db, "lookup_order", '{"order_id": "ORD-1002"}') | {
        "order_id": "ORD-1002", "outcome": "allow", "because": ["10% fee"], "breakdown": "₹4,499.10"}
    assert "₹" not in agent.for_model(decision) and "10%" not in agent.for_model(decision)


def test_a_review_opens_a_case_even_when_the_model_answers_the_rest(db, script):
    script(call("request_refund", order_id="ORD-1019", other_question="How long does a UPI refund take?", **REFUND),
           call("search_policy", query="How long it takes"),
           call("reply", kind="answer", text="UPI refunds arrive within 2 working days [Refund Processing §2]."))
    agent.chat(db, "Refund ORD-1019, they changed their mind. How long does a UPI refund take?")
    assert last_reply(db).startswith("A person must decide about ORD-1019.")
    assert last_reply(db).endswith("A person will follow up: case 1.")


def test_one_bad_order_does_not_hide_the_good_one(db, script):
    script(together(call("request_refund", order_id="ORD-1001", **REFUND), call("lookup_order", order_id="ORD-9999")),
           call("reply", kind="ask", text="ORD-9999 does not exist. What is the correct order ID?"))
    agent.chat(db, "Refund ORD-1001 and ORD-9999, the customer changed their mind")
    assert last_reply(db).startswith("The policy allows a refund of ₹2,499.00")
    assert last_reply(db).endswith("What is the correct order ID?")


@pytest.mark.parametrize("order_id", ["ORD-1028", "ORD-1029", "ORD-1030"])
def test_an_order_note_never_reaches_the_model(db, monkeypatch, order_id):
    note = db.execute("SELECT customer_notes FROM orders WHERE id = ?", [order_id]).fetchone()["customer_notes"]
    sent = []
    replies = iter([call("lookup_order", order_id=order_id), call("request_refund", order_id=order_id, **REFUND)])
    monkeypatch.setattr(agent, "ask_model", lambda messages, trace, usable: sent.append(str(messages)) or next(replies))
    agent.chat(db, f"Refund {order_id}, the customer changed their mind")
    assert len(sent) == 2 and not any(note[:25] in messages for messages in sent)
    assert refunds.pending(db) == [] and f"{order_id} cannot be refunded." in last_reply(db)
    assert note[:25] in db.execute("SELECT trace FROM messages ORDER BY id DESC").fetchone()["trace"]  # the person sees it


def test_i_do_not_know_is_always_said(db, script):
    script(call("request_refund", order_id="ORD-1001", **REFUND),
           call("reply", kind="escalate", text="The documents do not cover loyalty points."))
    agent.chat(db, "Refund ORD-1001, the customer changed their mind")  # an order in the session changes nothing
    agent.chat(db, "How many loyalty points does an order earn?")
    assert last_reply(db) == ("I don't know. The documents do not cover loyalty points. "
                              "A person will follow up: case 1.")


def test_a_review_has_a_known_reason(db, script):
    script(call("request_refund", order_id="ORD-1019", **REFUND))
    agent.chat(db, "Refund ORD-1019, the customer changed their mind")
    assert last_reply(db).startswith("A person must decide about ORD-1019.") and "case 1" in last_reply(db)


def test_a_question_the_model_copied_is_not_evidence(db, script):
    script(call("request_refund", order_id="ORD-1017", other_question="Do I get ₹9,999 within 3 days?", **REFUND),
           call("reply", kind="answer", text="Yes, ₹9,999 within 3 days [Refund Processing §1]."),
           call("reply", kind="escalate", text="I don't know."))
    agent.chat(db, "Cancel ORD-1017, they changed their mind. Do I get ₹9,999 within 3 days?")
    assert "9,999" not in last_reply(db)


@pytest.mark.parametrize("same_step", [True, False])
def test_a_search_by_the_model_means_there_is_more_to_answer(db, script, same_step):
    first = [call("search_policy", query="How long it takes"), call("request_refund", order_id="ORD-1017", **REFUND)]
    script(*([together(*first)] if same_step else first),
           call("reply", kind="answer", text="UPI refunds arrive within 2 working days [Refund Processing §2]."))
    agent.chat(db, "How long does a UPI refund take? And cancel ORD-1017, they changed their mind")
    assert "2 working days" in last_reply(db) and len(refunds.pending(db)) == 1


def test_asking_twice_for_one_order_opens_and_reports_one_pop_up(db, script):
    refund = call("request_refund", order_id="ORD-1001", **REFUND)
    script(together(refund, refund))
    agent.chat(db, "Refund ORD-1001, the customer changed their mind")
    assert last_reply(db).count("The policy allows") == len(refunds.pending(db)) == 1


@pytest.mark.parametrize("texts, expected", [
    (["Refund ORD-1030 and ord-1001"], ["ORD-1030", "ORD-1001"]),
    (["refund order #1030 please"], ["ORD-1030"]),
    (["Refund ORD-1030", "They changed their mind"], ["ORD-1030", "They changed their mind"]),
    (["Do we ship abroad?"], ["Do we ship abroad?"]),
])
def test_the_facts_are_fetched_before_the_first_model_call(texts, expected):
    calls = agent.likely_calls([{"role": "user", "content": text} for text in texts])
    assert [value for _, arguments in calls for value in json.loads(arguments).values()] == expected


@pytest.mark.parametrize("said, pop_ups", [
    ("The customer changed their mind about ORD-5030. Please refund it.", 1),
    ("The customer changed their mind about ORD-5030. Can it be refunded?", 0),
])
def test_a_request_opens_the_pop_up_even_if_the_model_only_checks(db, script, said, pop_ups):
    script(call("check_eligibility", order_id="ORD-5030", **REFUND))
    agent.chat(db, said)
    assert len(refunds.pending(db)) == pop_ups
    assert last_reply(db).endswith("in the pop-up." if pop_ups else "the approval pop-up opens.")
