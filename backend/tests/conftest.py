import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["DB_PATH"] = str(Path(tempfile.mkdtemp()) / "test.db")
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-123"
os.environ["GROQ_API_KEY"] = ""
os.environ["ORDER_STEP_SECONDS"] = "3600"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture(scope="session")
def client():
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def make_user(client):
    def make(diet="nonveg", allergens=(), city="Bengaluru", budget=5000):
        r = client.post("/api/eval/token", json={"diet": diet, "allergens": list(allergens),
                                                  "city": city, "budget": budget})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}
    return make


@pytest.fixture
def chat(client):
    def say(headers, message, extra=None):
        r = client.post("/api/chat", json={"message": message}, headers={**headers, **(extra or {})})
        assert r.status_code == 200, r.text
        events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
        return "".join(e["delta"] for e in events if e["type"] == "text"), events
    return say


def find_dish(predicate, city="Bengaluru", open_=True):
    """A real dataset dish matching a predicate, so tests never depend on invented records."""
    from app import db
    with db.read() as c:
        rows = c.execute("SELECT d.* FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
                         "WHERE r.city=? AND r.is_open=? ORDER BY d.id", (city, int(open_))).fetchall()
    for row in rows:
        if predicate({**dict(row), "allergens": json.loads(row["allergens"])}):
            return dict(row)
    raise AssertionError("no matching dish in dataset")
