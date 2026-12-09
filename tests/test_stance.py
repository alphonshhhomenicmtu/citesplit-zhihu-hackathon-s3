"""Live-search resilience: raw zhihu-cli snippets arrive with no stance label.

These tests feed realistic, unannotated snippets through a real subprocess
stand-in for zhihu-cli and check that the Verifier still produces honest,
traceable splits instead of collapsing to "不下结论" everywhere. No network.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from zhihu_s3 import pipeline as p
from zhihu_s3 import retriever as cli
from zhihu_s3 import stance
from zhihu_s3.corpus import CASES, PASSAGES, case_by_id

SUBS = {sub["id"]: sub for case in CASES for sub in case["subquestions"]}
FIRST = SUBS["sq-first"]

# Shaped like zhihu-cli search hits: title/url/excerpt, no stance field.
LIVE_HOUSING = {
    "本地没有住房，是否仍然按首套认定？": [
        {"id": 101, "title": "深圳首套认定问答", "url": "https://www.zhihu.com/question/101/answer/1",
         "excerpt": "我去年在深圳办的，本市名下无房、征信也没有贷款记录，银行就是按首套利率批的。"},
        {"id": 102, "title": "认房又认贷踩坑", "url": "https://www.zhihu.com/question/101/answer/2",
         "excerpt": "老家还有一笔没还完的房贷，深圳无房也不算首套，最后按二套利率批的。"},
        {"id": 103, "title": "无关回答", "url": "https://www.zhihu.com/question/101/answer/3",
         "excerpt": "推荐几家装修公司，价格都挺实在。"},
    ],
    "外地贷款已经结清，套数是否清零？": [
        {"id": 201, "title": "结清以后", "url": "https://zhuanlan.zhihu.com/p/201",
         "excerpt": "外地贷款结清后拿着结清证明，可以重新按首套申请，我上个月刚批。"},
        {"id": 202, "title": "结清不等于清零", "url": "https://zhuanlan.zhihu.com/p/202",
         "excerpt": "有的银行要求结清满半年，刚结清的外地贷款不会马上让套数清零。"},
    ],
}


def executable(tmp_path, payload):
    file = tmp_path / "fake-zhihu-cli"
    file.write_text("#!" + sys.executable + "\nimport json, sys\n"
                    f"DATA = json.loads({json.dumps(json.dumps(payload, ensure_ascii=False))})\n"
                    "print(json.dumps({'data': {'items': DATA.get(sys.argv[2], [])}}, ensure_ascii=False))\n",
                    encoding="utf-8")
    file.chmod(0o700)
    return str(file)


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.delenv("ZHIHU_RETRIEVER_MODE", raising=False)
    monkeypatch.delenv("ZHIHU_STANCE_MODE", raising=False)
    monkeypatch.setattr(cli, "_default_cli", cli.ZhihuCLI())


@pytest.fixture
def live_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("ZHIHU_RETRIEVER_MODE", "zhihu-cli")
    monkeypatch.setenv("ZHIHU_CLI_BIN", executable(tmp_path, LIVE_HOUSING))


# ---- classifier unit behaviour -------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("本市名下无房，银行就是按首套利率批的。", "support"),
    ("老家房贷没还完，深圳无房也不算首套。", "oppose"),
    ("推荐几家装修公司，价格都挺实在。", "unclassified"),          # off-topic
    ("本地没有住房，是否仍然按首套认定？", "unclassified"),          # question echoed back
    ("无房可以按首套。但有未结清贷款时不算首套。", "unclassified"),  # mixed cues -> human
    ("首套这个话题挺复杂的。", "unclassified"),                      # on topic, no cue
])
def test_classifier_is_conservative(text, expected):
    assert stance.classify(text, FIRST)["stance"] == expected


def test_inferred_stance_always_points_at_a_sentence_from_the_snippet():
    text = "先说背景。老家房贷没还完，深圳无房也不算首套。"
    result = stance.classify(text, FIRST)
    assert result == {"stance": "oppose", "basis": "lexical-cue", "span": "老家房贷没还完，深圳无房也不算首套。"}
    assert result["span"] in text


def test_classifier_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("ZHIHU_STANCE_MODE", "off")
    assert stance.classify("深圳无房也不算首套。", FIRST)["stance"] == "unclassified"


def test_frozen_corpus_self_check_matches_hand_labels():
    """Calibration only: the rules agree with all 20 hand labels on the frozen set.

    This is a sanity floor, not an accuracy claim for live Zhihu text.
    """
    agree = sum(stance.classify(row["text"], SUBS[row["subquestion_id"]])["stance"] == row["stance"]
                for row in PASSAGES)
    assert agree == len(PASSAGES) == 20


# ---- end to end through a real subprocess ----------------------------------

def test_live_unannotated_snippets_produce_traceable_splits(live_cli):
    out = p.run_case("housing")
    assert out["source"] == "zhihu-cli"
    assert [c["status"] for c in out["claims"]] == ["contested", "contested"]
    assert all(c["inferred"] for c in out["claims"])
    assert len(out["conflicts"]) == 2
    by_id = {row["id"]: row for row in out["evidence"]}
    for row in out["evidence"]:
        assert row["origin"] == "zhihu-cli"
        if row["stance"] == "unclassified":
            assert row["stanceBasis"] == "none" and row["stanceSpan"] == ""
        else:
            assert row["stanceBasis"] == "lexical-cue"
            assert row["stanceSpan"] and row["stanceSpan"] in row["text"]
    # The off-topic answer is retrieved and shown but never cited.
    junk = [row for row in out["evidence"] if "装修" in row["text"]]
    assert len(junk) == 1 and junk[0]["stance"] == "unclassified"
    assert all(junk[0]["id"] not in c["citations"] for c in out["claims"])
    for split in out["conflicts"]:
        assert all(by_id[i]["stance"] == "support" for i in split["for"])
        assert all(by_id[i]["stance"] == "oppose" for i in split["against"])
    assert "（规则判定）" in out["report"]
    # Live results never borrow the frozen-benchmark recall number.
    assert out["metrics"]["conflictRecall"] is None
    assert out["metrics"]["citationCoverage"] == 1.0


def test_live_run_is_deterministic(live_cli):
    strip = lambda o: {k: v for k, v in o.items() if k != "metrics"} | {
        "metrics": {k: v for k, v in o["metrics"].items() if k != "latencyMs"}}
    assert strip(p.run_case("housing")) == strip(p.run_case("housing"))


def test_self_declared_stance_from_cli_is_ignored_in_favour_of_the_text(tmp_path, monkeypatch):
    payload = {FIRST["text"]: [{"id": 1, "url": "https://www.zhihu.com/question/9", "stance": "support",
                                "excerpt": "深圳无房也不算首套，老家贷款没结清。"}]}
    monkeypatch.setenv("ZHIHU_RETRIEVER_MODE", "zhihu-cli")
    monkeypatch.setenv("ZHIHU_CLI_BIN", executable(tmp_path, payload))
    out = p.run_case("housing")
    first = out["claims"][0]
    assert first["origin"] == "zhihu-cli" and first["status"] == "opposed"
    # The second sub-question got no live hits and falls back with a reason.
    assert out["source"] == "mixed"
    assert out["retrieval"][1]["fallbackReason"] == "no-results"


def test_only_off_topic_live_hits_still_end_in_no_conclusion(tmp_path, monkeypatch):
    junk = [{"id": 7, "url": "https://www.zhihu.com/question/7", "excerpt": "推荐几家装修公司。"}]
    payload = {sub["text"]: junk for sub in case_by_id("housing")["subquestions"]}
    monkeypatch.setenv("ZHIHU_RETRIEVER_MODE", "zhihu-cli")
    monkeypatch.setenv("ZHIHU_CLI_BIN", executable(tmp_path, payload))
    out = p.run_case("housing")
    assert out["source"] == "zhihu-cli"
    assert [c["status"] for c in out["claims"]] == ["unsupported", "unsupported"]
    assert out["report"].count("证据不足，不下结论") == 2
    assert out["metrics"]["citationCoverage"] is None


def test_stance_off_restores_strict_unclassified_mode(live_cli, monkeypatch):
    monkeypatch.setenv("ZHIHU_STANCE_MODE", "off")
    out = p.run_case("housing")
    assert all(row["stance"] == "unclassified" for row in out["evidence"])
    assert [c["status"] for c in out["claims"]] == ["unsupported", "unsupported"]


@pytest.mark.parametrize("text,expected", [
    ("深圳本地无房买房这个话题讨论很多。本文仅供参考，不代表投资建议。", "unclassified"),
    ("本地无房买房政策各地细节差异较大。欢迎点赞收藏，有问题可以在评论区交流。", "unclassified"),
    ("本地没有住房，是否仍然按首套认定？本文仅供参考，不代表投资建议。", "unclassified"),
    ("本地没有住房，是否仍然按首套认定？其实并不能。", "oppose"),
])
def test_boilerplate_footer_never_triggers_false_stance(text, expected):
    """Off-topic disclaimer or social CTA footers must not flip neutral snippets."""
    result = stance.classify(text, FIRST)
    assert result["stance"] == expected
    if expected == "unclassified":
        assert result["span"] == ""

