"""API tests with a stand-in planning service: login, roles, the Origin check and error messages."""
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from kplan import accounts, db
from kplan.api import create_app

PAGE = {"Origin": "http://localhost:3001"}


class FakeService:
    def __init__(self):
        self.state = {"status": "ready", "day": 3, "version": 1, "approvals": {}}
        self.subscribers = []
        self.submitted_by = None
        self.audits = []

    def snapshot(self):
        return {"day": 3, "version": 1, "approvals": []}

    def pending_approvals(self):
        return []

    def submit(self, user):
        self.submitted_by = user
        return {"accepted": True}

    def audit(self, user, action, detail=""):
        self.audits.append((user, action))

    def close(self):
        pass


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "planner.db")
    db.setup()
    accounts.add_user("viewer1", "viewer", "view-pass-123")
    accounts.add_user("planner1", "planner", "plan-pass-123")
    service = FakeService()
    with TestClient(create_app(service), base_url="http://localhost") as c:
        c.service = service
        yield c


def sign_in(client, name, password):
    return client.post("/api/auth/login", json={"username": name, "password": password}, headers=PAGE)


def test_wrong_password_is_rejected(client):
    reply = sign_in(client, "planner1", "nope")
    assert reply.status_code == 401
    assert reply.json()["detail"] == "Wrong user name or password."


def test_state_needs_login(client):
    assert client.get("/api/state").status_code == 401


def test_planner_can_submit(client):
    assert sign_in(client, "planner1", "plan-pass-123").status_code == 200
    assert client.get("/api/auth/me").json()["role"] == "planner"
    reply = client.post("/api/plan/submit", headers=PAGE)
    assert reply.status_code == 200 and client.service.submitted_by == "planner1"


def test_viewer_cannot_submit(client):
    sign_in(client, "viewer1", "view-pass-123")
    reply = client.post("/api/plan/submit", headers=PAGE)
    assert reply.status_code == 403
    assert client.service.submitted_by is None


def test_post_from_another_site_is_refused(client):
    sign_in(client, "planner1", "plan-pass-123")
    reply = client.post("/api/plan/submit", headers={"Origin": "https://evil.example"})
    assert reply.status_code == 403
    assert client.post("/api/plan/submit").status_code == 403


def test_logout_ends_the_session(client):
    sign_in(client, "planner1", "plan-pass-123")
    client.post("/api/auth/logout", headers=PAGE)
    assert client.get("/api/state").status_code == 401
