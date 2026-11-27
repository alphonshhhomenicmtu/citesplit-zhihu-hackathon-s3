"""Planner → Retriever → Verifier → Synthesizer.

The retriever is a tag intersection over the frozen corpus. On Dec 5 it is the
piece that gets replaced by zhihu-cli search. The verifier rules stay.
"""

from __future__ import annotations

import time
from typing import Any

from zhihu_s3.corpus import CASES, PASSAGES, case_by_id, passages_for

TRACE = ("planner", "retriever", "verifier", "synthesizer")


def list_cases() -> list[dict[str, str]]:
    return [{"id": case["id"], "title": case["title"], "blurb": case["blurb"]} for case in CASES]


def _retrieve(case: dict) -> list[dict[str, Any]]:
    rows = []
    pool = passages_for(case["id"])
    for sub in case["subquestions"]:
        wanted = set(sub["tags"])
        matched = [row for row in pool if wanted.issubset(set(row["tags"]))]
        matched.sort(key=lambda row: row["id"])
        rows.append({"subquestion": sub, "hits": matched})
    return rows


def _verify(retrieved: list[dict[str, Any]]) -> list[dict[str, Any]]:
    claims = []
    for bucket in retrieved:
        sub = bucket["subquestion"]
        hits = bucket["hits"]
        support = [row for row in hits if row["stance"] == "support"]
        oppose = [row for row in hits if row["stance"] == "oppose"]
        if support and oppose:
            status = "contested"
            cited = support + oppose
        elif support:
            status = "supported"
            cited = support
        elif oppose:
            status = "contested"
            cited = oppose
        else:
            status = "unsupported"
            cited = []
        claims.append(
            {
                "subquestionId": sub["id"],
                "text": sub["text"],
                "status": status,
                "citations": [row["id"] for row in cited],
            }
        )
    return claims


def _conflicts(claims: list[dict[str, Any]], retrieved: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_sub = {bucket["subquestion"]["id"]: bucket["hits"] for bucket in retrieved}
    rows = []
    for claim in claims:
        if claim["status"] != "contested":
            continue
        hits = by_sub[claim["subquestionId"]]
        rows.append(
            {
                "subquestionId": claim["subquestionId"],
                "text": claim["text"],
                "for": [row["id"] for row in hits if row["stance"] == "support"],
                "against": [row["id"] for row in hits if row["stance"] == "oppose"],
            }
        )
    return rows


def _report(case: dict, claims: list[dict[str, Any]]) -> str:
    lines = [f"# {case['title']}", "", "下面只写有出处的判断。证据不足的子问题不会被补成事实。", ""]
    for claim in claims:
        if claim["status"] == "unsupported":
            lines.append(f"- {claim['text']}：证据不足，不下结论。")
            continue
        marks = " ".join(f"[{cid}]" for cid in claim["citations"])
        label = "存在冲突证据" if claim["status"] == "contested" else "现有摘录支持"
        lines.append(f"- {claim['text']}：{label}。{marks}")
    return "\n".join(lines)


def _coverage(claims: list[dict[str, Any]]) -> dict[str, float]:
    factual = [claim for claim in claims if claim["status"] != "unsupported"]
    cited = [claim for claim in factual if claim["citations"]]
    unsupported = [claim for claim in claims if claim["status"] == "unsupported"]
    contested = [claim for claim in claims if claim["status"] == "contested"]
    return {
        "claims": float(len(claims)),
        "citationCoverage": (len(cited) / len(factual)) if factual else 1.0,
        "unsupportedRate": len(unsupported) / len(claims) if claims else 0.0,
        "conflictRecall": (len(contested) / len(claims)) if claims else 0.0,
    }


def naive_baseline(case_id: str) -> dict[str, Any]:
    """Paste the first passage as a supported answer and ignore opposing rows."""
    case = case_by_id(case_id)
    claims = []
    for sub in case["subquestions"]:
        hits = [row for row in passages_for(case_id) if set(sub["tags"]).issubset(set(row["tags"]))]
        hits.sort(key=lambda row: row["id"])
        first = hits[0]
        claims.append(
            {
                "subquestionId": sub["id"],
                "text": sub["text"],
                "status": "supported",
                "citations": [first["id"]],
            }
        )
    metrics = _coverage(claims)
    metrics["conflictRecall"] = 0.0
    return {"caseId": case_id, "mode": "naive-first-passage", "claims": claims, "metrics": metrics}


def run_case(case_id: str) -> dict[str, Any]:
    started = time.perf_counter()
    case = case_by_id(case_id)
    trace = [{"stage": "planner", "detail": f"{len(case['subquestions'])} 个子问题"}]
    retrieved = _retrieve(case)
    trace.append({"stage": "retriever", "detail": f"{sum(len(bucket['hits']) for bucket in retrieved)} 条摘录"})
    claims = _verify(retrieved)
    trace.append({"stage": "verifier", "detail": "支持 / 反对并列则标为冲突，禁止无引用事实句"})
    report = _report(case, claims)
    conflicts = _conflicts(claims, retrieved)
    trace.append({"stage": "synthesizer", "detail": f"{len(conflicts)} 组冲突对照"})
    evidence = []
    for bucket in retrieved:
        for row in bucket["hits"]:
            evidence.append(
                {
                    "id": row["id"],
                    "subquestionId": bucket["subquestion"]["id"],
                    "stance": row["stance"],
                    "source": row["source"],
                    "title": row["title"],
                    "text": row["text"],
                }
            )
    metrics = _coverage(claims)
    baseline = naive_baseline(case_id)
    metrics["baselineConflictRecall"] = baseline["metrics"]["conflictRecall"]
    metrics["latencyMs"] = round((time.perf_counter() - started) * 1000, 3)
    return {
        "caseId": case["id"],
        "title": case["title"],
        "source": "offline-corpus",
        "trace": trace,
        "claims": claims,
        "conflicts": conflicts,
        "evidence": evidence,
        "report": report,
        "metrics": metrics,
    }


def passage_ids() -> set[str]:
    return {row["id"] for row in PASSAGES}
