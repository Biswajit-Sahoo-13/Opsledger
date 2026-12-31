import os
import shutil

import pytest

os.environ.setdefault("LLM_API_KEY", "not-used-in-tests")
os.environ.setdefault("LLM_BASE_URL", "http://localhost")
os.environ.setdefault("LLM_MODELS", "fake-model")

from app import refunds  # noqa: E402
from app.db import connect, create  # noqa: E402


@pytest.fixture(scope="session")
def seeded(tmp_path_factory):
    path = tmp_path_factory.mktemp("seeded") / "seeded.db"
    create(path)
    return path


@pytest.fixture
def path(seeded, tmp_path, monkeypatch):
    monkeypatch.setattr(refunds, "BACKOFF", 0)
    return shutil.copy(seeded, tmp_path / "test.db")


@pytest.fixture
def db(path):
    with connect(path) as db:
        yield db
