"""SQLite access. Every visitor works on a private copy of the demo data.

`escalate` and `save_message` never commit. The caller groups writes with `with db:`.
"""

import json
import sqlite3
import tempfile
import threading
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from app import policy
from app.rules import REVIEW_REFUND_DAYS, TODAY, Order

SESSIONS = Path(tempfile.gettempdir()) / "opsledger"
creating = threading.Lock()


def create(path):
    db = sqlite3.connect(path)
    db.executescript((Path(__file__).parent / "seed.sql").read_text("utf-8"))
    policy.load(db)
    db.commit()
    db.close()


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return closing(db)


def session(session_id):
    # shortcut: old session files stay until the host restarts, add a cleanup if the disk fills up
    path = SESSIONS / f"{session_id}.db"
    with creating:
        if not path.exists():
            SESSIONS.mkdir(exist_ok=True)
            create(path)
    return connect(path)


def load_order(db, order_id):
    row = db.execute(
        "SELECT *, (SELECT count(*) FROM order_facts past WHERE past.account_id = this.account_id "
        "AND past.refunded_on >= ?) AS recent_refunds FROM order_facts this WHERE id = ?",
        [str(TODAY - timedelta(days=REVIEW_REFUND_DAYS)), order_id],
    ).fetchone()
    return Order(**row) if row else None


def escalate(db, summary):
    """Open a case for a person, with the message that led to it. Returns the case number."""
    return db.execute("INSERT INTO escalations (ticket, summary) VALUES "
                      "((SELECT content FROM messages WHERE role = 'user' ORDER BY id DESC LIMIT 1), ?)",
                      [summary]).lastrowid


def save_message(db, role, content, kind="", trace=()):
    db.execute("INSERT INTO messages (role, content, kind, trace) VALUES (?, ?, ?, ?)",
               [role, content, kind, json.dumps(trace, ensure_ascii=False)])


def load_messages(db):
    return [{**dict(row), "trace": json.loads(row["trace"])}
            for row in db.execute("SELECT role, content, kind, trace FROM messages ORDER BY id")]
