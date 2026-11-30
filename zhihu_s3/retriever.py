"""Bounded CLI transport for untrusted Zhihu search results."""

from __future__ import annotations

import json
import os
import selectors
import signal
import subprocess
import threading
import time
from typing import Any

MAX_OUTPUT = 256 * 1024
MAX_RESULTS = 24


class RetrievalError(Exception):
    """A stable, display-safe failure code. Never includes provider output."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise RetrievalError("timeout")
    return left


def _capture(argv: list[str], timeout_s: float) -> tuple[int, bytes]:
    deadline = time.monotonic() + timeout_s
    try:
        proc = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, start_new_session=True,
        )
    except FileNotFoundError:
        raise RetrievalError("missing-cli") from None
    except (OSError, ValueError):
        raise RetrievalError("unavailable") from None
    finished = False
    try:
        buf = bytearray()
        assert proc.stdout is not None
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while True:
                if not selector.select(_remaining(deadline)):
                    raise RetrievalError("timeout")
                chunk = os.read(proc.stdout.fileno(), min(16384, MAX_OUTPUT + 1 - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > MAX_OUTPUT:
                    raise RetrievalError("oversized-output")
        status = proc.wait(timeout=_remaining(deadline))
        finished = True
        return status, bytes(buf)
    except subprocess.TimeoutExpired:
        raise RetrievalError("timeout") from None
    except (OSError, ValueError):
        raise RetrievalError("unavailable") from None
    finally:
        if not finished:
            # Kill a child holding the pipe open as well as the CLI itself.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.wait(timeout=0.2)
            except (subprocess.TimeoutExpired, OSError):
                pass
        if proc.stdout is not None:
            proc.stdout.close()


def _bad_constant(_value: str):
    raise ValueError("invalid JSON constant")


def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate property")
        out[key] = value
    return out


def decode_results(raw: bytes, returncode: int) -> list[dict[str, Any]]:
    try:
        if len(raw) > MAX_OUTPUT:
            raise RetrievalError("oversized-output")
        payload = json.loads(raw.decode("utf-8-sig"), parse_constant=_bad_constant, object_pairs_hook=_unique_pairs)
    except (UnicodeError, ValueError, RecursionError):
        raise RetrievalError("unavailable" if returncode else "invalid-output") from None
    if isinstance(payload, dict):
        info = payload.get("error")
        meta = info if isinstance(info, dict) else {}
        codes = (payload.get("code"), payload.get("status"), payload.get("status_code"),
                 meta.get("code"), meta.get("status"), meta.get("status_code"), meta.get("type"))
        tokens = {str(code).strip().lower().replace("-", "_") for code in codes
                  if isinstance(code, (str, int)) and not isinstance(code, bool)}
        if tokens & {"429", "rate_limited", "rate_limit", "rate_limit_exceeded", "rate_limit_error", "too_many_requests"}:
            raise RetrievalError("rate-limited")
        if tokens & {"401", "403", "unauthorized", "forbidden"}:
            raise RetrievalError("auth-required")
        if returncode or info or payload.get("ok") is False or payload.get("success") is False or any(
            code.isdecimal() and 400 <= int(code[:4]) < 600 for code in tokens
        ):
            raise RetrievalError("unavailable")
        data = payload.get("data", payload)
        if isinstance(data, dict):
            payload = data.get("items", data.get("results"))
        else:
            payload = data
    if returncode:
        raise RetrievalError("unavailable")
    if not isinstance(payload, list):
        raise RetrievalError("invalid-output")
    return payload[:MAX_RESULTS]


class ZhihuCLI:
    def __init__(self, concurrent: int = 2, cooldown_s: float = 30.0):
        self._slots = threading.BoundedSemaphore(concurrent)
        self._lock = threading.Lock()
        self._cooldown_until = 0.0
        self._cooldown_s = cooldown_s

    def search(self, query: str, timeout_s: float = 3.0) -> list[dict[str, Any]]:
        if not isinstance(query, str) or not query.strip() or len(query) > 500 or query.lstrip().startswith("-"):
            raise RetrievalError("invalid-query")
        if any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in query):
            raise RetrievalError("invalid-query")
        with self._lock:
            if self._cooldown_until > time.monotonic():
                raise RetrievalError("rate-limited")
        if not self._slots.acquire(blocking=False):
            raise RetrievalError("busy")
        try:
            cli_bin = os.environ.get("ZHIHU_CLI_BIN") or "zhihu-cli"
            # Preserve the launch shim contract. The process uses inherited
            # credentials; no token, subprocess stderr, or query enters errors.
            rc, raw = _capture([cli_bin, "search", query, "--json"], timeout_s)
            return decode_results(raw, rc)
        except RetrievalError as exc:
            if exc.code == "rate-limited":
                with self._lock:
                    self._cooldown_until = time.monotonic() + self._cooldown_s
            raise
        finally:
            self._slots.release()


_default_cli = ZhihuCLI()


def search(query: str, timeout_s: float = 3.0) -> list[dict[str, Any]]:
    return _default_cli.search(query, timeout_s)
