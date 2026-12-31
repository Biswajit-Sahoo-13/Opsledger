# OpsLedger

An AI agent that resolves refund tickets for an e-commerce operations team. It answers from policy documents, lets code work out every rupee, and moves money only after a person clicks Approve.

| | |
|---|---|
| **Live app** | https://opsledger-production-7f729c8b.up.railway.app/ (the first visit starts a one-minute tour, which you can skip) |
| **Walkthrough video** | [Watch it on Google Drive](https://drive.google.com/file/d/1rWCJ0iJrq5Xt5KZp2oXs4WIxOIqpvmb1/view) (2 minutes, with captions) |
| **Tests** | 40 of 40 cases on the real model, 1.5 s median reply, $0.0013 per ticket |

![Four tickets: a policy conflict, an attack in an order note, a payment that fails twice, a refund that never goes through](docs/demo.gif)

**In short**

1. **Code decides.** The model turns a ticket into one typed request. `app/rules.py` applies the policy and does the maths.
2. **Money moves once.** Only a person's click starts a refund. A `UNIQUE` key in the database stops a second one, even when three clicks arrive at the same moment.
3. **Order notes never reach the model.** The three prompt injections in the demo data have nothing to steer.
4. **It says "I don't know".** If no document has the answer, a person gets a case.

**Contents:** [Results](#results) · [How it works](#how-it-works) · [Orders to try](#orders-to-try) · [Decisions](#decisions-and-why) · [Run it](#run-it) · [Post-mortem](#post-mortem) · [Limits](#limits)

## Results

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

**How it is measured**

- Every case is a real conversation with the model, run with `python -m evals.run`.
- Code scores it from the database: which refunds exist, which pop-ups are open, what the shipment says and which sections were cited.
- No model grades another model.
- Every message and step is in `evals/results/`.

**How to read the numbers**

- **It is one run, not a promise.** Three full runs on 31 December gave 40, 39 and 40, with a code change after each of the first two. The table shows the last one.
- **New tickets will score lower.** The cases were written while building the agent.
- **Part of the speed gain is not the design.** The first version used `gemini-3.1-flash-lite` first, on a day when Google's free tier hung more often. This version uses `gemini-3.5-flash-lite` first. The number of model calls does not depend on that.
- **Cost is at Google's paid prices.** The free tier costs nothing.

**What changed between the versions**

- First version: the model ran every step and wrote every reply. A refund request took 2.6 model calls on average. It is the first commit of this repository.
- This version: code fetches the order first and writes every answer about a refund. The average is 1.0.

**What changed after the last full run**

- "I don't know" is also added in the middle of a longer session.
- When a ticket asks two things at once, code still writes the refund part.
- "Please refund it" opens the pop-up even if the model only checks the order.
- The page has a new design.

The prompt and the tool descriptions did not change. `python -m evals.run --replay` sends the saved model calls through today's code, and all 40 cases still pass.

**What the evidence check is worth**

The two right columns are the same version, with `app/grounding.py` on and off. Without it, 9 of 47 replies broke its rules:

- 2 told the person to click a pop-up that was not open
- 3 more cited a source that does not exist
- 2 contained the model's own arithmetic
- 2 only repeated a number from the question, which is harmless

**Stretch items**

| Item | Where |
|---|---|
| Grounding check | `app/grounding.py` |
| Ablation study | The three columns in the table above |
| Trace view | "Trace" in the menu, or "View trace" under any reply |
| p50, p95, tokens and cost | The table above, and live at the top of the page |
| 35 cases or more | 40 cases in `evals/cases.json` |
| Hybrid search | Not done. See decision 12 |

## How it works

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

1. Code finds the order ID in the ticket and looks the order up. Without an order ID, it searches the policies.
2. The model reads the ticket and picks a typed call. No tool accepts an amount, a fee, a date or a tier.
3. `tools.py` checks the arguments.
4. `rules.py` decides and does the maths.
5. Code writes the answer. If the refund is allowed, the approval pop-up opens.
6. A person clicks Approve, and `refunds.py` moves the money once.

**Words used in the code**

- **Ticket:** one conversation.
- **Case:** a ticket passed to a person.
- **Action:** one refund waiting for one click.
- **Ledger:** the `refunds` table, which says what was really paid.

**Files**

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

## Orders to try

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

*Chaos Mode on ORD-5040: the refund times out three times, so the shipment is started again and a person gets a case.*

## Decisions, and why

### Money

1. **The model can ask for a refund but cannot make one.**
   - `request_refund` only opens the pop-up. The code that pays has its own HTTP route, and the model has no tool for it.
   - *Why:* even a perfect prompt injection ends at a pop-up that a person must read.
2. **One refund per order is a database rule.**
   - `refunds.order_id` and `refunds.idempotency_key` are both `UNIQUE`. The key is the approval's own ID.
   - *Why:* a double click, a retry and a second browser tab all end at the same row.
3. **When a refund fails, ask the ledger what happened.**
   - After the last try, `settle()` looks for the key in the ledger. If the refund is there, the job is done. If not, it starts the shipment again and opens a case.
   - *Why:* a timeout does not say whether the money moved. The same function finishes jobs that a server crash left half done.
4. **Opening a case needs no click.**
   - It changes no order and moves no money.
   - *Why:* telling a person should never wait.

### The model

5. **Code writes every answer about a refund.**
   - The model only says which order, which reason, and which words in the chat prove it. If the ticket also asks something else, the model answers only that.
   - *Why:* a refund ticket needs one model call, and no amount in the answer has passed through the model.
6. **The facts are fetched before the model is asked.**
   - Code looks up the order, or searches the policies if no order is named.
   - *Why:* in most tickets the first model call already has what it needs.
7. **The model only sees the calls that can work now.**
   - No order named: no order tools. Two searches used: only `reply` is left.
   - *Why:* a model that must call something, and has nothing useful to call, starts to guess.
8. **Order notes never reach the model.**
   - `customer_notes` stays out of every prompt. The page shows it to the person, marked as untrusted.
   - *Why:* an attack that the model never reads cannot steer it. `tests/test_agent.py` checks all three seeded attacks.
9. **The reason must be quoted from the chat.**
   - Code checks that the quoted words are really there. For "defective", they must also describe a fault. The pop-up shows the quote.
   - *Why:* the reason is the only judgement the model makes, so it is the best target for an attack.
10. **A reply that the model writes is checked before anyone sees it.**
    - Every source must be a section the model has read. Every number must be in that section or in a tool result. What the person types is not evidence.
    - Sentences like "I have approved the refund" are blocked when they are not true.
    - *Why:* a wrong reply goes back to the model with the reason, not to the person.

### Search

11. **A rule never arrives without its exceptions.**
    - Every exception names the rule it changes. When search finds a rule, code adds each section that names it.
    - *Why:* the model cannot quote the old 30 days without seeing the addendum next to it.
12. **Keyword search, not a vector index.**
    - On 26 everyday questions it found the right section 16 times with the raw question, 21 times when the model wrote the query, and 24 times when the model could also see the section headings.
    - *Why:* one extra line in `app/tools.py` was enough. `python -m evals.search` repeats the test.

### The demo

13. **A slow model is skipped.**
    - After 6 seconds the next model in `MODELS` (`app/agent.py`) takes over.
    - *Why:* on the free Gemini tier some calls hang.
14. **The demo date is fixed at 31 December 2026.**
    - *Why:* return windows depend on the date. With a real clock, every example and every eval would go stale within weeks.
15. **Every visitor gets a private copy of the data.**
    - "Start over" makes a fresh copy.
    - *Why:* two reviewers can refund the same order without seeing each other's changes.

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

**1. Install and start**

```
python -m venv .venv
.venv\Scripts\activate            # Linux and macOS: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # Linux and macOS: cp. Then put your key in .env
uvicorn app.main:app              # http://localhost:8000
```

**2. Test**

```
python -m evals.run               # all 40 cases against the real model
python -m evals.run --replay      # the same 40 from the saved model calls: 15 seconds, no quota
python -m pytest                  # rules, money code and agent loop, no key needed
```

- The free Gemini tier allows about 15 calls a minute, so the runner waits between cases.
- A full run takes about 5 minutes and about 65 of the 500 free calls per model and day.

### Switching the AI provider

This demo uses Google's Gemini API because its free tier is enough for a demo. For real use, a faster or cheaper provider may fit better.

1. Put the new key and address in `.env`. The provider must use the OpenAI-compatible format.
2. Change the model names and prices in `app/agent.py`. The rules, the refund code and the evals stay the same.
3. Compare before switching: `python -m evals.run --model NAME` runs the same 40 cases and prints the pass rate, reply time and tokens.

- **Needed:** forced tool calls (`tool_choice="required"`) and the `reasoning_effort` setting.
- **One candidate is DeepSeek.** It has not been tested here, so its speed and quality for this task are unknown.

| Price per million tokens, 31 December 2026 | Input | Output |
|---|---|---|
| `gemini-3.5-flash-lite` (used here) | $0.30 | $2.50 |
| `deepseek-flash` | $0.15 to $0.30 | $0.60 to $1.20 |

## Post-mortem

### 1. The agent never said "I don't know"

**What happened:**

- On 30 December, the first version scored 39 of 40, failing `unknown-6`.
- A customer asked to swap a shirt for a larger size.
- It opened a case, but wrote "I cannot find any policy".

**Why:**

- The prompt asked for those words, but the model left them out.

**The fix:**

- I changed `finish()` in `app/agent.py` to add "I don't know."
- It skips an outage or a refund that a rule sends to a person.

**Result:**

- `unknown-6` has passed in every full run since.
- Last run: 40 of 40.
- `test_i_do_not_know_is_always_said` guards it.

**What I learned:**

- I put fixed words in code, not in a prompt.

### 2. The agent guessed orders nobody had named

**What happened:**

- The second run on 31 December scored 39 of 40, failing `unknown-8`.
- The customer asked "Is return pickup free for the customer?"
- Seven calls about unnamed orders hit 8 steps, and every refund request was refused.

**Why:**

- An earlier fix removed the search tool after two searches.
- The model had to call a tool, so that fix caused this failure.

**The fix:**

- I added `usable_tools()` in `app/agent.py` to hide order tools when no order is named.
- After two searches, only `reply` is left.

**Result:**

- Last run: 40 of 40.
- This question now takes 2 model calls, not 8.
- `test_the_model_only_sees_calls_that_can_work` guards it.

**What I learned:**

- I hid the tool, since a forced model cannot call one it never sees.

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
