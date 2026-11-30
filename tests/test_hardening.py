"""Adversarial adapter, failover, evidence and API regressions; no network."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app as server
from zhihu_s3 import pipeline as p
from zhihu_s3 import retriever as cli
from zhihu_s3.corpus import case_by_id


@pytest.fixture(autouse=True)
def isolate_cli(monkeypatch):
    monkeypatch.delenv("ZHIHU_RETRIEVER_MODE", raising=False)
    monkeypatch.setattr(cli, "_default_cli", cli.ZhihuCLI())


@pytest.fixture
def client():
    return TestClient(server.app)


def result(text, stance="support", **extra):
    return {"text": text, "stance": stance, "title": "示例", "url": "https://www.zhihu.com/question/1", **extra}


def executable(tmp_path, code):
    file = tmp_path / "fixture-cli"
    file.write_text("#!" + sys.executable + "\n" + code, encoding="utf-8")
    file.chmod(0o700)
    return str(file)


@pytest.mark.parametrize("envelope", [
    lambda rows: rows, lambda rows: {"items": rows}, lambda rows: {"results": rows},
    lambda rows: {"data": {"items": rows}}, lambda rows: {"data": rows},
])
def test_transport_accepts_explicit_result_envelopes(envelope):
    hits = [result("跨境证据")]
    assert cli.decode_results(json.dumps(envelope(hits)).encode(), 0) == hits


@pytest.mark.parametrize("raw,code", [
    (b"", "invalid-output"), (b"<html>error</html>", "invalid-output"),
    (b"\xff", "invalid-output"), (b"null", "invalid-output"), (b"12", "invalid-output"),
    (b'{"items":{}}', "invalid-output"), (b'{"items":[NaN]}', "invalid-output"),
    (b'{"items":[],"items":[]}', "invalid-output"),
    (b'{"error":{"code":429,"message":"SYNTHETIC_PRIVATE"}}', "rate-limited"),
    (b'{"status_code":403}', "auth-required"),
    (b'{"ok":false,"items":[]}', "unavailable"),
])
def test_transport_rejects_malformed_or_error_payloads_without_provider_messages(raw, code):
    with pytest.raises(cli.RetrievalError) as caught:
        cli.decode_results(raw, 0)
    assert caught.value.code == code
    assert "SYNTHETIC_PRIVATE" not in str(caught.value)


@pytest.mark.parametrize("query", ["", "  ", "--help", "题目\x00", "题目\n", "a" * 501, "\ud800"])
def test_cli_rejects_unsafe_or_empty_argument_without_starting_process(query, monkeypatch):
    monkeypatch.setattr(cli, "_capture", lambda *_: pytest.fail("unexpected process"))
    with pytest.raises(cli.RetrievalError, match="invalid-query"):
        cli.search(query)


def test_real_fake_cli_accepts_unicode_and_inherits_not_echoes_token(tmp_path, monkeypatch):
    monkeypatch.setenv("ZHIHU_CLI_BIN", executable(tmp_path, """
import json, os, sys
assert sys.argv[1] == "search" and sys.argv[3] == "--json" and len(sys.argv) == 4
assert os.environ["ZHIHU_FIXTURE_TOKEN"] == "SYNTHETIC_PRIVATE"
print("debug SYNTHETIC_PRIVATE", file=sys.stderr)
print(json.dumps({"items": [{"id":"source","title":"知乎🔍","text":"摘录：" + sys.argv[2],
                            "stance":"support","url":"https://www.zhihu.com/question/10?secret=SYNTHETIC_PRIVATE"}]}))
"""))
    monkeypatch.setenv("ZHIHU_RETRIEVER_MODE", " zhihu-cli ")
    monkeypatch.setenv("ZHIHU_FIXTURE_TOKEN", "SYNTHETIC_PRIVATE")
    response = p.run_case("rag")
    assert response["source"] == "zhihu-cli"
    assert len(response["evidence"]) == 2
    assert all(row["stance"] == "unclassified" and "知乎🔍" == row["title"] for row in response["evidence"])
    assert all(row["source"] == "https://www.zhihu.com/question/10" for row in response["evidence"])
    assert all(claim["status"] == "unsupported" for claim in response["claims"])
    assert response["conflicts"] == []
    assert response["metrics"]["citationCoverage"] is None
    assert "SYNTHETIC_PRIVATE" not in json.dumps(response)


@pytest.mark.parametrize("code,script,deadline", [
    ("timeout", "import time; time.sleep(20)\n", 0.04),
    ("oversized-output", "import sys; sys.stdout.write('x' * 400000); sys.stdout.flush()\n", 3),
    ("unavailable", "import sys; print('SYNTHETIC_PRIVATE', file=sys.stderr); sys.exit(2)\n", 3),
])
def test_actual_process_timeout_output_bound_and_stderr_redaction(code, script, deadline, tmp_path, monkeypatch):
    monkeypatch.setenv("ZHIHU_CLI_BIN", executable(tmp_path, script))
    with pytest.raises(cli.RetrievalError) as caught:
        cli.search("测试", timeout_s=deadline)
    assert caught.value.code == code
    assert "SYNTHETIC_PRIVATE" not in str(caught.value)


def test_rate_limit_cooldown_suppresses_more_cli_spawns(monkeypatch):
    calls = []

    def rate_limited(argv, timeout):
        calls.append((argv, timeout))
        return 1, b'{"code":"RATE_LIMITED","message":"SYNTHETIC_PRIVATE"}'

    monkeypatch.setattr(cli, "_capture", rate_limited)
    monkeypatch.setenv("ZHIHU_RETRIEVER_MODE", "zhihu-cli")
    for _ in range(2):
        output = p.run_case("tax")
        assert output["source"] == "offline-corpus-fallback"
        assert {row["fallbackReason"] for row in output["retrieval"]} == {"rate-limited"}
    assert len(calls) == 1


def test_cli_semaphore_fails_fast_instead_of_queuing(monkeypatch):
    adapter = cli.ZhihuCLI(concurrent=1)
    assert adapter._slots.acquire(blocking=False)
    monkeypatch.setattr(cli, "_capture", lambda *_: pytest.fail("spawn despite no available slot"))
    try:
        with pytest.raises(cli.RetrievalError, match="busy"):
            adapter.search("测试")
    finally:
        adapter._slots.release()


def test_missing_binary_degrades_api_to_offline_without_unhandled_errors(client, tmp_path, monkeypatch):
    monkeypatch.setenv("ZHIHU_RETRIEVER_MODE", "zhihu-cli")
    monkeypatch.setenv("ZHIHU_CLI_BIN", str(tmp_path / "nonexistent"))
    assert client.get("/api/health").json()["mode"] == "zhihu-cli-configured"
    response = client.post("/api/run", json={"caseId": "rail"})
    assert response.status_code == 200
    output = response.json()
    assert output["source"] == "offline-corpus-fallback"
    assert {item["fallbackReason"] for item in output["retrieval"]} == {"missing-cli"}
    assert {row["origin"] for row in output["evidence"]} == {"offline-corpus"}
    assert output["metrics"]["conflictRecall"] == 1.0


@pytest.mark.parametrize("empty", [[], None, {}, "not a list", [42, [], {"text": " \t "}]] )
def test_empty_or_unusable_plugin_data_has_explicit_fallback(empty):
    response = p.run_case("rag", lambda _: empty)
    assert response["source"] == "offline-corpus-fallback"
    assert all(row["fallbackReason"] in {"no-results", "invalid-output"} for row in response["retrieval"])


def test_failure_on_second_question_keeps_first_live_citations():
    calls = []

    def retrieve(query):
        calls.append(query)
        if len(calls) == 1:
            return [result("与原问题匹配的证据 🐈")]
        raise TimeoutError("SYNTHETIC_PRIVATE")

    output = p.run_case("rag", retrieve)
    assert len(calls) == 2 and output["source"] == "mixed"
    assert output["retrieval"][1]["fallbackReason"] == "timeout"
    assert output["claims"][0]["origin"] == "zhihu-cli"
    assert output["claims"][1]["origin"] == "offline-corpus"
    assert output["metrics"]["conflictRecall"] is None
    assert "SYNTHETIC_PRIVATE" not in json.dumps(output)


def test_conflicting_annotations_for_same_excerpt_do_not_create_split():
    response = p.run_case("rail", lambda _: [
        result("Quote 之一", id="x"), result("ＱＵＯＴＥ   之一", "oppose", id="y"),
    ])
    assert len(response["evidence"]) == 2
    assert not response["conflicts"]
    assert all(row["stance"] == "unclassified" for row in response["evidence"])
    assert all(not c["citations"] for c in response["claims"])


def test_representative_quote_is_the_actually_annotated_excerpt():
    response = p.run_case("rail", lambda _: [
        result("Unannotated excerpt", None, id="same"),
        result("Annotated support excerpt", "support", id="same"),
    ])
    assert all(row["text"] == "Annotated support excerpt" for row in response["evidence"])
    assert all(c["status"] == "supported" for c in response["claims"])


def test_one_sided_opposition_is_not_a_contradiction():
    response = p.run_case("rail", lambda _: [result("明确反对", "oppose")])
    assert [c["status"] for c in response["claims"]] == ["opposed", "opposed"]
    assert not response["conflicts"]
    assert "现有摘录反对" in response["report"]


def test_unrecognized_stances_do_not_turn_into_support():
    response = p.run_case("rail", lambda _: [result("未知立场", ["support"]), result("相关摘录", "agree")])
    assert response["source"] == "zhihu-cli" and not response["conflicts"]
    assert all(c["status"] == "unsupported" for c in response["claims"])


def test_same_remote_id_is_scoped_and_all_citations_resolve_to_exact_claim():
    response = p.run_case("rail", lambda query: [
        result(query + "，支持。", "support", id='x"] <tag>'),
        result(query + "，反对。", "oppose", id="opposition"),
        result("Other claim", "support", subquestionId="other"),
    ])
    by_id = {row["id"]: row for row in response["evidence"]}
    assert len(by_id) == len(response["evidence"]) == 4
    assert "x\"]" not in response["report"]
    for claim, split in zip(response["claims"], response["conflicts"]):
        citations = claim["citations"]
        assert citations == split["for"] + split["against"]
        assert all(by_id[c]["subquestionId"] == claim["subquestionId"] for c in citations)
        assert all(by_id[c]["stance"] == "support" for c in split["for"])
        assert all(by_id[c]["stance"] == "oppose" for c in split["against"])
        assert all("[" + c + "]" in response["report"] for c in citations)


def test_control_and_bad_utf8_surrogates_removed_but_chinese_and_tags_preserved():
    output = p.run_case("tax", lambda _: [
        {"id": "]<span>", "text": "原文🧪\x00\ud800\u202e <b>标签</b>", "title": "书·引用",
         "url": "https://user:SYNTHETIC_PRIVATE@zhihu.com/question/1", "stance": "support"},
    ])
    assert all(row["text"] == "原文🧪 <b>标签</b>" for row in output["evidence"])
    assert all(row["source"] == "知乎检索" for row in output["evidence"])
    json.dumps(output, ensure_ascii=False).encode("utf-8")


def test_plugin_iterable_is_bounded_and_never_reads_extra_entries():
    def endless(_):
        for n in range(cli.MAX_RESULTS):
            yield result(f"Distinct quote {n}", id=str(n))
        pytest.fail("provider stream exceeded limit")
    response = p.run_case("rag", endless)
    assert all(bucket["hitCount"] == cli.MAX_RESULTS for bucket in response["retrieval"])


@pytest.mark.parametrize("body,status", [
    ({}, 422), ({"caseId": ""}, 422), ({"caseId": "  "}, 422),
    ({"caseId": 2}, 422), ({"caseId": True}, 422), ({"caseId": None}, 422),
    ({"caseId": "rag", "query": "unexpected"}, 422),
    ({"caseId": "不存在🔍"}, 404), ({"caseId": "<b>标签</b>"}, 404),
])
def test_api_rejects_invalid_and_unknown_ids_without_reflection(client, body, status):
    response = client.post("/api/run", json=body)
    assert response.status_code == status
    assert response.json()["detail"] in {"invalid caseId", "unknown case"}
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("raw,content_type,status", [
    (b'{"caseId":', "application/json", 400),
    (b'{"caseId":"rag","caseId":"tax"}', "application/json", 400),
    (b'{"caseId":NaN}', "application/json", 400),
    (b"\xff", "application/json", 400),
    (b'{"caseId":"rag"}', "text/plain", 415),
    (b" " * 4097, "application/json", 413),
])
def test_api_bounds_and_validates_raw_json(client, raw, content_type, status):
    response = client.post("/api/run", content=raw, headers={"content-type": content_type})
    assert response.status_code == status


def test_stream_size_limit_does_not_trust_content_length(client):
    def chunks():
        yield b" " * 2500
        yield b" " * 2500
    response = client.post("/api/run", content=chunks(), headers={"content-type": "application/json"})
    assert response.status_code == 413


def test_app_sets_security_headers_and_offline_is_default(client):
    page = client.get("/")
    assert "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["x-content-type-options"] == "nosniff"
    assert 'role="status"' in page.text
    response = client.post("/api/run", json={"caseId": "housing"})
    assert response.json()["source"] == "offline-corpus"


def test_frontend_node_regression_suite():
    node = shutil.which("node")
    assert node, "Node.js is required for the browser-script regression suite"
    proc = subprocess.run([node, "--test", str(ROOT / "tests" / "frontend.test.cjs")],
                          cwd=ROOT, text=True, capture_output=True, timeout=15)
    assert proc.returncode == 0, proc.stdout + proc.stderr
