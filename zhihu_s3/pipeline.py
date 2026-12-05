"""Evidence pipeline with scoped citations and explicit retrieval provenance."""

from __future__ import annotations

import hashlib
import os
import subprocess
import time
import unicodedata
from itertools import islice
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit

from zhihu_s3.corpus import CASES, PASSAGES, case_by_id, passages_for
from zhihu_s3.retriever import MAX_RESULTS, RetrievalError, resolve_timeout_s, search
from zhihu_s3.stance import classify as classify_stance

TRACE = ("planner", "retriever", "verifier", "synthesizer")
TRUSTED_STANCES = {"support", "oppose"}
FAILURE_CODES = {"missing-cli", "timeout", "rate-limited", "invalid-output", "oversized-output",
                 "auth-required", "unavailable", "invalid-query", "busy", "no-results"}


def list_cases() -> list[dict[str, str]]:
    return [{key: case[key] for key in ("id", "title", "blurb")} for case in CASES]


def _offline_hits(case: dict, sub: dict) -> list[dict[str, Any]]:
    return sorted(
        (dict(row, origin="offline-corpus") for row in passages_for(case["id"])
         if row["subquestion_id"] == sub["id"] and set(sub["tags"]).issubset(row["tags"])),
        key=lambda row: row["id"],
    )


def _retrieve_offline(case: dict) -> list[dict[str, Any]]:
    return [{"subquestion": sub, "hits": _offline_hits(case, sub), "source": "offline-corpus"}
            for sub in case["subquestions"]]


def _clean(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    sanitized = "".join(
        ch for ch in value[:limit * 2]
        if ch in "\t\n\r" or unicodedata.category(ch) not in {"Cc", "Cs"} and
        not (0x202A <= ord(ch) <= 0x202E or 0x2066 <= ord(ch) <= 0x2069)
    )
    return sanitized.strip()[:limit].strip()


def _canonical(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _source(raw: Any, default: str = "") -> str:
    val = _clean(raw, 512)
    if val.startswith("//"):
        val = "https:" + val
    if "://" not in val:
        host, slash, _ = val.partition("/")
        if slash and "." in host and not any(ch.isspace() for ch in host):
            val = "https://" + val
        else:
            return " ".join(val.split()) or default
    try:
        parts = urlsplit(val)
        if (parts.scheme not in {"https", "http"} or not parts.hostname or parts.username or parts.password):
            return default
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except ValueError:
        return default


def _normalize(raw: Any, sub: dict, *, annotated: bool) -> list[dict[str, Any]]:
    if isinstance(raw, (str, bytes, dict)) or raw is None:
        raise RetrievalError("invalid-output")
    try:
        entries = islice(iter(raw), MAX_RESULTS)
    except TypeError:
        raise RetrievalError("invalid-output") from None

    # Build small identity groups; conflicting annotations on the same source
    # record or the same excerpt cancel rather than manufacturing a split.
    groups = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        if any(key in item and item[key] != sub["id"] for key in ("subquestionId", "subquestion_id")):
            continue
        text = next((text for key in ("text", "excerpt", "snippet", "content")
                     if (text := _clean(item.get(key), 4000))), "")
        if not text:
            continue
        source = _source(item.get("url")) or _source(item.get("source"), "知乎检索")
        remote = item.get("id")
        upstream_id = _clean(str(remote) if type(remote) is int else remote, 128)
        quote = _canonical(text)
        identity = (_canonical(source), upstream_id) if upstream_id else None
        raw_stance = item.get("stance")
        stance = raw_stance if annotated and isinstance(raw_stance, str) and raw_stance in TRUSTED_STANCES else "unclassified"
        row = {"title": _clean(item.get("title"), 240) or "知乎检索摘录", "text": text,
               "source": source, "origin": "zhihu-cli", "stanceBasis": "annotated", "stanceSpan": ""}
        matches = [group for group in groups if quote in group["quotes"] or
                   (identity is not None and identity in group["ids"])]
        target = matches[0] if matches else {"quotes": set(), "ids": set(), "marked": {}, "row": row}
        if not matches:
            groups.append(target)
        for duplicate in matches[1:]:
            for key in ("quotes", "ids"):
                target[key].update(duplicate[key])
            for stance_key, original in duplicate["marked"].items():
                target["marked"].setdefault(stance_key, original)
            groups.remove(duplicate)
        target["quotes"].add(quote)
        if identity:
            target["ids"].add(identity)
        if stance in TRUSTED_STANCES:
            target["marked"].setdefault(stance, row)

    evidence = []
    for ix, group in enumerate(groups, 1):
        marked = group["marked"]
        stance = next(iter(marked)) if len(marked) == 1 else "unclassified"
        row = marked.get(stance, group["row"])
        if not marked:
            # No label at all (the normal case for raw zhihu-cli snippets):
            # infer a conservative stance and keep the sentence it rests on.
            # Contradictory labels (len(marked) > 1) stay unclassified.
            inferred = classify_stance(row["text"], sub)
            stance, row["stanceBasis"], row["stanceSpan"] = (
                inferred["stance"], inferred["basis"], inferred["span"])
        row["stance"] = stance
        if stance == "unclassified":
            row["stanceBasis"], row["stanceSpan"] = "none", ""
        digest = hashlib.sha256(_canonical(row["text"]).encode("utf-8")).hexdigest()[:12]
        row["id"] = f"zh-{sub['id']}-{ix}-{digest}"
        evidence.append(row)
    return evidence


def _run_zhihu_cli_query(query: str, timeout_s: float = 3.0) -> list[dict[str, Any]]:
    return search(query, timeout_s)


def _retrieve(case: dict, retriever: Callable[[str], Any] | None = None) -> tuple[list[dict], str]:
    mode = os.environ.get("ZHIHU_RETRIEVER_MODE", "offline").strip().lower()
    if retriever is None and mode != "zhihu-cli":
        return _retrieve_offline(case), "offline-corpus"

    per_query = resolve_timeout_s(3.0)
    total_budget = 7.0 if per_query == 3.0 else min(max(per_query * max(len(case["subquestions"]), 1) + 0.5, per_query), 20.0)
    deadline = time.monotonic() + total_budget
    rows, successes = [], 0
    cooldown = False
    for sub in case["subquestions"]:
        try:
            remaining = deadline - time.monotonic()
            if cooldown:
                raise RetrievalError("rate-limited")
            if remaining <= 0:
                raise RetrievalError("timeout")
            # Explicitly injected adapters may carry trusted stance labels.
            # Raw CLI snippets never get their self-declared label trusted;
            # their stance is inferred from the text (zhihu_s3/stance.py).
            raw = retriever(sub["text"]) if retriever is not None else _run_zhihu_cli_query(
                sub["text"], min(per_query, remaining))
            hits = _normalize(raw, sub, annotated=retriever is not None)
            if not hits:
                raise RetrievalError("no-results")
            rows.append({"subquestion": sub, "hits": hits, "source": "zhihu-cli"})
            successes += 1
        except Exception as exc:  # adapter boundary; never echo remote output, tokens or stderr
            if isinstance(exc, RetrievalError) and exc.code in FAILURE_CODES:
                reason = exc.code
            elif isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
                reason = "timeout"
            elif isinstance(exc, FileNotFoundError):
                reason = "missing-cli"
            elif isinstance(exc, HTTPError) and exc.code == 429:
                reason = "rate-limited"
            elif isinstance(exc, HTTPError) and exc.code in {401, 403}:
                reason = "auth-required"
            else:
                reason = "unavailable"
            cooldown |= reason == "rate-limited"
            rows.append({"subquestion": sub, "hits": _offline_hits(case, sub),
                         "source": "offline-corpus", "fallbackReason": reason})
    source = ("zhihu-cli" if successes == len(rows) else
              "mixed" if successes else "offline-corpus-fallback")
    return rows, source


def _verify(retrieved: list[dict]) -> tuple[list[dict], list[dict]]:
    claims, conflicts = [], []
    for bucket in retrieved:
        sub = bucket["subquestion"]
        support = [row["id"] for row in bucket["hits"] if row["stance"] == "support"]
        oppose = [row["id"] for row in bucket["hits"] if row["stance"] == "oppose"]
        status = ("contested" if support and oppose else "supported" if support else
                  "opposed" if oppose else "unsupported")
        cited = [row for row in bucket["hits"] if row["stance"] in TRUSTED_STANCES]
        claim = {"subquestionId": sub["id"], "text": sub["text"], "status": status,
                 "citations": support + oppose, "origin": bucket["source"],
                 "inferred": any(row.get("stanceBasis") == "lexical-cue" for row in cited)}
        claims.append(claim)
        if status == "contested":
            conflicts.append({"subquestionId": sub["id"], "text": sub["text"],
                              "for": support, "against": oppose})
    return claims, conflicts


def _report(case: dict, claims: list[dict]) -> str:
    lines = [f"# {case['title']}", "",
             "结论只来自判定了立场的摘录；未判定立场的搜索结果不支撑任何结论。"
             "标「规则判定」的立场由关键词规则从原文句子推出，请点编号核对。", ""]
    labels = {"contested": "存在冲突证据", "supported": "现有摘录支持",
              "opposed": "现有摘录反对，未发现支持摘录", "unsupported": "证据不足，不下结论"}
    for claim in claims:
        markers = " ".join(f"[{cid}]" for cid in claim["citations"])
        prefix = ("（离线样例）" if claim["origin"] == "offline-corpus" else
                  "（规则判定）" if claim.get("inferred") else "")
        lines.append(f"- {claim['text']}：{prefix}{labels[claim['status']]}。{(' ' + markers) if markers else ''}")
    return "\n".join(lines)


def _coverage(claims: list[dict]) -> dict:
    factual = [claim for claim in claims if claim["status"] != "unsupported"]
    return {"claims": len(claims),
            "citationCoverage": sum(bool(c["citations"]) for c in factual) / len(factual) if factual else None,
            "unsupportedRate": (len(claims) - len(factual)) / len(claims) if claims else 0.0,
            "observedConflictRate": sum(c["status"] == "contested" for c in claims) / len(claims) if claims else 0.0}


def naive_baseline(case_id: str) -> dict[str, Any]:
    """Take the first frozen passage as support; this ignores disagreements."""
    case = case_by_id(case_id)
    claims = []
    for sub in case["subquestions"]:
        hits = _offline_hits(case, sub)
        claims.append({"subquestionId": sub["id"], "text": sub["text"],
                       "status": "supported" if hits else "unsupported",
                       "citations": [hits[0]["id"]] if hits else []})
    return {"caseId": case_id, "mode": "naive-first-passage", "claims": claims,
            "metrics": dict(_coverage(claims), conflictRecall=0.0)}


def run_case(case_id: str, retriever: Callable[[str], Any] | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    case = case_by_id(case_id)
    retrieved, source = _retrieve(case, retriever)
    claims, conflicts = _verify(retrieved)
    trace = [
        {"stage": "planner", "detail": f"{len(claims)} 个子问题"},
        {"stage": "retriever", "detail": f"{sum(len(b['hits']) for b in retrieved)} 条摘录 ({source})"},
        {"stage": "verifier", "detail": "按子问题核对引用；不同摘录的支持与反对同时存在才计为冲突"},
        {"stage": "synthesizer", "detail": f"{len(conflicts)} 组冲突对照"},
    ]
    evidence, retrieval = [], []
    for bucket in retrieved:
        sid = bucket["subquestion"]["id"]
        retrieval.append({"subquestionId": sid, "source": bucket["source"], "hitCount": len(bucket["hits"]),
                          **({"fallbackReason": bucket["fallbackReason"]} if "fallbackReason" in bucket else {})})
        evidence.extend({"subquestionId": sid, **{key: row[key] for key in
                         ("id", "stance", "source", "title", "text", "origin")},
                         "stanceBasis": row.get("stanceBasis", "annotated"),
                         "stanceSpan": row.get("stanceSpan", "")} for row in bucket["hits"])
    metrics = _coverage(claims)
    if source in {"offline-corpus", "offline-corpus-fallback"}:
        expected = {sub["id"] for sub in case["subquestions"]
                    if {row["stance"] for row in _offline_hits(case, sub)} >= TRUSTED_STANCES}
        found = {row["subquestionId"] for row in conflicts}
        metrics["conflictRecall"] = len(found & expected) / len(expected) if expected else None
    else:
        metrics["conflictRecall"] = None
    metrics["baselineConflictRecall"] = naive_baseline(case_id)["metrics"]["conflictRecall"]
    metrics["latencyMs"] = round((time.perf_counter() - started) * 1000, 3)
    return {"caseId": case["id"], "title": case["title"], "source": source, "trace": trace, "retrieval": retrieval,
            "claims": claims, "conflicts": conflicts, "evidence": evidence, "report": _report(case, claims),
            "metrics": metrics}


def passage_ids() -> set[str]:
    return {row["id"] for row in PASSAGES}
