"""The HTTP routes. The model is replaced by a direct request for the order in the message."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import agent, db, main, refunds


@pytest.mark.parametrize("approve, refunded", [(True, 249900), (False, None)])
def test_money_moves_only_on_an_approving_click(tmp_path, monkeypatch, approve, refunded):
    monkeypatch.setattr(db, "SESSIONS", tmp_path)
    monkeypatch.setattr(main, "SESSIONS", tmp_path)
    monkeypatch.setattr(agent, "chat", lambda db, text: refunds.request(db, text, "no_longer_wanted", "changed their mind"))
    url = f"/api/{uuid4()}"
    with TestClient(main.app) as client:
        waiting = client.post(f"{url}/messages", json={"text": "ORD-1001"}).json()
        assert waiting["orders"][0]["refunded"] is None
        action_id = waiting["pending"][0]["id"]
        after = client.post(f"{url}/actions/{action_id}", json={"approve": approve, "chaos": False}).json()
    assert (after["orders"][0]["refunded"], after["pending"]) == (refunded, [])
