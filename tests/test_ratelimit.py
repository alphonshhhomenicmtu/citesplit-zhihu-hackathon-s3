"""Public live-demo abuse guard on POST /api/run; no network."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app as server


def test_window_blocks_then_recovers():
    limiter = server.RateLimiter(2, window_s=60)
    assert limiter.allow("a", 0) and limiter.allow("a", 1)
    assert not limiter.allow("a", 2)
    assert limiter.allow("b", 2)            # other clients unaffected
    assert limiter.allow("a", 61.5)         # oldest hit left the window


def test_zero_disables_limit():
    limiter = server.RateLimiter(0)
    assert all(limiter.allow("a", t) for t in range(100))


def test_client_table_is_bounded():
    limiter = server.RateLimiter(5, window_s=60, max_clients=2)
    assert limiter.allow("a", 0) and limiter.allow("b", 0)
    assert not limiter.allow("c", 1)        # table full, all entries fresh
    assert limiter.allow("c", 120)          # idle entries evicted


def test_api_run_returns_429_after_quota(monkeypatch):
    monkeypatch.setattr(server, "limiter", server.RateLimiter(2))
    client = TestClient(server.app)
    codes = [client.post("/api/run", json={"caseId": "tax"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    blocked = client.post("/api/run", json={"caseId": "tax"})
    assert blocked.headers["retry-after"] == "60"
    # Read-only endpoints stay open so the page can still load.
    assert client.get("/api/cases").status_code == 200


@pytest.mark.parametrize("trust,expected", [("1", "203.0.113.7"), ("", "testclient")])
def test_forwarded_for_only_trusted_behind_proxy(monkeypatch, trust, expected):
    monkeypatch.setenv("CITESPLIT_TRUST_PROXY", trust)
    seen = []
    monkeypatch.setattr(server, "limiter", type("L", (), {"allow": lambda self, key: seen.append(key) or True})())
    TestClient(server.app).post("/api/run", json={"caseId": "tax"},
                                headers={"X-Forwarded-For": "203.0.113.7, 10.0.0.1"})
    assert seen == [expected]
