"""Search over the product documentation so Nexus can answer how-to and calculation questions.

The corpus is two generated files next to this module: guide.json (the in-app User Guide, from
frontend/scripts/export-assistant-knowledge.mjs) and docs.json (documents/*.md, from build_docs.py).
Ranking is BM25 over title and text; there is no network, database or model involved.
"""

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).parent
STOP = frozenset(
    "a an and are as at be by can do does for from how i in is it its me my of on or our so "
    "that the this to was we what when where which who why with you your please tell about "
    "show explain".split()
)
K1, B, TITLE_WEIGHT, MIN_SCORE = 1.5, 0.75, 3, 4.0


def tokens(text: str) -> list[str]:
    out = []
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if word in STOP or len(word) < 2:
            continue
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        out.append(word)
    return out


@lru_cache(maxsize=1)
def _index() -> dict:
    chunks = []
    for name in ("guide.json", "docs.json"):
        path = HERE / name
        if path.exists():
            chunks += json.loads(path.read_text())
    docs = []
    for chunk in chunks:
        counts = Counter(tokens(chunk["text"]))
        for word in tokens(chunk["title"]):
            counts[word] += TITLE_WEIGHT
        docs.append((chunk, counts, sum(counts.values())))
    df: Counter = Counter()
    for _, counts, _ in docs:
        df.update(counts.keys())
    avg = (sum(length for *_, length in docs) / len(docs)) if docs else 1
    return {"docs": docs, "df": df, "avg": avg, "n": len(docs)}


def search(query: str, k: int = 4, min_score: float = MIN_SCORE) -> list[dict]:
    """The best matching chunks for a question, best first; empty when nothing matches well."""
    index = _index()
    words = set(tokens(query))
    # The 200+ total definitions would crowd out explanations; they lead only when a code is named.
    names_a_total = bool(re.search(r"\b[A-Z]{2,}(?:_[A-Z0-9]+)+\b", query))
    if not words or not index["n"]:
        return []
    scored = []
    for chunk, counts, length in index["docs"]:
        score = 0.0
        for word in words:
            freq = counts.get(word)
            if not freq:
                continue
            idf = math.log(1 + (index["n"] - index["df"][word] + 0.5) / (index["df"][word] + 0.5))
            score += idf * freq * (K1 + 1) / (freq + K1 * (1 - B + B * length / index["avg"]))
        if chunk["kind"] == "Total" and not names_a_total:
            score *= 0.55
        if score >= min_score:
            scored.append((score, chunk))
    scored.sort(key=lambda item: -item[0])
    return [{**chunk, "score": round(score, 2)} for score, chunk in scored[:k]]


def excerpt(chunk: dict, limit: int = 900) -> str:
    text = chunk["text"].strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"
