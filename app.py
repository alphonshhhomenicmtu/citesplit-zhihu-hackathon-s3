"""Local CiteSplit API. Run python app.py and open http://127.0.0.1:8791/."""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from zhihu_s3.pipeline import list_cases, run_case
from zhihu_s3.rubric import FINAL, PRELIMINARY, REGISTER_URL, weight_sum

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
MAX_REQUEST_BYTES = 4096

app = FastAPI(title="对照台 CiteSplit", version="0.3.0")


class RateLimiter:
    """Per-client sliding window for POST /api/run on the public live demo.

    In-process only, which is enough for the single-container deployment in
    README. CITESPLIT_RATE_PER_MIN=0 disables it (local development).
    """

    def __init__(self, per_minute: int, window_s: float = 60.0, max_clients: int = 10000):
        self.per_minute, self.window_s, self.max_clients = per_minute, window_s, max_clients
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        if self.per_minute <= 0:
            return True
        now = time.monotonic() if now is None else now
        with self._lock:
            if key not in self._hits and len(self._hits) >= self.max_clients:
                # Drop idle clients first; refuse rather than grow without bound.
                for stale in [k for k, q in self._hits.items() if not q or now - q[-1] > self.window_s]:
                    del self._hits[stale]
                if len(self._hits) >= self.max_clients:
                    return False
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] > self.window_s:
                hits.popleft()
            if len(hits) >= self.per_minute:
                return False
            hits.append(now)
            return True


def _rate_from_env() -> int:
    raw = os.environ.get("CITESPLIT_RATE_PER_MIN", "20").strip()
    return int(raw) if raw.isdecimal() else 20


limiter = RateLimiter(_rate_from_env())


def _client_key(request: Request) -> str:
    # Only trust X-Forwarded-For when a known reverse proxy sets it.
    if os.environ.get("CITESPLIT_TRUST_PROXY") == "1":
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded[:64]
    return request.client.host if request.client else "unknown"


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    if request.method == "POST" and request.url.path == "/api/run" and not limiter.allow(_client_key(request)):
        return JSONResponse({"detail": "rate limited"}, status_code=429, headers={"Retry-After": "60"})
    return await call_next(request)


@app.middleware("http")
async def response_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate property")
        result[key] = value
    return result


def _invalid_constant(_name):
    raise ValueError("invalid JSON constant")


async def _case_id(request: Request) -> str:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(415, "expected application/json")
    length = request.headers.get("content-length")
    if length is not None:
        if not length.isascii() or not length.isdecimal():
            raise HTTPException(400, "invalid content length")
        if len(length) > 10 or int(length) > MAX_REQUEST_BYTES:
            raise HTTPException(413, "request body too large")
    raw = bytearray()
    try:
        async for chunk in request.stream():
            if len(chunk) > MAX_REQUEST_BYTES - len(raw):
                raise HTTPException(413, "request body too large")
            raw.extend(chunk)
    except ClientDisconnect:
        raise HTTPException(400, "request body interrupted") from None
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs, parse_constant=_invalid_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise HTTPException(400, "invalid JSON body") from None
    case_id = body.get("caseId") if isinstance(body, dict) else None
    if not isinstance(body, dict) or set(body) != {"caseId"} or not isinstance(case_id, str) or not (
        1 <= len(case_id) <= 64 and case_id.strip() == case_id and case_id.isprintable()
    ):
        raise HTTPException(422, "invalid caseId")
    return case_id


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "product": "对照台",
        "track": "AI × 知识与探索",
        "mode": "zhihu-cli-configured" if os.environ.get("ZHIHU_RETRIEVER_MODE", "").strip().lower() == "zhihu-cli"
        else "offline-corpus",
        "registerUrl": REGISTER_URL,
        "preliminaryWeights": weight_sum(PRELIMINARY),
        "finalWeights": weight_sum(FINAL),
    }


@app.get("/api/cases")
def cases() -> list[dict]:
    return list_cases()


@app.post("/api/run")
async def run(request: Request) -> dict:
    case_id = await _case_id(request)
    try:
        return await run_in_threadpool(run_case, case_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown case") from None


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB / "index.html")


@app.get("/docs/architecture.svg")
def architecture() -> FileResponse:
    return FileResponse(ROOT / "docs" / "architecture.svg", media_type="image/svg+xml")


app.mount("/static", StaticFiles(directory=str(WEB)), name="static")


if __name__ == "__main__":
    import uvicorn

    # HOST=0.0.0.0 only inside the container used for the public live demo.
    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8791")))
