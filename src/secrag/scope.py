"""Work out which companies and fiscal years a question is about, before retrieval.

Everything here is deterministic. The result says whether the indexed corpus can
answer (`ok`), needs the user to name a company (`clarify`), or cannot answer
(`abstain`).

Known gap: a company that is neither indexed nor listed in
`corpus/known_companies.json` is not detected at all.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

from . import config

ALIASES_PATH = config.ROOT / "corpus" / "aliases.json"
KNOWN_PATH = config.ROOT / "corpus" / "known_companies.json"


@dataclass
class Scope:
    tickers: list[str] = field(default_factory=list)
    years: list[int] = field(default_factory=list)          # as asked (or latest)
    unknown_companies: list[str] = field(default_factory=list)
    needs_company: bool = False
    decision: str = "ok"                                    # ok | clarify | abstain
    reason: str | None = None
    message: str = ""
    assumptions: list[str] = field(default_factory=list)
    comparison: bool = False
    # Fiscal years of the filings to search, and the exact filings. Retrieval
    # must filter on these, not on `years`.
    source_years: list[int] = field(default_factory=list)
    filing_ids: list[str] = field(default_factory=list)


@lru_cache(maxsize=1)
def aliases() -> dict:
    return json.loads(ALIASES_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def known_companies() -> list[dict]:
    if not KNOWN_PATH.exists():
        return []
    return json.loads(KNOWN_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=None)  # more names than re's own cache holds
def _bounded(term: str, flags: int = 0) -> re.Pattern:
    return re.compile(rf"(?<![A-Za-z0-9&]){re.escape(term)}(?![A-Za-z0-9&])", flags)


def find_corpus_companies(text: str, extra: dict[str, str] | None = None,
                          brands: bool = True) -> dict[str, list[tuple[int, int]]]:
    """ticker -> spans. Names ignore case; tickers must be uppercase.

    Brand names count only when no company name or ticker was found. `extra` maps
    tickers missing from aliases.json to a company name.
    """
    table = aliases()
    entries = {t: list(v["names"]) for t, v in table.items()}
    for ticker, name in (extra or {}).items():
        if ticker not in entries:
            stem = re.sub(r"[,.]?\s+(Inc|Corp|Corporation|Company|Co|plc|Ltd)\.?$", "", name)
            entries[ticker] = [stem]
    found: dict[str, list[tuple[int, int]]] = {}
    for ticker, names in entries.items():
        spans = [m.span() for n in names for m in _bounded(n, re.I).finditer(text)]
        spans += [m.span() for m in _bounded(ticker).finditer(text)]
        if spans:
            found[ticker] = sorted(spans)
    if not found and brands:
        for ticker, v in table.items():
            spans = [m.span() for b in v.get("brands", [])
                     for m in _bounded(b, re.I).finditer(text)]
            if spans:
                found[ticker] = sorted(spans)
    return found


_ACRONYMS = {
    "ALL", "AND", "ARE", "CEO", "CFO", "COO", "EPS", "ETF", "FCF", "FOR", "GAAP",
    "GDP", "IPO", "IRS", "NOW", "SEC", "SGA", "THE", "USD", "YOY", "EBIT", "CAPEX",
}


def find_unknown_companies(text: str) -> list[str]:
    """Names of listed companies that are not in the indexed set."""
    hits: list[tuple[int, int, str]] = []
    for c in known_companies():
        name, ticker = c["name"], c.get("ticker", "")
        # Filings and users vary the casing ("FedEx"), but a name made of
        # ordinary words must be written as listed ("Waste Management").
        flags = 0 if c.get("ordinary") or c.get("exact_case") else re.I
        for m in _bounded(name, flags).finditer(text):
            if flags and (m.group().islower() or text[:m.start()].endswith("$")):
                continue
            if c.get("ordinary"):
                after = text[m.end():]
                suffixed = re.match(r",?\s+(Inc\b|Corp|Company\b)", after)
                before = text[:m.start()].rstrip()
                possessive = re.match(r"['’]s\b", after) and before and before[-1] not in ".?!:"
                if not (suffixed or possessive):
                    continue
            hits.append((m.start(), m.end(), name))
        if len(ticker) >= 3 and ticker not in _ACRONYMS and not c.get("ordinary_ticker"):
            hits += [(m.start(), m.end(), name)
                     for m in _bounded(ticker).finditer(text)]
    out: list[str] = []
    taken: list[tuple[int, int]] = []
    for start, end, name in sorted(hits, key=lambda h: (h[0] - h[1], h[0])):  # longest first
        if any(start < e and s < end for s, e in taken):
            continue
        taken.append((start, end))
        if name not in out:
            out.append(name)
    return out


# --- years ---

_MONTHS = ("january february march april may june july august september october "
           "november december").split()
_MONTH_RE = (r"(?P<month>January|February|March|April|May|June|July|August|September|"
             r"October|November|December|Jan\.|Feb\.|Mar\.|Apr\.|Aug\.|Sept?\.|Oct\.|Nov\.|Dec\.)")
_DATE_RE = re.compile(rf"\b{_MONTH_RE}\s+(?:(?P<day>\d{{1,2}}),?\s+)?(?P<year>20\d\d)\b", re.I)
_ISO_RE = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")

# Phrases containing a year that is not a reporting period.
_TRAPS = [
    r"\b(?:Act|Regulation)\s+of\s+(?:19|20)\d\d\b",
    r"\b(?:19|20)\d\d\s+(?:[A-Z][A-Za-z-]*\s+){0,3}(?:Plan|Act|Notes|Program)\b",
    r"\b(?:due|maturing|matures?|expiring|expires?)\s+(?:in\s+)?20\d\d\b",
    r"\bby\s+(?:the\s+(?:end\s+of\s+)?(?:year\s+)?)?20\d\d\b",
    r"\b(?:Topic|ASU|ASC)\s*(?:No\.\s*)?\d{4}-\d\d\b",
    r"\b20\d\d-\d\d\b(?!-)",
]


def mask_year_traps(text: str) -> str:
    for pattern in _TRAPS:
        flags = 0 if "Plan" in pattern else re.I
        text = re.sub(pattern, lambda m: " " * len(m.group()), text, flags=flags)
    return text


_YEAR = r"(?:(?:fiscal(?:\s+year)?|FY)\s*['’]?)?(?<![$\d,.])((?:20)\d\d)(?![\d%]|,\d|\.\d)"
_FY2 = re.compile(r"\b(?:FY|fiscal(?:\s+year)?)\s*['’]?(\d\d)(?!\d)", re.I)
_RANGE = re.compile(
    rf"(?:\bbetween\s+{_YEAR}\s+and\s+{_YEAR})|(?:{_YEAR}\s*(?:-|–|—|\bto\b|\bthrough\b)\s*{_YEAR})",
    re.I)


def _expand_short_years(text: str) -> str:
    return _FY2.sub(lambda m: f"FY20{m.group(1)}", text)


def extract_years(text: str) -> tuple[list[int], list[tuple[date | None, int, int]]]:
    """(explicit fiscal years, calendar mentions as (date, year, month))."""
    text = mask_year_traps(_expand_short_years(text))
    dates: list[tuple[date | None, int, int]] = []

    def take_date(m: re.Match) -> str:
        key = m.group("month").lower()[:3]
        month = next(i for i, n in enumerate(_MONTHS, 1) if n.startswith(key))
        year, day = int(m.group("year")), m.group("day")
        try:
            when = date(year, month, int(day)) if day else None
        except ValueError:
            when = None
        dates.append((when, year, month))
        return " "

    def take_iso(m: re.Match) -> str:
        try:
            when = date(*map(int, m.groups()))
        except ValueError:
            return " "
        dates.append((when, when.year, when.month))
        return " "

    text = _ISO_RE.sub(take_iso, _DATE_RE.sub(take_date, text))
    years: set[int] = set()
    for m in _RANGE.finditer(text):
        a, b = [int(g) for g in m.groups() if g]
        if 0 < b - a <= 10:
            years.update(range(a, b + 1))
    years.update(int(m.group(1)) for m in re.finditer(_YEAR, text, re.I))
    return sorted(years), dates


def _year_from_date(mention: tuple[date | None, int, int], filings: list[dict]) -> int | None:
    """Fiscal-year label of the period ending at this date, or None if it is not one."""
    when, year, month = mention
    for f in filings:
        end = date.fromisoformat(f["period_end"])
        offset = f["fiscal_year"] - end.year
        if when is None:
            if end.month == month:
                return year + offset
            continue
        # same month/day within a week, allowing 52/53-week calendars and year wrap
        for shift in (-1, 0, 1):
            try:
                anniversary = end.replace(year=when.year + shift)
            except ValueError:
                anniversary = end.replace(year=when.year + shift, day=28)
            if abs((when - anniversary).days) <= 7:
                return anniversary.year + offset
    return None


_COMPARE_RE = re.compile(
    r"\b(compar\w*|versus|vs\.?|than|chang\w*|grow\w*|grew|increas\w*|decreas\w*|differ\w*)\b",
    re.I)
# wording that sets two companies against each other
_VERSUS_RE = re.compile(r"\b(compar\w*|versus|vs\.?|than|differ\w*|relative to)\b", re.I)
_PRIOR_RE = re.compile(r"\b(?:prior|previous|preceding)\s+(?:fiscal\s+)?year\b|\byear\s+before\b", re.I)
_LAST_RE = re.compile(r"\blast\s+(?:fiscal\s+)?year\b", re.I)
_ALL_RE = re.compile(
    r"\b(which\s+(?:of\s+the\s+)?compan(?:y|ies)|across\s+(?:the\s+|all\s+)?(?:\d+\s+)?"
    r"(?:filings|companies)|(?:all|each|any)\s+(?:of\s+the\s+)?(?:\d+\s+)?"
    r"(?:companies|company|filings))\b", re.I)


_NAMED_FILING_RE = re.compile(
    r"\b(?:in|per|by|from|under|according\s+to)\s+(?:\w+\s+){0,2}?(?:fiscal(?:\s+year)?|FY)?\s*"
    r"(20\d\d)\s+(?:(?:Form\s+)?10-K|annual\s+report)\b", re.I)


def _history_texts(history) -> list[str]:
    """Accepts strings, or dicts with `content`/`question` (assistant turns ignored)."""
    out = []
    for turn in history or []:
        if isinstance(turn, str):
            out.append(turn)
        elif isinstance(turn, dict) and turn.get("role", "user") == "user":
            out.append(str(turn.get("content") or turn.get("question") or ""))
    return out


def resolve(question: str, manifest: dict, history=None,
            forced_ticker: str | None = None) -> Scope:
    by_ticker: dict[str, dict[int, dict]] = {}
    names: dict[str, str] = {}
    for f in manifest["filings"]:
        if f.get("status", "ok") != "ok":
            continue
        by_ticker.setdefault(f["ticker"], {})[f["fiscal_year"]] = f
        names[f["ticker"]] = f["company"]

    scope = Scope()
    available = ", ".join(f"{names[t]} ({t})" for t in sorted(by_ticker))

    def stop(decision: str, reason: str, message: str) -> Scope:
        scope.decision, scope.reason, scope.message = decision, reason, message
        scope.source_years, scope.filing_ids = [], []
        return scope

    found = find_corpus_companies(question, extra=names)
    masked = question
    for spans in found.values():
        for s, e in spans:
            masked = masked[:s] + " " * (e - s) + masked[e:]
    ordered = sorted(found, key=lambda t: found[t][0])
    unknown = find_unknown_companies(masked)
    unknown += [aliases().get(t, {}).get("names", [t])[0] for t in ordered if t not in by_ticker]
    scope.unknown_companies = unknown
    scope.tickers = [t for t in ordered if t in by_ticker]
    scope.comparison = bool(_COMPARE_RE.search(question))

    # An unindexed name beside an indexed one is usually a counterparty the
    # indexed filing discusses, unless the question compares the two.
    if unknown and (not scope.tickers or _VERSUS_RE.search(question)):
        return stop("abstain", "company_not_in_corpus",
                    f"No filing is indexed for {', '.join(unknown)}. Available: {available}.")
    if unknown:
        scope.assumptions.append(
            f"{', '.join(unknown)} is not indexed; answering from "
            f"{', '.join(names[t] for t in scope.tickers)}'s filing only.")

    if forced_ticker:
        if forced_ticker not in by_ticker:
            return stop("abstain", "company_not_in_corpus",
                        f"No filing is indexed for {forced_ticker}. Available: {available}.")
        if scope.tickers and forced_ticker not in scope.tickers:
            return stop("clarify", "ambiguous_company",
                        f"{forced_ticker} is selected but the question names "
                        f"{', '.join(scope.tickers)}. Which should be used?")
        scope.tickers = [forced_ticker]

    all_companies = False
    if not scope.tickers:
        if _ALL_RE.search(question):
            all_companies = True
            scope.tickers = sorted(by_ticker)
        else:
            for past in reversed(_history_texts(history)):
                prior = [t for t in find_corpus_companies(past, extra=names) if t in by_ticker]
                if prior:
                    scope.tickers = prior
                    scope.assumptions.append(
                        f"Company carried over from the previous question: {', '.join(prior)}.")
                    break
    if not scope.tickers:
        scope.needs_company = True
        return stop("clarify", "ambiguous_company",
                    f"Which company do you mean? Available: {available}.")

    # --- periods ---
    years, mentions = extract_years(question)
    asked = set(years)
    relevant = [f for t in scope.tickers for f in by_ticker[t].values()]
    for mention in mentions:
        label = _year_from_date(mention, relevant)
        if label is not None:
            asked.add(label)
    latest = max(max(by_ticker[t]) for t in scope.tickers)
    if _LAST_RE.search(question) and not asked:
        asked.add(latest)
        scope.assumptions.append(f"'Last year' read as the latest indexed fiscal year, {latest}.")
    if _PRIOR_RE.search(question):
        if asked:
            asked.add(min(asked) - 1)
        else:
            asked.add(latest - 1)
            if scope.comparison:
                asked.add(latest)
            scope.assumptions.append(
                f"'Prior year' read relative to the latest indexed fiscal year, {latest}.")

    used: dict[str, dict] = {}
    missing: list[str] = []
    for ticker in scope.tickers:
        filings = by_ticker[ticker]
        if not asked:
            newest = filings[max(filings)]
            used[newest["filing_id"]] = newest
            scope.assumptions.append(
                f"No fiscal year given; using FY {newest['fiscal_year']} for {ticker}.")
            continue
        oldest = min(filings)
        for year in sorted(asked):
            if year in filings:
                used[filings[year]["filing_id"]] = filings[year]
            elif oldest - year in (1, 2):
                used[filings[oldest]["filing_id"]] = filings[oldest]
                scope.assumptions.append(
                    f"{ticker} FY {year} figures are taken from the FY {oldest} filing.")
            else:
                missing.append(f"{ticker} FY {year}")

    # "as restated in its fiscal 2026 10-K" asks for that filing's own figures.
    named = {int(y) for y in _NAMED_FILING_RE.findall(question)}
    if len(named) == 1 and len(scope.tickers) == 1 and not missing:
        (year,), filings = named, by_ticker[scope.tickers[0]]
        if year in filings and all(year - 2 <= y <= year for y in asked):
            used = {filings[year]["filing_id"]: filings[year]}

    scope.years = sorted(asked) or sorted({f["fiscal_year"] for f in used.values()})
    # An all-companies question is answered from whichever filings cover the period.
    if missing and not (all_companies and used):
        have = "; ".join(
            f"{t}: {', '.join(map(str, sorted(by_ticker[t])))}" for t in scope.tickers)
        return stop("abstain", "period_not_in_corpus",
                    f"Not indexed: {', '.join(missing)}. Indexed fiscal years: {have}.")
    if missing:
        scope.assumptions.append(f"Not indexed and left out: {', '.join(missing)}.")
    scope.filing_ids = sorted(used)
    scope.source_years = sorted({f["fiscal_year"] for f in used.values()})
    scope.comparison = scope.comparison or len(scope.tickers) > 1 or len(scope.years) > 1
    return scope


# --- retrieval query ---

# Once the filings are filtered, company and period words only pull in cover
# pages, auditor reports and exhibit lists.
_SHORT_YEAR = r"\b(?:FY|fiscal(?:\s+years?)?)\s*['’]?\d\d(?!\d)"
_FULL_YEAR = (r"(?:\b(?:(?:(?:fiscal|calendar)(?:\s+years?)?|FY)\s*['’]?\s*))?"
              r"(?<![$\d,.A-Xa-x])(?<![A-Ea-eG-Zg-z]Y)20\d\d(?![\d%]|,\d|\.\d)(?:\s+fiscal(?:\s+year)?\b)?")
_PERIOD = (rf"(?:{_DATE_RE.pattern.replace('?P<month>', '?:').replace('?P<day>', '?:').replace('?P<year>', '?:')}"
           rf"|\b20\d\d-\d\d-\d\d\b|{_FULL_YEAR}|{_SHORT_YEAR})(?:['’]s\b)?")
_JOIN = r"(?:\s*(?:,\s*(?:and\s+)?|and\b|or\b|to\b|through\b|versus\b|vs\.?|-|–|—)\s*)"
_PERIOD_LEAD = (r"(?:\b(?:in|for|during|from|between|since|through|at|on|as\s+of|as\s+at|of|"
                r"(?:(?:fiscal\s+)?(?:year|quarter|period)s?\s+)?(?:ended|ending)(?:\s+on)?|"
                r"end\s+of)\s+(?:the\s+)?)*")
_PERIOD_RE = re.compile(
    rf"\(?\s*{_PERIOD_LEAD}{_PERIOD}(?:{_JOIN}{_PERIOD})*\s*\)?"
    r"|\b(?:(?:in|for|during|from)\s+)?last\s+(?:fiscal\s+)?year(?:['’]s)?\b", re.I)
_DOCUMENT = (r"(?:(?:Form\s+)?10-K(?:\s+(?:filing|report))?|"
             r"annual\s+report(?:\s+on\s+Form\s+10-K)?)(?![\w-])(?:['’]s)?")
_VERB_IN = r"(?:as\s+)?(?:reported|disclosed|stated|presented|described|shown|listed)\s+in"
_FILING_RE = re.compile(
    rf"\(?(?:\b(?:{_VERB_IN}|according\s+to|based\s+on|in|per|from)\s+)?"
    rf"(?:\b(?:its|the|their|an?)\s+)?(?:{_PERIOD}\s+)?\b{_DOCUMENT}"
    rf"(?:\s+for\s+(?:the\s+)?{_PERIOD})?\)?"
    rf"|\b{_VERB_IN}\b(?=\s*(?:[?.!,;]|$|{_PERIOD}))", re.I)
_DANGLING_RE = re.compile(
    r"(?:\b(?:in|for|of|during|from|at|on|to|by|with|than|versus|vs\.?|and|or|between|"
    r"as|its|their|the)\b\s*)+(?=[?.!,;:)]|$)", re.I)
# A company alias that names a business segment says what is being asked about.
_SEGMENT_NAMES = {"amazon web services"}


# legal suffix and possessive that belong to the name before them
_SUFFIX_RE = re.compile(
    r"(?:,?\s+(?:Inc|Corp|Corporation|Company|Co)\b\.?)?(?:['’]s\b|(?<=s)['’])?")


def _cut(text: str, pattern: re.Pattern) -> str:
    """Remove matches, leaving alone any that touch a year which is not a period."""
    masked = mask_year_traps(text)

    def replace(m: re.Match) -> str:
        return m.group() if masked[m.start():m.end()] != m.group() else " "

    return pattern.sub(replace, text)


def _cut_companies(text: str, tickers: list[str], names: dict[str, str]) -> str:
    extra = {t: names.get(t, t) for t in tickers}
    found = find_corpus_companies(text, extra=extra, brands=False)
    spans: list[tuple[int, int]] = []
    for start, end in sorted((s for t in tickers for s in found.get(t, [])),
                             key=lambda s: (s[0], -s[1])):
        if spans and start < spans[-1][1]:
            continue
        if text[start:end].lower() in _SEGMENT_NAMES:
            spans.append((start, end))  # recorded so names inside it are skipped
            continue
        end = _SUFFIX_RE.match(text, end).end()
        lead = re.search(r"\bthe\s+$", text[:start], re.I)
        spans.append((lead.start() if lead else start, end))
    spans = [(s, e) for s, e in spans if text[s:e].lower() not in _SEGMENT_NAMES]
    # "between Apple and Microsoft" goes as one piece, connectors included.
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and re.fullmatch(
                r"\s*(?:,\s*)?(?:(?:and|or|versus|vs\.?|than|compared\s+(?:to|with))\b\s*)?",
                text[merged[-1][1]:start], re.I):
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    for start, end in reversed(merged):
        lead = re.search(r"\b(?:between|at|for)\s+$", text[:start], re.I)
        text = text[:lead.start() if lead else start] + " " + text[end:]
    return text


def _tidy(text: str) -> str:
    previous = None
    while text != previous:
        previous = text
        text = re.sub(r"\(\s*[,;]?\s*\)", " ", text)
        text = re.sub(r"\s+", " ", text)
        text = re.sub(r"\s+(?=[?.!,;:)])", "", text)
        text = re.sub(r"([,;:])(?=[?.!,;:])", "", text)
        text = _DANGLING_RE.sub("", text)
        text = text.strip().lstrip(",;:.- ")
    return text[:1].upper() + text[1:]


def focus_query(question: str, scope: Scope, names: dict[str, str] | None = None) -> str:
    """The question without what the filing filter already settles.

    Drops the resolved companies, reporting periods and references to the filing
    itself. `names` maps tickers that have no alias entry to a company name.
    Returns the question unchanged if fewer than two content words would remain.
    """
    from .store import tokenize

    text = _cut_companies(question, scope.tickers, names or {})
    text = _cut(_cut(text, _FILING_RE), _PERIOD_RE)
    if text == question:
        return question
    text = _tidy(text)
    return text if len(tokenize(text)) >= 2 else question
