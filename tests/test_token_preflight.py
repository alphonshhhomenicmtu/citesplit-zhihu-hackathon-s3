"""Zero-leak token loading, Zhihu OpenAPI fallback, and graceful degradation tests; no external network."""

from __future__ import annotations

import http.server
import json
import os
import socketserver
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zhihu_s3 import pipeline as p
from zhihu_s3 import retriever as cli

SYNTH_TOKEN = "zhtest" + ("0" * 34)


@pytest.fixture(autouse=True)
def isolate_env(tmp_path, monkeypatch):
    for var in (
        "ZHIHU_RETRIEVER_MODE",
        "ZHIHU_CLI_BIN",
        "ZHIHU_TRANSPORT",
        "ZHIHU_ACCESS_SECRET",
        "ZHIHU_CLI_TOKEN",
        "ZHIHU_API_KEY",
        "ZHIHU_TOKEN_FILE",
        "ZHIHU_API_BASE_URL",
        "ZHIHU_RETRIEVE_TIMEOUT_S",
        "ZHIHU_STANCE_MODE",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(cli, "_default_cli", cli.ZhihuCLI())


def _write_token(home: Path, value: str, mode: int = 0o600) -> Path:
    cfg = home / ".config" / "zhihu-cli"
    cfg.mkdir(parents=True, exist_ok=True)
    cfg.chmod(0o700)
    token_path = cfg / "token"
    token_path.write_text(value + "\n", encoding="utf-8")
    token_path.chmod(mode)
    return token_path


class _MockServer:
    """Context manager running a single-test local HTTP stub on 127.0.0.1."""

    def __init__(self, handler_fn):
        self.handler_fn = handler_fn
        self.requests: list[dict] = []
        self._httpd = None
        self._thread = None

    def __enter__(self):
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                parsed = urlsplit(self.path)
                params = parse_qs(parsed.query)
                parent.requests.append({
                    "path": parsed.path,
                    "params": params,
                    "auth": self.headers.get("Authorization", ""),
                    "ts": self.headers.get("X-Request-Timestamp", ""),
                })
                status, body = parent.handler_fn(params, self.headers)
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except BrokenPipeError:
                    pass

            def log_message(self, format, *args):
                return

        class ReusableTCPServer(socketserver.ThreadingTCPServer):
            allow_reuse_address = True

        self._httpd = ReusableTCPServer(("127.0.0.1", 0), Handler)
        port = self._httpd.server_address[1]
        self.url = f"http://127.0.0.1:{port}/api/v1/content/zhihu_search"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


def test_loads_token_from_default_config_file_with_0600(tmp_path):
    _write_token(tmp_path, SYNTH_TOKEN, mode=0o600)
    loaded = cli.load_access_token()
    assert loaded == (SYNTH_TOKEN, "file:~/.config/zhihu-cli/token")
    status = cli.token_status()
    assert status == {"configured": True, "source": "file:~/.config/zhihu-cli/token", "length": 40, "error": None}
    assert SYNTH_TOKEN not in json.dumps(status)


def test_env_token_overrides_token_file(tmp_path, monkeypatch):
    _write_token(tmp_path, SYNTH_TOKEN, mode=0o600)
    env_tok = "envtok" + ("1" * 34)
    monkeypatch.setenv("ZHIHU_CLI_TOKEN", env_tok)
    loaded = cli.load_access_token()
    assert loaded == (env_tok, "env:ZHIHU_CLI_TOKEN")


@pytest.mark.skipif(os.name != "posix", reason="POSIX mode bits only")
def test_permissive_token_file_is_rejected_without_leaking_secret(tmp_path):
    _write_token(tmp_path, SYNTH_TOKEN, mode=0o644)
    with pytest.raises(cli.RetrievalError) as exc:
        cli.load_access_token()
    assert exc.value.code == "auth-required"
    assert SYNTH_TOKEN not in str(exc.value)
    status = cli.token_status()
    assert status["configured"] is False and status["error"] == "auth-required"
    assert SYNTH_TOKEN not in json.dumps(status)


@pytest.mark.parametrize("bad", ["short", "bad token with space" + "x" * 20, "bad;token" + "x" * 25])
def test_malformed_token_rejected_without_echo(tmp_path, bad):
    _write_token(tmp_path, bad, mode=0o600)
    with pytest.raises(cli.RetrievalError) as exc:
        cli.load_access_token()
    assert exc.value.code == "auth-required"
    assert bad not in str(exc.value)


def test_redact_token_scrubs_raw_encoded_and_header_forms():
    raw_msg = f"Authorization: Bearer {SYNTH_TOKEN}; token={SYNTH_TOKEN}"
    redacted = cli.redact_token(raw_msg, token=SYNTH_TOKEN)
    assert SYNTH_TOKEN not in redacted
    assert "[REDACTED]" in redacted


def test_decode_results_handles_zhihu_openapi_pascal_case_and_html():
    payload = {
        "Code": 0,
        "Message": "success",
        "Data": {
            "HasMore": True,
            "Items": [
                {
                    "ContentID": "998877",
                    "Title": "<em>首套房</em>认定规则<script>evil()</script>",
                    "ContentType": "answer",
                    "ContentText": "<p>本市名下无房，银行就是按<em>首套</em>利率批的。</p>",
                    "Url": "https://www.zhihu.com/question/123/answer/998877?utm_medium=openapi_platform&utm_source=abc",
                    "AuthorName": "知乎用户",
                    "VoteUpCount": 42,
                }
            ],
        },
    }
    rows = cli.decode_results(json.dumps(payload, ensure_ascii=False).encode("utf-8"), 0)
    assert len(rows) == 1
    assert rows[0]["id"] == "998877"
    assert rows[0]["title"] == "首套房认定规则"
    assert rows[0]["excerpt"] == "本市名下无房，银行就是按首套利率批的。"
    assert rows[0]["url"] == "https://www.zhihu.com/question/123/answer/998877"
    assert rows[0]["voteUpCount"] == 42


@pytest.mark.parametrize("payload,expected_code", [
    ({"Code": 20001, "Message": "Authorization failed", "Data": None}, "auth-required"),
    ({"Code": 42900, "Message": "Rate limit exceeded", "Data": None}, "rate-limited"),
    ({"Code": 10001, "Message": "Query is required", "Data": None}, "unavailable"),
])
def test_decode_results_maps_openapi_business_errors(payload, expected_code):
    with pytest.raises(cli.RetrievalError) as exc:
        cli.decode_results(json.dumps(payload).encode("utf-8"), 0)
    assert exc.value.code == expected_code


def test_decode_results_treats_null_items_on_code_zero_as_empty_list():
    raw = json.dumps({"Code": 0, "Message": "success", "Data": {"HasMore": False, "Items": None}}).encode()
    assert cli.decode_results(raw, 0) == []


def test_auto_openapi_fallback_end_to_end_when_cli_binary_absent(tmp_path, monkeypatch):
    _write_token(tmp_path, SYNTH_TOKEN, mode=0o600)

    def handler(params, headers):
        query = params.get("Query", [""])[0]
        items = [
            {
                "ContentID": "101",
                "Title": "支持摘录",
                "ContentText": f"<em>{query[:6]}</em> 本市名下无房且外地贷款结清后，可以重新按首套认定。",
                "Url": "https://www.zhihu.com/question/101/answer/1?utm_source=trace",
            },
            {
                "ContentID": "102",
                "Title": "反方摘录",
                "ContentText": f"{query[:6]} 征信未结清外地贷款时，深圳无房也不算首套，外地贷款结清不等于清零。",
                "Url": "https://www.zhihu.com/question/101/answer/2?utm_source=trace",
            },
        ]
        body = json.dumps({"Code": 0, "Message": "success", "Data": {"HasMore": False, "Items": items}}, ensure_ascii=False)
        return 200, body.encode("utf-8")

    with _MockServer(handler) as srv:
        monkeypatch.setenv("ZHIHU_RETRIEVER_MODE", "zhihu-cli")
        monkeypatch.setenv("ZHIHU_API_BASE_URL", srv.url)
        monkeypatch.setattr(cli, "_capture", lambda *_: (_ for _ in ()).throw(cli.RetrievalError("missing-cli")))
        out = p.run_case("housing")

    assert out["source"] == "zhihu-cli"
    assert len(srv.requests) == 2
    assert all(req["auth"] == f"Bearer {SYNTH_TOKEN}" for req in srv.requests)
    assert all(req["ts"].isdigit() for req in srv.requests)
    assert all("utm_source" not in row["source"] for row in out["evidence"])
    assert [c["status"] for c in out["claims"]] == ["contested", "contested"]
    assert SYNTH_TOKEN not in json.dumps(out, ensure_ascii=False)


def test_timeout_env_triggers_graceful_fallback_without_crashing(tmp_path, monkeypatch):
    _write_token(tmp_path, SYNTH_TOKEN, mode=0o600)

    def slow_handler(params, headers):
        time.sleep(0.4)
        return 200, b'{"Code":0,"Message":"success","Data":{"Items":[]}}'

    with _MockServer(slow_handler) as srv:
        monkeypatch.setenv("ZHIHU_RETRIEVER_MODE", "zhihu-cli")
        monkeypatch.setenv("ZHIHU_TRANSPORT", "openapi")
        monkeypatch.setenv("ZHIHU_API_BASE_URL", srv.url)
        monkeypatch.setenv("ZHIHU_RETRIEVE_TIMEOUT_S", "0.05")
        t0 = time.perf_counter()
        out = p.run_case("rag")
        elapsed = time.perf_counter() - t0

    assert out["source"] == "offline-corpus-fallback"
    assert {row["fallbackReason"] for row in out["retrieval"]} == {"timeout"}
    assert out["metrics"]["conflictRecall"] == 1.0
    assert elapsed < 1.5
    assert SYNTH_TOKEN not in json.dumps(out, ensure_ascii=False)


def test_openapi_429_triggers_cooldown_and_graceful_fallback(tmp_path, monkeypatch):
    _write_token(tmp_path, SYNTH_TOKEN, mode=0o600)

    def throttled(params, headers):
        return 429, b'{"Code":429,"Message":"Too many requests"}'

    with _MockServer(throttled) as srv:
        monkeypatch.setenv("ZHIHU_RETRIEVER_MODE", "zhihu-cli")
        monkeypatch.setenv("ZHIHU_TRANSPORT", "openapi")
        monkeypatch.setenv("ZHIHU_API_BASE_URL", srv.url)
        first = p.run_case("tax")
        second = p.run_case("tax")

    assert first["source"] == "offline-corpus-fallback"
    assert second["source"] == "offline-corpus-fallback"
    assert {r["fallbackReason"] for r in first["retrieval"]} == {"rate-limited"}
    assert len(srv.requests) == 1


def test_openapi_20001_auth_error_degrades_cleanly_without_token_leak(tmp_path, monkeypatch):
    _write_token(tmp_path, SYNTH_TOKEN, mode=0o600)

    def auth_fail(params, headers):
        return 200, b'{"Code":20001,"Message":"Authorization failed","Data":null}'

    with _MockServer(auth_fail) as srv:
        monkeypatch.setenv("ZHIHU_RETRIEVER_MODE", "zhihu-cli")
        monkeypatch.setenv("ZHIHU_TRANSPORT", "openapi")
        monkeypatch.setenv("ZHIHU_API_BASE_URL", srv.url)
        out = p.run_case("tax")

    assert out["source"] == "offline-corpus-fallback"
    assert {r["fallbackReason"] for r in out["retrieval"]} == {"auth-required"}
    assert SYNTH_TOKEN not in json.dumps(out, ensure_ascii=False)


def test_non_https_remote_api_url_is_rejected(tmp_path, monkeypatch):
    _write_token(tmp_path, SYNTH_TOKEN, mode=0o600)
    monkeypatch.setenv("ZHIHU_TRANSPORT", "openapi")
    monkeypatch.setenv("ZHIHU_API_BASE_URL", "http://example.com/api/v1/content/zhihu_search")
    with pytest.raises(cli.RetrievalError, match="unavailable"):
        cli.search("测试查询")


def test_oversized_openapi_response_is_bounded(tmp_path, monkeypatch):
    _write_token(tmp_path, SYNTH_TOKEN, mode=0o600)

    def huge(params, headers):
        return 200, b"x" * (cli.MAX_OUTPUT + 4096)

    with _MockServer(huge) as srv:
        monkeypatch.setenv("ZHIHU_TRANSPORT", "openapi")
        monkeypatch.setenv("ZHIHU_API_BASE_URL", srv.url)
        with pytest.raises(cli.RetrievalError, match="oversized-output"):
            cli.search("测试查询")
