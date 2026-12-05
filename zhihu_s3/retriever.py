"""Bounded CLI and Zhihu OpenAPI transport for untrusted Zhihu search results."""

from __future__ import annotations

import json
import math
import os
import re
import selectors
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

MAX_OUTPUT = 256 * 1024
MAX_RESULTS = 24
DEFAULT_OPENAPI_URL = "https://developer.zhihu.com/api/v1/content/zhihu_search"
DEFAULT_OPENAPI_COUNT = 10
TOKEN_ENV_VARS = ("ZHIHU_ACCESS_SECRET", "ZHIHU_CLI_TOKEN", "ZHIHU_API_KEY")
REDACTED = "[REDACTED]"

_UNSAFE_TOKEN_RE = re.compile(r"[\s\x00-\x1f\x7f;&|`$<>'\"\\]")
_SECRET_PATTERNS = (
    (re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|token|basic)\s+)([^\s,;\"']+)"), r"\1" + REDACTED),
    (re.compile(r"(?i)(bearer\s+)([A-Za-z0-9._~+/=-]{8,})"), r"\1" + REDACTED),
    (re.compile(r"(?i)((?:access[_-]?secret|api[_-]?key|zhihu[_-]?(?:cli[_-]?)?token|token|secret)\s*[:=]\s*['\"]?)([^\s,;\"'&]+)"), r"\1" + REDACTED),
)
_RATE_LIMIT_TOKENS = {"429", "42900", "rate_limited", "rate_limit", "rate_limit_exceeded", "rate_limit_error", "too_many_requests"}
_AUTH_TOKENS = {"401", "403", "20001", "unauthorized", "forbidden", "auth_failed", "invalid_token"}


class RetrievalError(Exception):
    """A stable, display-safe failure code. Never includes provider output or secrets."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _HTMLTextExtractor(HTMLParser):
    """Stdlib HTML-to-plain-text stripper that drops script/style blocks safely."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        if low in {"script", "style", "noscript"}:
            self._skip += 1
        elif self._skip == 0 and low in {"br", "p", "div", "li", "tr"}:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in {"script", "style", "noscript"} and self._skip > 0:
            self._skip -= 1
        elif self._skip == 0 and low in {"p", "div", "li", "tr"}:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip == 0 and data:
            self._parts.append(data)

    def text(self) -> str:
        raw = "".join(self._parts)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        return "\n".join(line for line in lines if line).strip()


def _strip_html(value: Any) -> str:
    if not isinstance(value, str) or not value:
        return ""
    if "<" not in value and "&" not in value:
        return value.strip()
    parser = _HTMLTextExtractor()
    parser.feed(value)
    parser.close()
    return parser.text()


def _clean_openapi_url(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    val = raw.strip()
    if not val:
        return ""
    try:
        parts = urllib.parse.urlsplit(val)
    except ValueError:
        return ""
    if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username or parts.password:
        return ""
    # Strip tracking query params (utm_medium/utm_source) to yield canonical Zhihu URLs.
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def redact_token(text: Any, token: str | None = None) -> str:
    """Scrub any explicit secret or credential pattern from diagnostic text."""
    if text is None:
        return ""
    scrubbed = str(text)
    if token:
        scrubbed = scrubbed.replace(token, REDACTED)
        encoded = urllib.parse.quote(token, safe="")
        if encoded and encoded != token:
            scrubbed = scrubbed.replace(encoded, REDACTED)
    for pattern, repl in _SECRET_PATTERNS:
        scrubbed = pattern.sub(repl, scrubbed)
    return scrubbed


def resolve_timeout_s(default_s: float = 3.0) -> float:
    """Read optional ZHIHU_RETRIEVE_TIMEOUT_S as a positive finite float."""
    raw = os.environ.get("ZHIHU_RETRIEVE_TIMEOUT_S", "").strip()
    if not raw:
        return default_s
    try:
        value = float(raw)
    except ValueError:
        return default_s
    if not math.isfinite(value) or value <= 0.0:
        return default_s
    return min(max(value, 0.001), 30.0)


def default_token_path() -> Path:
    override = os.environ.get("ZHIHU_TOKEN_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "zhihu-cli" / "token"


def _validate_token(raw: str) -> str:
    token = raw.strip()
    if not (16 <= len(token) <= 512) or _UNSAFE_TOKEN_RE.search(token):
        raise RetrievalError("auth-required")
    return token


def load_access_token(*, token_file: Path | None = None) -> tuple[str, str] | None:
    """Load Zhihu Access Secret from env vars or restricted ~/.config/zhihu-cli/token.

    Never includes any secret character in exceptions or return metadata.
    Returns (token, source_label) or None when no credential is configured.
    """
    for var in TOKEN_ENV_VARS:
        raw_env = os.environ.get(var)
        if raw_env is not None and raw_env.strip():
            return _validate_token(raw_env), f"env:{var}"

    path = Path(token_file).expanduser() if token_file is not None else default_token_path()
    try:
        if not path.exists():
            return None
        if not path.is_file():
            raise RetrievalError("auth-required")
        st = path.stat()
        if os.name == "posix" and (st.st_mode & 0o077) != 0:
            raise RetrievalError("auth-required")
        with path.open("r", encoding="utf-8") as fh:
            raw_file = fh.read(4096)
    except RetrievalError:
        raise
    except (OSError, UnicodeError):
        raise RetrievalError("auth-required") from None

    if not raw_file.strip():
        return None
    label = "file:~/.config/zhihu-cli/token" if token_file is None and not os.environ.get("ZHIHU_TOKEN_FILE") else "file:configured"
    return _validate_token(raw_file), label


def token_status(*, token_file: Path | None = None) -> dict[str, Any]:
    """Return non-sensitive token configuration status (zero secret characters)."""
    try:
        loaded = load_access_token(token_file=token_file)
    except RetrievalError as exc:
        return {"configured": False, "source": None, "length": 0, "error": exc.code}
    if loaded is None:
        return {"configured": False, "source": None, "length": 0, "error": None}
    token, source = loaded
    return {"configured": True, "source": source, "length": len(token), "error": None}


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


def _resolve_openapi_url() -> str:
    raw = os.environ.get("ZHIHU_API_BASE_URL", "").strip() or DEFAULT_OPENAPI_URL
    try:
        parts = urllib.parse.urlsplit(raw)
    except ValueError:
        raise RetrievalError("unavailable") from None
    is_local_http = parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost"}
    if (parts.scheme != "https" and not is_local_http) or not parts.hostname or parts.username or parts.password:
        raise RetrievalError("unavailable")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _fetch_openapi(query: str, timeout_s: float, *, count: int = DEFAULT_OPENAPI_COUNT) -> tuple[int, bytes]:
    loaded = load_access_token()
    if loaded is None:
        raise RetrievalError("auth-required")
    token, _source = loaded
    endpoint = _resolve_openapi_url()
    bounded_count = max(1, min(int(count), 20))
    url = f"{endpoint}?{urllib.parse.urlencode({'Query': query, 'Count': str(bounded_count)})}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-Timestamp": str(int(time.time())),
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "CiteSplit-ZhihuS3/0.3",
        },
        method="GET",
    )
    deadline = time.monotonic() + timeout_s
    try:
        with urllib.request.urlopen(req, timeout=_remaining(deadline)) as resp:
            status = int(getattr(resp, "status", 200))
            buf = bytearray()
            while True:
                _remaining(deadline)
                chunk = resp.read(min(16384, MAX_OUTPUT + 1 - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > MAX_OUTPUT:
                    raise RetrievalError("oversized-output")
            return (0 if 200 <= status < 300 else status), bytes(buf)
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 500))
        if code == 429:
            raise RetrievalError("rate-limited") from None
        if code in {401, 403}:
            raise RetrievalError("auth-required") from None
        try:
            body = exc.read(min(65536, MAX_OUTPUT))
        except Exception:
            body = b""
        return code, body
    except (TimeoutError, socket.timeout):
        raise RetrievalError("timeout") from None
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", None)
        if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(reason).lower():
            raise RetrievalError("timeout") from None
        raise RetrievalError("unavailable") from None
    except RetrievalError:
        raise
    except (OSError, ValueError) as exc:
        if "timed out" in str(exc).lower():
            raise RetrievalError("timeout") from None
        raise RetrievalError("unavailable") from None


def _bad_constant(_value: str):
    raise ValueError("invalid JSON constant")


def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate property")
        out[key] = value
    return out


def _normalize_openapi_item(item: Any) -> Any:
    if not isinstance(item, dict):
        return item
    if any(k in item for k in ("text", "excerpt", "snippet", "content")):
        return item
    if not any(k in item for k in ("ContentText", "Title", "ContentID", "Url", "Summary")):
        return item
    raw_id = item.get("ContentID") if item.get("ContentID") is not None else item.get("Id")
    normalized: dict[str, Any] = {
        "id": str(raw_id).strip() if raw_id is not None else "",
        "title": _strip_html(item.get("Title")),
        "url": _clean_openapi_url(item.get("Url")),
        "excerpt": _strip_html(item.get("ContentText") or item.get("Summary")),
    }
    if isinstance(item.get("ContentType"), str) and item["ContentType"].strip():
        normalized["contentType"] = item["ContentType"].strip()
    if isinstance(item.get("AuthorName"), str) and item["AuthorName"].strip():
        normalized["author"] = item["AuthorName"].strip()
    vote_up = item.get("VoteUpCount")
    if isinstance(vote_up, int) and not isinstance(vote_up, bool):
        normalized["voteUpCount"] = vote_up
    return normalized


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
        codes = (
            payload.get("code"), payload.get("Code"),
            payload.get("status"), payload.get("status_code"),
            meta.get("code"), meta.get("status"), meta.get("status_code"), meta.get("type"),
        )
        tokens = {str(code).strip().lower().replace("-", "_") for code in codes
                  if isinstance(code, (str, int)) and not isinstance(code, bool)}
        if tokens & _RATE_LIMIT_TOKENS:
            raise RetrievalError("rate-limited")
        if tokens & _AUTH_TOKENS:
            raise RetrievalError("auth-required")
        biz_code = payload.get("Code") if "Code" in payload else payload.get("code")
        biz_error = (
            isinstance(biz_code, int) and not isinstance(biz_code, bool) and biz_code not in {0, 200}
        ) or (
            isinstance(biz_code, str) and biz_code.strip() not in {"", "0", "200", "ok", "OK", "success", "SUCCESS"}
        )
        if biz_error:
            msg = str(payload.get("Message") or payload.get("message") or "").lower()
            if any(w in msg for w in ("rate", "limit", "quota", "too many", "限流", "频繁")):
                raise RetrievalError("rate-limited")
            if any(w in msg for w in ("auth", "token", "unauthorized", "forbidden", "权限", "鉴权")):
                raise RetrievalError("auth-required")
            raise RetrievalError("unavailable")
        if returncode or info or payload.get("ok") is False or payload.get("success") is False or any(
            code.isdecimal() and 400 <= int(code[:4]) < 600 for code in tokens
        ):
            raise RetrievalError("unavailable")
        if "Data" in payload:
            data = payload.get("Data")
        else:
            data = payload.get("data", payload)
        if isinstance(data, dict):
            if "Items" in data:
                payload = [] if data.get("Items") is None and biz_code in {0, "0"} else data.get("Items")
            else:
                payload = data.get("items", data.get("results"))
        else:
            payload = data
    if returncode:
        raise RetrievalError("unavailable")
    if not isinstance(payload, list):
        raise RetrievalError("invalid-output")
    return [_normalize_openapi_item(item) for item in payload[:MAX_RESULTS]]


class ZhihuCLI:
    def __init__(self, concurrent: int = 2, cooldown_s: float = 30.0):
        self._slots = threading.BoundedSemaphore(concurrent)
        self._lock = threading.Lock()
        self._cooldown_until = 0.0
        self._cooldown_s = cooldown_s

    def search(self, query: str, timeout_s: float | None = None, *, count: int = DEFAULT_OPENAPI_COUNT) -> list[dict[str, Any]]:
        if not isinstance(query, str) or not query.strip() or len(query) > 500 or query.lstrip().startswith("-"):
            raise RetrievalError("invalid-query")
        if any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in query):
            raise RetrievalError("invalid-query")
        effective_timeout = resolve_timeout_s(3.0) if timeout_s is None else float(timeout_s)
        if not math.isfinite(effective_timeout) or effective_timeout <= 0.0:
            raise RetrievalError("timeout")
        with self._lock:
            if self._cooldown_until > time.monotonic():
                raise RetrievalError("rate-limited")
        if not self._slots.acquire(blocking=False):
            raise RetrievalError("busy")
        try:
            transport = os.environ.get("ZHIHU_TRANSPORT", "auto").strip().lower()
            explicit_bin = os.environ.get("ZHIHU_CLI_BIN", "").strip()
            if transport in {"openapi", "http"}:
                rc, raw = _fetch_openapi(query, effective_timeout, count=count)
                return decode_results(raw, rc)
            if explicit_bin or transport == "cli":
                # Preserve the launch shim contract. The process uses inherited
                # credentials; no token, subprocess stderr, or query enters errors.
                rc, raw = _capture([explicit_bin or "zhihu-cli", "search", query, "--json"], effective_timeout)
                return decode_results(raw, rc)
            # Auto mode: prefer installed zhihu-cli binary; if absent and a Zhihu
            # Access Secret is configured in env or ~/.config/zhihu-cli/token,
            # transparently use the official Zhihu OpenAPI HTTPS endpoint.
            try:
                rc, raw = _capture(["zhihu-cli", "search", query, "--json"], effective_timeout)
            except RetrievalError as exc:
                if exc.code != "missing-cli":
                    raise
                if load_access_token() is None:
                    raise
                rc, raw = _fetch_openapi(query, effective_timeout, count=count)
            return decode_results(raw, rc)
        except RetrievalError as exc:
            if exc.code == "rate-limited":
                with self._lock:
                    self._cooldown_until = time.monotonic() + self._cooldown_s
            raise
        finally:
            self._slots.release()


_default_cli = ZhihuCLI()


def search(query: str, timeout_s: float | None = None, *, count: int = DEFAULT_OPENAPI_COUNT) -> list[dict[str, Any]]:
    return _default_cli.search(query, timeout_s, count=count)
