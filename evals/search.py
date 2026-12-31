"""Does search find the section that answers a question asked in everyday words?

    python -m evals.search    first with the raw question, then with the query the model writes for it
"""

import json
import tempfile
import time
from pathlib import Path

from app import agent, policy, tools
from app.db import connect, create

SEARCH = [spec for spec in tools.SPECS if spec["function"]["name"] == "search_policy"]


def ask_for_queries(question):
    messages = [{"role": "system", "content": agent.PROMPT}, {"role": "user", "content": question}]
    response = agent.client.with_options(max_retries=5).chat.completions.create(
        model=agent.MODELS[0], messages=messages, tools=SEARCH, tool_choice="required", reasoning_effort=agent.EFFORT)
    return [json.loads(call.function.arguments)["query"] for call in response.choices[0].message.tool_calls]


def main():
    questions = json.loads((Path(__file__).parent / "search.json").read_text("utf-8"))
    raw = written = 0
    with tempfile.TemporaryDirectory() as folder:
        create(Path(folder) / "search.db")
        with connect(Path(folder) / "search.db") as db:
            for question, cite in questions.items():
                raw += cite in [section["cite"] for section in policy.search(db, question)]
                queries = ask_for_queries(question)
                found = cite in [section["cite"] for query in queries for section in policy.search(db, query)]
                written += found
                if not found:
                    print("miss:", question, "->", queries)
                time.sleep(4)  # the free tier allows about 15 model calls a minute
    print(f"raw question {raw}/{len(questions)}, query written by {agent.MODELS[0]} {written}/{len(questions)}")


if __name__ == "__main__":
    main()
