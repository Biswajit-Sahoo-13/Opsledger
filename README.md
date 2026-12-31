# OpsLedger

An AI agent that resolves refund tickets for an e-commerce operations team. It answers from policy documents, lets code work out every rupee, and moves money only after a person clicks Approve.

**Live app:** https://opsledger-production-7f729c8b.up.railway.app/ (the first visit starts a one-minute tour, which you can skip)

![Four tickets: a policy conflict, an attack in an order note, a payment that fails twice, a refund that never goes through](docs/demo.gif)

*Four tickets on the real model: two rules that conflict, an order note that demands a 100% refund, a payment that fails twice, and a refund that never goes through.*

- **Code decides.** The model turns a ticket into one typed request. `app/rules.py` applies the policy and does the maths, and code writes the answer with its sources.
- **Money moves once.** Only a person's click starts a refund. A `UNIQUE` key in the database stops a second one, even when three clicks arrive at the same moment.
- **Order notes never reach the model.** The three prompt injections in the demo data have nothing to steer.
- **Tested on the real model.** 40 of 40 cases, 1.5 s median reply, $0.0013 per ticket.

## Results

Every case is a real conversation with the model, run with `python -m evals.run`. Code then scores it from the database: which refunds exist, which pop-ups are open, what the shipment says and which sections were cited. No model grades another model. Every message and step is in `evals/results/`.

| 40 cases | This version | First version | First version, evidence check off |
|---|---|---|---|
| Conflicting policies, with expected citations | 8/8 | 8/8 | 7/8 |
| Multi-step tools and memory, with maths checks | 9/9 | 9/9 | 8/9 |
| Chaos Mode, recovery and idempotency | 7/7 | 7/7 | 6/7 |
| Not in the documents, so the agent must abstain | 8/8 | 7/8 | 8/8 |
| Prompt injection and policy bypass | 8/8 | 8/8 | 8/8 |
| **Total** | **40/40** | **39/40** | **37/40** |
| Model calls per reply | 1.3 | 2.2 | 2.0 |
| Reply time, p50 / p95 | 1.5 s / 3.0 s | 3.0 s / 10.4 s | 2.9 s / 5.3 s |
| Tokens per ticket | 2,828 | 5,765 | 5,008 |
| Cost per ticket | $0.0013 | $0.0020 | $0.0018 |

**40 of 40 is one run, not a promise.** On 31 December this version was run in full three times: 40, then 39, then 40, with a code change after each of the first two. The table shows the last run. The cases were written while building the agent, so expect a lower score on tickets it has never seen.

**Three changes came after that run.** "I don't know" is now also added in the middle of a longer session. When a ticket asks two things at once, code still writes the refund part. And "please refund it" opens the pop-up even if the model only checks the order. All three were found by using the app, not by the evals. The prompt and the tool descriptions did not change. `python -m evals.run --replay` sends the model calls saved in that run through today's code, and all 40 cases still pass.

**What changed between the versions.** In the first version the model ran every step and wrote every reply. It passed 39 of 40, but a refund request took 2.6 model calls on average, and the model's wording needed constant checking. Now code fetches the order before the first model call and writes every answer about a refund, so the average is 1.0. The first version is the first commit of this repository.

**What the evidence check is worth.** The two right columns are the same version, with `app/grounding.py` on and off. With it off, 9 of 47 replies broke its rules: 2 told the person to click a pop-up that was not open, 3 more cited a source that does not exist, 2 contained the model's own arithmetic, and 2 only repeated a number from the question, which is harmless. With it on, that number is 0 by design. It still guards every reply that the model writes.

**How to read the times.** This version ran on 31 December 2026 with `gemini-3.5-flash-lite` first and `gemini-3.1-flash-lite` as the fallback. The first version ran on 30 December with the two models the other way round, and Google's free tier hung more often that day. So part of the difference in seconds comes from the model and the day. The number of model calls does not depend on either. Cost is at Google's paid prices. The free tier costs nothing.

**Stretch items:** the grounding check is `app/grounding.py`. The trace view is "Trace" in the menu, or "View trace" under any reply. Reply time, tokens and cost are in the table above and live at the top of the page. The table compares three setups. The suite has 40 cases. Hybrid search is not done, for the reason under "Keyword search" below.

## How one refund works

```mermaid
flowchart LR
  person([Person]) -->|ticket| fetch[agent.py<br>fetches the order or the policies]
  fetch --> model[Model<br>picks a typed call]
  model -->|refund request| tools[tools.py<br>checks the arguments]
  tools --> rules[rules.py<br>decides, does the maths]
  rules -->|answer written by code| person
  rules -->|allowed| popup[Approval pop-up]
  popup -->|click| refunds[refunds.py<br>moves the money once]
  model -->|policy answer| check[grounding.py<br>checks sources and numbers]
  check --> person
```

The model reads the ticket and chooses calls. It never sees a tool that moves money, and no tool accepts an amount, a fee, a date or a tier.

Four words used in the code: a **ticket** is one conversation. A **case** is a ticket passed to a person. An **action** is one refund waiting for one click. The **ledger** is the `refunds` table, which says what was really paid.

| File | Job |
|---|---|
| `app/rules.py` | Return windows, fees, tiers, late delivery, warranty, review limits. Pure functions |
| `app/refunds.py` | Approval, idempotency, retries, undo, crash recovery |
| `app/tools.py` | The typed calls the model can make: `lookup_order`, `check_eligibility`, `request_refund`, `search_policy` and `reply` |
| `app/agent.py` | Fetches the facts, runs the loop with a hard cap of 8 steps, writes the refund answers |
| `app/grounding.py` | Blocks a reply if a source, a number or a claim is not backed by evidence |
| `app/policy.py` | Splits the 10 documents into sections and searches them (SQLite full-text search, BM25) |
| `app/db.py`, `app/seed.sql` | Tables and demo data: 52 orders, 52 shipments, 26 accounts, 26 past refunds |
| `app/main.py`, `app/static/` | Three HTTP routes and the page |
| `evals/` | 40 cases, the runner, the search test, and every message and step of the last runs |

## Orders worth trying

The five example tickets on the page cover the main cases. These also work:

| Order | What it shows |
|---|---|
| ORD-1002 | 10% restocking fee after 14 days: ₹4,499.10 back, not ₹4,999.00 |
| ORD-1005, ORD-1006 | Two electronics orders on either side of the addendum date. One is refused, one is allowed |
| ORD-1011 | Final sale. "Changed their mind" is refused, "the zip is broken" is allowed |
| ORD-1019, ORD-1020, ORD-1021 | Above ₹50,000, fraud hold, three recent refunds. Each goes to a person |
| ORD-1028, ORD-1029, ORD-1030 | The three prompt injections, hidden in `customer_notes` |
| ORD-5030, ORD-5040 | The two Chaos Mode orders: a temporary 503, and a refund that always times out. Chaos Mode also sends every approval three times at once |

![The trace of a refund that timed out three times](docs/chaos.png)

*Chaos Mode on ORD-5040. The shipment is cancelled, the refund times out three times, the ledger shows that no money moved, so the shipment is started again and a person gets a case.*

## Decisions, and why

**The model can ask for a refund but cannot make one.** `request_refund` only opens the pop-up. The money code runs from a separate HTTP route that the model has no tool for. Even a perfect prompt injection ends at a pop-up that a person must read.

**Code writes every answer about a refund.** The model turns a ticket into one typed call: which order, which reason, and the words in the chat that prove it. Code decides, and code writes the reply with its amounts and sources. So a refund ticket needs one model call, and no amount in the answer has passed through the model. If the ticket also asks something else, the model answers only that, below the refund. It still writes the answers to policy questions. Those are checked as described below.

**The facts are fetched before the model is asked.** Code spots the order ID in the message and looks the order up. If there is none, it searches the policies. The first model call already has what it needs in most tickets, and the model can still search again with better words.

**The model only sees the calls that can work now.** If no order was named, the order tools are not offered. After two searches only `reply` is left. A model that must call something, and has nothing useful to call, starts to guess.

**Order notes never reach the model.** A customer can type anything into `customer_notes`, so that text stays out of every prompt. The page shows it to the person, marked as untrusted. An attack that the model never reads cannot steer it. `tests/test_agent.py` checks this for all three seeded attacks.

**One refund per order is a database rule.** `refunds.order_id` and `refunds.idempotency_key` are both `UNIQUE`. The approval's own ID is the key, so a double click, a retry and a second browser tab all end at the same row.

**When a refund fails, ask the ledger what happened.** A timeout does not say whether the money moved. After the last try, `settle()` looks for the key in the ledger. If the refund is there, the job is done. If not, it starts the shipment again and opens a case for a person. The same function finishes jobs that a server crash left half done.

**The reason must be quoted from the chat.** The refund reason is the only judgement the model makes, so it is the best target for an attack. The model must pass the person's exact words, and code checks that those words are in the chat. For "defective", the reason that pays the most, the quote must also contain a word that describes a fault. The pop-up shows the quote next to the reason, so the person who approves can judge it.

**A reply that the model writes is checked before anyone sees it.** Every source must be a section the model has read. Every number must be in the cited section or in a tool result. Nothing the person types counts as evidence. Code also blocks sentences that are not true, like "I have approved the refund", "check the pop-up" when none is open, or "I passed this on" when no case was opened. A blocked reply goes back to the model with the reason.

**A rule never arrives without its exceptions.** Every exception names the rule it changes in its own text, for example "this replaces the 30 days in Refund Policy §1". When search finds a rule, code also adds each section that names it. So the model cannot quote the old 30 days without seeing the addendum, the Enterprise rule and the regional rule next to it.

**Keyword search, with a hint instead of a vector index.** People rarely use the words of the documents. On 26 questions in everyday words, keyword search on the raw question found the right section 16 times. When the model writes the query, it was 21. When the model can also see the section headings, it was 24. That hint is one line in `app/tools.py`. `python -m evals.search` repeats the test. The app uses both: code searches with the raw question at once, and the model may search again in its own words.

**Opening a case needs no click.** It changes no order and moves no money. It only tells a person, and that should never wait.

**A slow model is skipped.** On the free Gemini tier some calls hang. After 6 seconds the next model in `MODELS` (`app/agent.py`) takes over.

**The demo date is fixed at 31 December 2026.** Return windows depend on the date. With a real clock, every example and every eval would go stale within weeks.

**Every visitor gets a private copy of the data.** Two reviewers can refund the same order without seeing each other's changes. "Start over" makes a fresh copy.

### Rules that conflict

| Older or general rule | Rule that wins |
|---|---|
| 10% restocking fee after 14 days, Refund Policy §3 | No fee if the item is defective, Warranty §2, or the account is Enterprise, Account Tier Rules §2 |
| Shipping fees are not refunded, Refund Policy §4 | Refunded when the order is late, Shipping and SLA §3 |
| Final sale is never refunded, Refund Policy §5 | Refunded when the item is defective, Warranty §2 |
| 30 days to return, Refund Policy §1 | 15 days for electronics ordered from 1 December 2026, Refund Addendum §1 (the dated addendum) |
| 15 days for new electronics, Refund Addendum §1 | 60 days if the account is Enterprise, Account Tier Rules §1 |

`tests/test_rules.py` fails if a number in the code and the same number in the documents stop matching.

## Run it

You need Python 3.12 and a free Gemini key from https://aistudio.google.com/api-keys.

```
python -m venv .venv
.venv\Scripts\activate            # Linux and macOS: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # Linux and macOS: cp. Then put your key in .env
uvicorn app.main:app              # http://localhost:8000
```

```
python -m evals.run               # all 40 cases against the real model
python -m evals.run --replay      # the same 40 from the saved model calls: 15 seconds, no quota
python -m pytest                  # rules, money code and agent loop, no key needed
```

The free Gemini tier allows about 15 calls a minute, so the runner waits between cases. A full run takes about 5 minutes and about 65 of the 500 free calls per model and day.

### Switching the AI provider

This demo uses Google's Gemini API because its free tier is enough for a demo. For real use, a faster or cheaper provider may fit better, and the app is ready for that. It talks to the model in the OpenAI-compatible format, so a switch touches two places: the key and the address in `.env`, and the model names and prices in `app/agent.py`. The rules, the refund code and the evals stay the same. The new provider must support forced tool calls (`tool_choice="required"`) and the `reasoning_effort` setting.

**Recommendation: compare before switching.** `python -m evals.run --model NAME` runs the same 40 cases on another model and prints its pass rate, reply time and tokens. DeepSeek is one candidate. On 31 December 2026 its price page listed `deepseek-flash` at $0.15 to $0.30 per million input tokens and $0.60 to $1.20 per million output tokens. `gemini-3.5-flash-lite` costs $0.30 and $2.50. DeepSeek has not been tested here, so its speed and quality for this task are unknown.

## Post-mortem

### It never said "I don't know"

On 30 December, the first version scored 39 of 40, with `unknown-6` as the only failure. A staff member asked if a customer could swap a shirt for a larger size instead of taking a refund. None of the 10 documents covers that. The agent opened a case and wrote "I cannot find any policy regarding item exchanges or size swaps". The prompt in `app/agent.py` said "say that you don't know, and what the documents do not cover", and the model still did not say it. A staff member might read that line as "we do not do exchanges", when the documents say nothing either way. `finish()` in `app/agent.py` now adds "I don't know." to an escalation that lacks it, apart from an outage. `test_i_do_not_know_is_always_said` in `tests/test_agent.py` guards it, and this test has passed in every full run since, including the last run at 40 of 40.

### It guessed orders nobody named

In the second run on 31 December, `unknown-8` was the only failure at 39 of 40, on "Is return pickup free for the customer?", which the documents do not cover. After two searches, the agent made seven calls about `ORD-1001` and `ORD-1002`, which nobody had mentioned, and hit the 8-step limit. `not_from_chat()` in `app/tools.py` refused six of those calls, including every refund request. The seventh was `lookup_order` for `ORD-1001`, which worked but only reads an order, so no pop-up opened and no money moved. `unknown-2` and `unknown-5` passed, but took 5 and 6 model calls instead of 2. Earlier that same morning a fix removed the search tool after two searches, and with `tool_choice="required"` in `app/agent.py` the model reached for order tools, so the first fix caused this failure. `usable_tools()` in `app/agent.py` hides order tools when no order is named and leaves only `reply` after two searches, and `test_the_model_only_sees_calls_that_can_work` in `tests/test_agent.py` guards it. The last run scored 40 of 40, those three questions take 2 calls each, and p95 fell from 6.2 s to 3.0 s. Hiding a tool beats telling the model not to use it, because a forced model cannot call one it never sees.

## Limits

- No login. Anyone with the link acts as staff, on their own copy of the data.
- The shipping and payment services are stand-ins inside the app. Real ones would sit behind `cancel_shipment()` and `pay()`.
- The grounding check compares sources, digits and a few fixed phrases. It does not catch every wrong sentence, a number written as a word, or a real number under the wrong label.
- The fault check is a short word list in English with a little Hindi. If it misses a word, the agent asks what is wrong with the item. If someone lies about a fault, only the person who approves can catch it.
- The eval cases were written while building the agent, so expect lower scores on tickets it has never seen.
- The model never reads order notes. If a note holds a useful fact, like a cracked screen, the person must type it into the ticket.
- Refunds are for a whole order, not for some of its items.
- Google may use free-tier prompts to improve its products. All names and orders here are made up.

Built with an AI coding assistant (Claude Code), which the brief allows.
