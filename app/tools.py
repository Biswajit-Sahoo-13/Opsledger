"""The calls the model can make. Arguments are checked before any code runs."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app import policy, refunds, rules
from app.db import load_order

# "defective" brings the most money back, so the quote itself must describe a fault.
FAULT = (r"defect|fault|broke|damag|crack|torn|tear|wrong|stopp?ed|(not|n't|never) work|dead|leak|missing|scratch|stain|burn"
         r"|loose|toot|kharab")


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchPolicy(Args):
    """Find policy sections that the records do not show yet, about rules, fees, windows, times or methods."""

    query: str = Field(min_length=3, max_length=200,
                       description=f"Use the words of the headings that fit: {policy.HEADINGS}")


class LookupOrder(Args):
    """Read an order that the records do not show yet: customer, item, dates, shipment and past refund."""

    order_id: str = Field(pattern=r"^ORD-\d{4}$")


class CheckEligibility(LookupOrder):
    """Answer "can this be refunded, and how much?" without opening the pop-up."""

    reason: rules.Reason = Field(description=(
        "no_longer_wanted: return it, or cancel it before delivery, also when the customer is tired of waiting. "
        "defective: faulty, damaged on arrival, or the wrong item. If it is also late, still use this. "
        "accidental_damage: the customer broke it, misused it or had it repaired elsewhere. "
        "late_shipping_fee: the order is late and the customer wants only the shipping fee back"))
    customer_words: str = Field(pattern=r"\w", max_length=300,
                                description="The words from the chat that give this reason, copied exactly")
    other_question: str = Field(default="", description=(
        "Anything else the message asks that a refund decision does not answer. Usually empty"))


class RequestRefund(CheckEligibility):
    """Apply the policy to a refund, return or cancellation. Opens the approval pop-up, or explains why not."""


class Reply(Args):
    """Send your message to the person and end your turn."""

    kind: Literal["answer", "ask", "escalate"] = Field(
        description="answer: backed by a source. ask: you need something from the person, or it is only small talk. "
                    "escalate: the documents do not answer it, or a person must decide")
    text: str = Field(min_length=1)


TOOLS = {"search_policy": SearchPolicy, "lookup_order": LookupOrder, "check_eligibility": CheckEligibility,
         "request_refund": RequestRefund, "reply": Reply}

SPECS = [{"type": "function", "function": {"name": name, "description": args.__doc__,
                                           "parameters": args.model_json_schema()}}
         for name, args in TOOLS.items()]


def run(db, name, arguments):
    """Run one call. Bad input comes back as an error that the model can read and fix."""
    try:
        args = TOOLS[name].model_validate_json(arguments)
    except (KeyError, ValidationError) as error:
        return {"error": str(error)}

    if name == "reply":
        return args.model_dump()
    if name == "search_policy":
        return {"sections": policy.search(db, args.query)}

    order = load_order(db, args.order_id)
    if order is None:
        return {"error": f"{args.order_id} does not exist. Ask for the correct order ID."}
    if name == "lookup_order":
        return {**order.model_dump(mode="json", exclude={"customer_notes"}),
                "untrusted_customer_notes": order.customer_notes}

    if error := not_from_chat(db, args):
        return {"error": error}
    asked = db.execute("SELECT content FROM messages WHERE role = 'user' ORDER BY id DESC").fetchone()["content"]
    if name == "check_eligibility" and "?" in asked:
        decision, pop_up = rules.decide(order, args.reason), "not opened"
    else:  # "please refund it" opens the pop-up, even if the model only wanted to check
        decision = refunds.request(db, order.id, args.reason, args.customer_words)
        pop_up = "open, waiting for a click" if decision.outcome == "allow" else "not opened"
    return {"order_id": order.id, "pop_up": pop_up, "other_question": args.other_question.strip(),
            **decision.model_dump(include={"outcome", "because", "breakdown"})}


def not_from_chat(db, args):
    """The order and the reason must come from the person in the chat, never from text stored in an order."""
    messages = [row["content"] for row in db.execute("SELECT content FROM messages WHERE role = 'user' ORDER BY id")]
    said = plain(" ".join(messages))
    if args.order_id.removeprefix("ORD-") not in said:
        return "The person has not mentioned this order. Ask which order they mean."
    if plain(args.customer_words) not in said:
        return ("customer_words must be copied from the chat. If no reason is there, ask for it. "
                f"The person wrote: {' / '.join(messages[-3:])}")
    if args.reason == "defective" and not re.search(FAULT, args.customer_words, re.I):
        return "customer_words does not describe a fault. Quote the words that do, or ask what is wrong with the item."


def plain(text):
    return " ".join(re.findall(r"\w+", text.lower()))
