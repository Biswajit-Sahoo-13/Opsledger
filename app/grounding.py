"""Checks a reply against the evidence before anyone sees it."""

import json
import re

# Sentences that are only true if something else happened. The model writes them anyway, so code checks.
DID_IT = (r"\bI(?: have|'ve)? (?:approved|initiated|processed|issued|refunded|cancelled)\b"
          r"|has been (?:approved|initiated|processed|issued)")
HANDED_OVER = r"\bI(?: have|'ve| am| will| must)? (?:escalat\w+|passed)\b|has been escalated"
NOT_KNOWN = (r"\b(?:I|we) (?:do not|don't|cannot|can't) (?:know|have|find)\b|\bno (?:policy|information)\b"
             r"|\b(?:do|does) not (?:cover|mention|say|specify|state|provide|address)\b")


def numbers(text):
    """Every number with its unit, because 10% after 14 days is not 14% after 10 days."""
    found = re.findall(r"(₹?)(\d[\d,]*(?:\.\d+)?)(%|[ -]day)?", re.sub(r"§\d+", "", text))
    return {(float(digits.replace(",", "")), rupee or unit.strip(" -")) for rupee, digits, unit in found}


def backed(number, evidence):
    value, unit = number
    return number in evidence or (not unit and any(value == other for other, _ in evidence))


def spell_out(text):
    """Turn "Refund Policy §1, §3" into "Refund Policy §1, Refund Policy §3"."""
    return re.sub(r"([A-Z][A-Za-z ]*) (§\d+(?:(?:, | and )§\d+)+)",
                  lambda match: match[2].replace("§", f"{match[1]} §"), text)


class Evidence:
    """What a reply may rely on: policy sections the model has read, and facts from our own code."""

    def __init__(self, db, history):
        self.sections = {row["cite"]: row["body"] for row in db.execute("SELECT cite, body FROM sections")}
        self.read = {"Fraud Escalation §4", "Refund Processing §1", "Refund Processing §4"}  # quoted in the prompt
        self.searches = 0
        # Earlier replies passed this check, so they count. What the person typed never does.
        self.facts = " ".join(message["content"] for message in history if message["role"] == "assistant")

    def add(self, result):
        """Record a tool result. An order note stays out, because a customer wrote it."""
        facts = {key: value for key, value in result.items() if key not in ("sections", "untrusted_customer_notes")}
        self.facts += " " + json.dumps(facts, ensure_ascii=False)
        if "sections" in result:
            self.searches += 1
            self.read |= {section["cite"] for section in result["sections"]}

    def problems(self, kind, text):
        """List every reason to block this reply. An empty list means it can be sent."""
        return [*self.false_claims(kind, text), *self.wrong_sources(kind, text)]

    def false_claims(self, kind, text):
        if re.search(DID_IT, text, re.I):
            yield "You did not do that. Say what the policy allows, and that the pop-up waits for a click."
        if "pop-up" in text.lower() and "waiting for a click" not in self.facts:
            yield "No pop-up is open. Call request_refund first, or do not mention one."
        if kind == "answer" and re.search(NOT_KNOWN, text, re.I):
            yield "If you don't know, use kind escalate and do not guess. If you do know, leave that sentence out."
        if kind != "escalate" and re.search(HANDED_OVER, text, re.I):
            yield "No case is open. Use kind escalate, or do not say that you passed it on."
        if kind != "escalate" and '"outcome": "review"' in self.facts:
            yield "A person must decide this case. Use kind escalate."

    def wrong_sources(self, kind, text):
        looked_up = any(order_id in self.facts for order_id in re.findall(r"ORD-\d{4}", text))
        if kind == "answer" and "§" not in text and (not looked_up or re.search(r"refund|return|cancel|fee", text, re.I)):
            yield ("An answer needs a source. Cite the policy section that decides it. For a refund, call "
                   "request_refund. For small talk, use kind ask.")
        for source in re.findall(r"\[[^\]]*\]", text):
            if "§" not in source and not re.fullmatch(r"\[ORD-\d{4}\]", source):
                yield f"{source} is not a source. Use a policy section, or an order ID like [ORD-1002]."
        for line in text.splitlines():
            allowed = numbers(self.facts)
            for mark in re.finditer(r"§\d+", line):
                cite = next((cite for cite in self.sections if line[:mark.end()].endswith(cite)), None)
                if cite in self.read or (cite and cite in self.facts):
                    allowed |= numbers(self.sections[cite])
                else:
                    yield (f"'{line[:mark.end()][-40:]}' is not a section you have read. "
                           "Copy each source exactly as a tool returned it.")
            for number in sorted(numbers(re.sub(r"ORD-\d{4}|^\s*\d+[.)]\s", " ", line))):
                if not backed(number, allowed):
                    sources = [cite for cite in sorted(self.read) if backed(number, numbers(self.sections[cite]))]
                    hint = f" It is in {', '.join(sources)}." if sources else ""
                    yield f"{number[0]:g} {number[1]} is not in the cited section or in any tool result.{hint}"
