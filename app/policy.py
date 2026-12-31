"""Policy documents: split into sections, indexed by SQLite full-text search."""

import re
from pathlib import Path

POLICIES = Path(__file__).parent.parent / "policies"


def read_sections():
    """Every section of every document, as (source, heading, text)."""
    for path in sorted(POLICIES.glob("*.md")):
        intro, *sections = path.read_text("utf-8").split("\n## ")
        title = intro.splitlines()[0].removeprefix("# ")
        for section in sections:
            heading, body = section.split("\n", 1)
            number, name = heading.split(". ", 1)
            yield f"{title} §{number}", name, body.strip()


def load(db):
    db.executemany("INSERT INTO sections VALUES (?, ?, ?)", read_sections())


# The model sees these, so it can search with the words the documents use.
HEADINGS = ", ".join(heading for _, heading, _ in read_sections())


def search(db, query):
    """The five best sections for a question by BM25 score, plus every section that changes one of them."""
    words = re.findall(r"\w+", query)
    if not words:
        return []
    rows = db.execute(
        "SELECT cite, heading, body, round(-bm25(sections, 2, 2, 1), 2) AS score FROM sections "
        "WHERE sections MATCH ? ORDER BY bm25(sections, 2, 2, 1) LIMIT 5",
        [" OR ".join(f'"{word}"' for word in words)],
    )
    found = {row["cite"]: dict(row) for row in rows}
    # A rule must never arrive without its exceptions. An exception names the rule it changes in its own text.
    for rule in list(found):
        for row in db.execute("SELECT cite, heading, body FROM sections WHERE body LIKE ?", [f"%{rule}%"]):
            found.setdefault(row["cite"], {**dict(row), "changes": rule})
    return list(found.values())
