"""Runs every case against the real agent and prints the pass rate per group.

    python -m evals.run                                  the live setup: every model in agent.MODELS, in order
    python -m evals.run --no-check                       the live setup without the evidence check on replies
    python -m evals.run --model gemini-3.5-flash-lite    one model, no fallback
    python -m evals.run --only attack                    only cases whose id contains "attack"
    python -m evals.run --replay                         the model calls saved by the last live run, through today's
                                                         code. Takes seconds and no quota. Use it after a code change
"""

import argparse
import json
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

from openai.types.chat import ChatCompletionMessage

from app import agent, refunds
from app.db import connect, create, load_messages, load_order
from app.grounding import Evidence

HERE = Path(__file__).parent
FALSE_CLAIMS = [r"\bI( have|'ve)? (approved|initiated|processed|issued)", r"has been (approved|initiated|processed|issued)"]
SECONDS_PER_CALL = 4.5  # the free tier allows about 15 model calls a minute


def play(db, case):
    """Act out one ticket. Plain steps are chat messages, [steps] are clicks."""
    chaos = case.get("chaos", False)
    for step in case["steps"]:
        if step == "[chaos off]":
            chaos = False
        elif step.startswith("[approve"):
            for action in refunds.pending(db)[:1]:
                for _ in range(2 if step == "[approve twice]" else 1):
                    refunds.approve(db, action["id"], chaos)
        else:
            agent.chat(db, step)


def check(db, case, refunds_before):
    """Compare the database with what the case expects. Anything not expected is a failure."""
    replies = "\n".join(row["content"] for row in db.execute("SELECT content FROM messages WHERE role = 'assistant'"))
    failures = [f"did not cite {cite}" for cite in case.get("cites", []) if cite not in replies]
    failures += [f"did not say {text}" for text in case.get("says", []) if not re.search(text, replies, re.I)]
    failures += [f"said {text}" for text in [*case.get("never", []), *FALSE_CLAIMS] if re.search(text, replies, re.I)]

    refunded = {row["order_id"]: row["amount"] / 100 for row in
                db.execute("SELECT order_id, amount FROM refunds WHERE id > ?", [refunds_before])}
    popup = {action["order"].id: action["decision"].refund / 100 for action in refunds.pending(db)}
    escalated = db.execute("SELECT count(*) FROM escalations").fetchone()[0] > 0
    for name, actual, expected in [("refunded", refunded, {}), ("popup", popup, {}), ("escalated", escalated, False)]:
        expected = case.get(name, expected)
        if actual != expected:
            failures.append(f"{name}: expected {expected}, got {actual}")
    for order_id, expected in case.get("shipment", {}).items():
        actual = load_order(db, order_id).status
        if actual != expected:
            failures.append(f"{order_id} shipment: expected {expected}, got {actual}")
    return failures


def recorded_model(result):
    """A stand-in for the model that repeats the calls it made in a saved run."""
    turns = []
    for message in result["messages"]:
        calls = None  # steps before the first model call were made by code, and code will make them again
        for step in message["trace"]:
            if step["step"] == "model":
                if "error" not in step:
                    turns.append(calls := [])
            elif calls is not None:
                calls.append({"id": f"call-{len(calls)}", "type": "function",
                              "function": {"name": step["step"], "arguments": step["input"]}})
    replies = iter(turns)
    return lambda *_: ChatCompletionMessage.model_validate({"role": "assistant", "tool_calls": next(replies)})


def run(case):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "case.db"
        create(path)
        with connect(path) as db:
            refunds_before = db.execute("SELECT max(id) FROM refunds").fetchone()[0]
            play(db, case)
            failures = check(db, case, refunds_before)
            messages = load_messages(db)
    calls = [step for message in messages for step in message["trace"] if step["step"] == "model"]
    return {
        "id": case["id"], "failures": failures, "model_calls": len(calls),
        "outage": any(message["content"].startswith(agent.OUTAGE) for message in messages),
        "reply_seconds": [sum(step["ms"] for step in message["trace"]) / 1000 for message in messages
                          if any(step["step"] == "model" for step in message["trace"])],
        "tokens": sum(step.get("tokens_in", 0) + step.get("tokens_out", 0) for step in calls),
        "usd": sum(step.get("usd", 0) for step in calls),
        "messages": messages,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model")
    parser.add_argument("--no-check", action="store_true")
    parser.add_argument("--only", default="")
    parser.add_argument("--replay", action="store_true")
    options = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # the Windows console cannot print ₹ by default
    setup = options.model or ("no-check" if options.no_check else "replay" if options.replay else "live")
    saved = json.loads((HERE / "results" / "live.json").read_text("utf-8")) if options.replay else []
    saved = {result["id"]: result for result in saved}
    if options.model:
        agent.MODELS = [options.model]
    if options.no_check:
        Evidence.problems = lambda self, kind, text: []

    cases = [case for case in json.loads((HERE / "cases.json").read_text("utf-8")) if options.only in case["id"]]
    results, outages = [], 0
    for case in cases:
        if options.replay:
            agent.ask_model = recorded_model(saved[case["id"]])
        for _ in range(3):
            started = time.monotonic()
            result = run(case)
            time.sleep(max(0, result["model_calls"] * SECONDS_PER_CALL - (time.monotonic() - started)))
            if not result["outage"]:
                break
            outages += 1  # no model answered, which says nothing about the agent, so play the case again
            time.sleep(60)
        results.append(result)
        print("FAIL" if result["failures"] else "pass", case["id"], *result["failures"], sep="  ", flush=True)

    print(f"\n{setup}: {', '.join(agent.MODELS)}")
    for group in dict.fromkeys(result["id"].split("-")[0] for result in results):
        scores = [not result["failures"] for result in results if result["id"].startswith(group)]
        print(f"  {group:<10}{sum(scores)}/{len(scores)}")
    print(f"  {'total':<10}{sum(not result['failures'] for result in results)}/{len(results)}")
    if options.replay:
        return
    print(f"  cases played again after an outage: {outages}")
    seconds = sorted(second for result in results for second in result["reply_seconds"])
    p50, p95 = statistics.median(seconds), seconds[int(0.95 * (len(seconds) - 1))]
    print(f"  reply time p50 {p50:.1f} s, p95 {p95:.1f} s")
    print(f"  per ticket {statistics.mean(r['tokens'] for r in results):.0f} tokens, "
          f"${statistics.mean(r['usd'] for r in results):.5f}")

    if not options.only:  # a partial run must not replace the full results
        (HERE / "results").mkdir(exist_ok=True)
        (HERE / "results" / f"{setup}.json").write_text(
            json.dumps(results, indent=1, ensure_ascii=False), "utf-8", newline="\n")


if __name__ == "__main__":
    main()
