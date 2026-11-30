import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as server


@pytest.fixture(autouse=True)
def fresh_rate_limiter(monkeypatch):
    """Each test starts with an empty per-client window."""
    monkeypatch.setattr(server, "limiter", server.RateLimiter(20))
