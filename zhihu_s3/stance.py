"""Deterministic stance cues for raw search snippets that arrive without labels.

Live zhihu-cli results carry text, not a support/oppose label. This module
assigns a conservative stance to one snippet against one sub-question and
always returns the sentence it relied on, so a reader can check the call.

Rules, in order:
1. Relevance: the snippet must mention a sub-question tag, or share at least
   two CJK bigrams with the sub-question. Otherwise it stays unclassified.
2. Sentences that are themselves questions are skipped (people often quote
   the question back).
3. A relevant sentence with a negation/limitation cue -> oppose.
4. Otherwise a relevant sentence with an affirmative cue -> support.
5. Cues on both sides in different sentences, or no cue at all -> unclassified.

No model call, no randomness: the same input gives the same output. It is a
floor, not a judge; the UI and report mark every inferred stance as such.
"""

from __future__ import annotations

import os
import re
import unicodedata
from typing import Any

OPPOSE_CUES = (
    "不能", "不等于", "不是", "并非", "并不", "不一定", "未必", "不会", "不算", "并没有",
    "无法", "不再", "不适合", "而不是", "不代表", "不意味着", "只说明",
    "不成立", "说法有误", "并不等于", "不可以", "不行",
)
SUPPORT_CUES = (
    "可以", "可按", "可重新", "构成", "决定", "有机会", "能够", "能把", "以内", "会减少", "属于",
    "算作", "等于", "优先", "原则上", "确实", "就是", "排在", "成立", "没错",
)
QUESTION_STOP = set("是否是不是还会不会吗呢的了和与就还能有")
_SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_BOILERPLATE_CUES = (
    "仅供参考",
    "不代表投资建议",
    "不构成投资建议",
    "不代表任何",
    "点赞",
    "收藏",
    "评论区",
    "关注我",
    "私信",
    "转载",
    "侵权",
)


def enabled() -> bool:
    return os.environ.get("ZHIHU_STANCE_MODE", "lexical").strip().lower() != "off"


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _bigrams(text: str) -> set[str]:
    chars = [ch for ch in _norm(text) if "一" <= ch <= "鿿" and ch not in QUESTION_STOP]
    return {a + b for a, b in zip(chars, chars[1:])}


def _relevant(sentence: str, sub: dict) -> bool:
    low = _norm(sentence)
    if any(_norm(tag) in low for tag in sub.get("tags", ())):
        return True
    return len(_bigrams(sentence) & _bigrams(sub.get("text", ""))) >= 2


def _has(sentence: str, cues: tuple[str, ...]) -> bool:
    low = _norm(sentence)
    return any(cue in low for cue in cues)


def _is_boilerplate(sentence: str) -> bool:
    low = _norm(sentence)
    return any(cue in low for cue in _BOILERPLATE_CUES)


def classify(text: str, sub: dict) -> dict[str, Any]:
    """Return {"stance", "basis", "span"} for an unlabeled snippet."""
    unclassified = {"stance": "unclassified", "basis": "none", "span": ""}
    if not enabled() or not isinstance(text, str) or not text.strip():
        return unclassified
    sentences = [s.strip() for s in _SENTENCE.findall(text) if s.strip()]
    if not sentences or not _relevant(text, sub):
        return unclassified
    statements = [s for s in sentences if not s.endswith(("？", "?")) and not _is_boilerplate(s)]
    if not statements:
        return unclassified
    relevant_statements = [s for s in statements if _relevant(s, sub)]
    candidates = relevant_statements if relevant_statements else statements
    oppose = [s for s in candidates if _has(s, OPPOSE_CUES)]
    support = [s for s in candidates if not _has(s, OPPOSE_CUES) and _has(s, SUPPORT_CUES)]
    # Prefer a cue sentence that itself names the sub-question topic.
    pick = lambda rows: next((s for s in rows if _relevant(s, sub)), rows[0])
    if oppose and support:
        # Mixed signals inside one snippet are not a stance; leave it to a human.
        return unclassified
    if oppose:
        return {"stance": "oppose", "basis": "lexical-cue", "span": pick(oppose)[:240]}
    if support:
        return {"stance": "support", "basis": "lexical-cue", "span": pick(support)[:240]}
    return unclassified
