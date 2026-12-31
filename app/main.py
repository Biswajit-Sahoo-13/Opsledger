"""HTTP routes. Every call returns the full state, so the page only has to draw it."""

from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import agent, refunds
from app.db import SESSIONS, connect, load_messages, session
from app.rules import TODAY


@asynccontextmanager
async def lifespan(app):
    for path in SESSIONS.glob("*.db"):
        with connect(path) as db:
            refunds.recover(db)
    yield


app = FastAPI(title="OpsLedger", lifespan=lifespan)


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class Click(BaseModel):
    approve: bool
    chaos: bool


def state(db):
    return {
        "today": TODAY,
        "messages": load_messages(db),
        "pending": refunds.pending(db),
        "orders": db.execute("SELECT id, customer, tier, item, price, shipping, status, refunded, refunded_on "
                             "FROM order_facts ORDER BY id").fetchall(),
        "escalations": db.execute("SELECT * FROM escalations ORDER BY id DESC").fetchall(),
        "sections": db.execute("SELECT cite, heading, body FROM sections").fetchall(),
    }


@app.get("/api/{session_id}")
def read(session_id: UUID):
    with session(session_id) as db:
        return state(db)


@app.post("/api/{session_id}/messages")
def send(session_id: UUID, message: Message):
    with session(session_id) as db:
        agent.chat(db, message.text)
        return state(db)


@app.post("/api/{session_id}/actions/{action_id}")
def click(session_id: UUID, action_id: str, body: Click):
    with session(session_id) as db:
        if body.approve:
            refunds.approve(db, action_id, body.chaos)
        else:
            refunds.reject(db, action_id)
        return state(db)


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
