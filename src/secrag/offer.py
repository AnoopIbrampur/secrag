"""Reported lines to choose from when the rules cannot tell which one a question means.

The public page has no language model, so the reader makes the choice that a model would make. Each offer is a full
question in the filing's own words, and it is answered like any other question. Nothing here decides an answer.
"""

from __future__ import annotations

import math
import re
from collections import Counter

from . import compute, fit, resolve
from .factstore import FactStore

LIKELY = 4
_NOT_A_LINE = re.compile(r"\b(?:beginning|end) of\b|\bpar value\b|\bauthorized\b|\(\$[\d.]+", re.I)  # opening balances, share counts in a name
_TRIED = 12  # offers worked out before giving up on finding LIKELY that have an answer


def _named(ticker: str, store: FactStore) -> str:
    return compute.short_name(ticker, next(f["company"] for f in store.filings.values() if f["ticker"] == ticker))


def _asked_for(line: str, companies: list[str], years: list[int]) -> str:
    """One question about this line, for the companies and years of the first question."""
    first = f"{companies[0]}'" if companies[0].endswith("s") else f"{companies[0]}'s"
    if len(companies) > 1 and len(years) == 1:
        return f"Which had higher {line} in fiscal {years[0]}, {', '.join(companies[:-1])} or {companies[-1]}, and what were the figures?"
    if len(companies) == 1 and len(years) == 2:
        return f"How did {first} {line} change from fiscal {min(years)} to fiscal {max(years)}?"
    return f"What was {first} {line} in fiscal {years[-1]}?"


def _tidy(label: str) -> str:
    return re.sub(r"\s*(?:\(\w{1,2}\)|(?<=[a-z)])\d)$", "", " ".join(label.split())).strip(" :")


def _lines(store: FactStore, tickers: list[str], filings: dict[str, list[str]]) -> dict[str, tuple[set[str], set[str]]]:
    """Line name -> (words of its names, words of its definition). One company: its statement lines as printed.
    Several: the measures defined for every company."""
    known = resolve.catalogue()
    names: dict[str, set[str]] = {}
    for phrase, target in known["phrases"].items():
        for key in target:
            names.setdefault(key, set()).update(phrase)
    metric_of = {c: m for m in known["metrics"].values() for c in m.concepts}
    out: dict[str, tuple[set[str], set[str]]] = {}
    spelled: dict[str, str] = {}
    if len(tickers) > 1:
        for m in known["metrics"].values():
            out[m.name] = (names.get(m.key, set()) | set(resolve.words(m.name)), set(resolve.words(m.definition)))
        return out
    for filing_id in filings[tickers[0]]:
        for _, concept, label in sorted(resolve.statement_lines(store, filing_id)):
            if _NOT_A_LINE.search(label) or not resolve._essence(label):
                continue
            m = metric_of.get(concept)
            said = set(resolve.words(label)) | set(resolve.words(resolve.tag_words(concept)))
            name = spelled.setdefault(_tidy(label).lower(), _tidy(label))
            out.setdefault(name, (said | (names.get(m.key, set()) if m else set()), set(resolve.words(m.definition)) if m else set()))
    return out


def _near(word: str, others: set[str]) -> bool:
    return len(word) > 4 and any(len(o) > 4 and (o.startswith(word[:5])) for o in others)


def offers(question: str, scope, store: FactStore) -> dict:
    """{"likely": the closest lines, checked to have an answer, "lines": every line on the statements, or every defined measure
    when there is more than one company}"""
    names = {f["ticker"]: f["company"] for f in store.filings.values()}
    years = fit.asked_years(question, list(scope.years)) or list(scope.years)
    tickers = list(scope.tickers)
    filings = {t: [fid for y in years if (fid := store.filing_for(t, y, scope.filing_ids))] for t in tickers}
    if not years or not all(filings.values()):
        return {"likely": [], "lines": []}
    companies = [_named(t, store) for t in tickers]
    lines = _lines(store, tickers, filings)
    asked = [w for w in dict.fromkeys(resolve.words(resolve._plain_question(question, scope, names)))
             if w not in resolve._ASKING and w not in resolve._WORKED_OUT]
    seen = Counter(w for said, about in lines.values() for w in said | about)

    def score(name: str) -> float:
        said, about = lines[name]
        total = 0.0
        for w in asked:
            weight = 1.0 if w in said else 0.6 if _near(w, said) else 0.5 if w in about else 0.3 if _near(w, about) else 0
            total += weight * math.log(1 + len(lines) / (1 + seen[w]))
        return total - 0.02 * len(resolve.words(name)) if total else 0.0

    def understood(name: str) -> resolve.Plan | None:
        plan = resolve.plan(_asked_for(name, companies, years), scope, store)
        return plan if isinstance(plan, resolve.Plan) else None

    likely = []
    for name in sorted((n for n in lines if score(n)), key=lambda n: (-score(n), n))[:_TRIED]:
        plan = understood(name)
        if plan and compute.run(plan, store, scope.filing_ids).verification == "verified":
            likely.append(name)
        if len(likely) == LIKELY:
            break
    every = [n for n in sorted(lines, key=str.lower) if understood(n)]  # "Basic" or "Total" alone names nothing
    return {kind: [{"label": n, "question": _asked_for(n, companies, years)} for n in chosen] for kind, chosen in (("likely", likely), ("lines", every))}
