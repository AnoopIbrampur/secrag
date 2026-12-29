"""System B: the simplest use of XBRL tags. Word overlap picks the line, the tag gives the figure.

    answer(question, store, manifest) -> {"status", "answer", "facts"}

No list of metrics, no model, no idea of near misses. It shows how much of any gain comes from having
tags at all, and how much from working out which figure was asked for.
"""

from __future__ import annotations

import math
import re
from collections import Counter

from secrag import compute, fit, scope as scope_mod
from secrag.factstore import Fact, FactStore

_WORD = re.compile(r"[a-z]{2,}")
_STOP = set("the of and in for to at on by is was were are what which how much many did do does its their it from with between "
            "than fiscal year years ended end company companies total had have has report reported higher lower or".split())


def words(text: str) -> set[str]:
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in _WORD.findall(text.lower())} - _STOP


def _name(fact: Fact) -> set[str]:
    return words(re.sub(r"(?<!^)(?=[A-Z])", " ", fact.concept.split(":")[1])) | words(fact.label)


def _candidates(store: FactStore, ticker: str, year: int) -> dict[str, Fact]:
    """concept -> its first whole-company fact for that year."""
    filing = store.filing_for(ticker, year)
    if filing is None:
        return {}
    end = store.period_end(filing, year)
    out: dict[str, Fact] = {}
    for f in store.by_filing[filing]:
        if f.consolidated and f.end == end and f.span in ("instant", "year"):
            out.setdefault(f.concept, f)
    return out


def answer(question: str, store: FactStore, manifest: dict) -> dict:
    scope = scope_mod.resolve(question, manifest)
    if scope.decision != "ok":
        return {"status": "abstained", "answer": scope.message, "facts": []}
    names = {f["ticker"]: f["company"] for f in store.filings.values()}
    years = fit.asked_years(question, list(scope.years)) or list(scope.years)
    asked = words(scope_mod._cut_companies(question, scope.tickers, names))
    sides = {(t, y): _candidates(store, t, y) for t in scope.tickers for y in years}
    seen = Counter(w for side in sides.values() for f in side.values() for w in _name(f))
    total = sum(len(side) for side in sides.values()) or 1
    score: Counter = Counter()
    for side in sides.values():
        for concept, fact in side.items():
            name = _name(fact)
            hit = sum(math.log(1 + total / seen[w]) for w in name & asked)
            score[concept] += hit / math.sqrt(len(name) or 1)
    if not score or max(score.values()) <= 0:
        return {"status": "abstained", "answer": "No tagged line matches the question.", "facts": []}
    best = min(score, key=lambda c: (-score[c], c))
    facts = [(t, y, side[best]) for (t, y), side in sides.items() if best in side]
    said = [f"{compute.short_name(t, names[t])} {f.label or best.split(':')[1]} for fiscal {y}: "
            f"{compute.show(f.value, f.unit, f.scale, f.displayed)}." for t, y, f in facts]
    if len(facts) == len(sides) == 2:
        (t1, y1, a), (t2, y2, b) = facts
        if len(scope.tickers) == 2:
            top = t1 if a.value > b.value else t2
            said.append(f"{compute.short_name(top, names[top])} was higher.")
        else:
            old, new = (a, b) if y1 < y2 else (b, a)
            said.append("It increased." if new.value > old.value else "It decreased.")
    return {"status": "answered", "answer": " ".join(said), "facts": [f.id for _, _, f in facts]}
