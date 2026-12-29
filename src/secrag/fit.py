"""Does a supported answer answer the question that was asked?

`grounding` checks that every figure is in the passage it cites. That still lets through a
real figure for something else: a share count when the question asked for equity, one of the
two years, a single quarter. These checks compare the figures that survived with the kind
of amount, the companies and the years the question names. They only ever refuse.

They cannot tell close definitions apart, such as net income with or without the part that
belongs to minority owners.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

CHECKS = ("admits_missing", "wrong_context", "wrong_kind", "incomplete")


@dataclass
class Figure:
    """One checked figure of an accepted claim, with what its source says about it."""
    claim: int
    kind: str                                         # money | per_share | shares | percent
    year: int | None = None
    tickers: set[str] = field(default_factory=set)
    labels: set[str] = field(default_factory=set)      # table row labels; empty for prose
    context: set[str] = field(default_factory=set)     # quarter | discontinued | parent_only
    calculated: bool = False                           # worked out from cited figures, not printed
    value: Decimal | None = None                       # as written, without its unit
    places: int = 0                                    # decimals as written
    unit: Decimal | None = None                        # what one written unit is worth: 1000000 for millions
    filings: set[str] = field(default_factory=set)     # filings of the cited passages that print it


# --- what the question asks for ---

_PER_SHARE = re.compile(r"\bper[- ](?:\w+[- ]){0,2}share\b|\beach (?:\w+ ){0,2}share\b|\bEPS\b|\ba share\b", re.I)
_SHARES = re.compile(r"\b(?:how many|number of|count of)\b[^?]{0,60}\bshares\b|\bshares outstanding\b", re.I)
_PERCENT = re.compile(r"%|\bpercent(?:age)?\b|\brates?\b|\bmargins?\b|\bratio\b|\bproportion\b|"
                      r"\b(?:share|fraction|portion) of\b|\bhow (?:fast|quickly)\b|\bhow much of\b", re.I)
_CHANGE = re.compile(r"\b(?:by how much|difference|chang\w*|mov(?:e|ed)|gr[eo]w\w*|increas\w*|decreas\w*|"
                     r"declin\w*|r[io]se|f[ae]ll|drop\w*|how much (?:more|less|higher|lower|larger|smaller))\b", re.I)
_BOTH_AMOUNTS = re.compile(r"\bfrom what to what\b", re.I)
_MONEY_WORD = (r"(?:revenues?|sales|income|profits?|earnings|loss(?:es)?|expenses?|costs?|spending|cash|debt|"
               r"borrowings?|assets|liabilities|equity|inventor(?:y|ies)|receivables?|payables?|dividends?|"
               r"buybacks?|repurchases?|goodwill|tax(?:es)?|depreciation|amortization|expenditures?|investments?)")
_HOW_MUCH = re.compile(r"\bhow much\b|\bwhat (?:dollar )?amount\b|\bin dollars\b", re.I)
# Sentences that ask for a figure when they also hold a money word.
_WANTS_FIGURE = re.compile(
    r"\bwhat(?:'s| was| were| is| are)\b|\bwhose\b|\bwhich company\b|\bcompar(?:ed?|ing)\b|"
    r"\bwhat (?:share|percent(?:age)?|proportion|fraction)\b|"
    r"\b(?:higher|larger|bigger|greater|lower|smaller)\b[^?]*\bor\b|"
    r"\bwhat did\b[^?]*\b(?:pay|spend|earn|make|owe|hold|have|report|take in|bring in|buy back)\b|"
    r"\bhow did\b[^?]*\b(?:change|move|grow)\b", re.I)
_QUESTION_WORD = re.compile(r"\b(?:who|what|when|where|why|which|how|whose|do|does|did|is|are|was|were|has|had|have|"
                            r"can|could|will|would|should)\b", re.I)
# Words of a request for an explanation. When in doubt the answer is left alone.
_EXPLAIN = re.compile(
    r"\bwhy\b|\breasons?\b|\bdr(?:ove|ives?|iven|ivers?)\b|\bcaus\w*|\bled to\b|\bpushed\b|\bcontribut\w*|"
    r"\b(?:describe|explain|discuss|summari[sz]e|outline)\b|\bfactors?\b|\brisks?\b|\bpolic(?:y|ies)\b|"
    r"\bstrateg\w*|\brestrict\w*|\bcovenants?\b|\bterms\b|\bmethods?\b|\brecogni[sz]\w*|\baccounting\b|"
    r"\b(?:sources?|types?|kinds?|nature|components?|effects?|impact|purpose|treatment) (?:of|on)\b|"
    r"\b(?:main|key|primary|biggest) \w+|\bsay\b|\bexpect\w*|\bplans?\b", re.I)


def asked_kinds(question: str) -> set[str] | None:
    """Kinds of amount that could answer the question. None when it asks for something else,
    or when that is not clear: then no check applies."""
    if _SHARES.search(question) and not _PER_SHARE.search(question):
        return {"shares"}
    figure = _HOW_MUCH.search(question) or (
        not _EXPLAIN.search(question)
        and (_WANTS_FIGURE.search(question) or _BOTH_AMOUNTS.search(question)
             or not _QUESTION_WORD.search(question))
        and (_PER_SHARE.search(question) or re.search(rf"\b{_MONEY_WORD}\b|\bspent\b", question, re.I)
             or _PERCENT.search(question)))
    if not figure:
        return None
    if _PER_SHARE.search(question):
        kinds = {"per_share"}
    elif _PERCENT.search(question):
        kinds = {"percent", "money", "per_share"}
    else:
        kinds = {"money"}
    if _CHANGE.search(question) and not _BOTH_AMOUNTS.search(question):
        kinds = kinds | {"percent"}
    return kinds


_EACH_YEAR = re.compile(r"\b(?:each|every) (?:fiscal )?year\b|\bannually\b|\byear by year\b", re.I)


def asked_years(question: str, years: list[int]) -> list[int]:
    """The years that need a figure. `scope` fills in the middle of "from 2023 to 2025",
    and counts the year of a filing named only as the place to look."""
    look_in = {int(y) for y in re.findall(
        r"\b(20\d\d)\s+(?:10-K|annual report|filing|report)\b", question, re.I)}
    rest = re.sub(r"\b20\d\d\s+(?:10-K|annual report|filing|report)\b", " ", question, flags=re.I)
    years = [y for y in years if y not in look_in or str(y) in rest]
    if _EACH_YEAR.search(question):
        return years
    named = {y for y in years if re.search(rf"(?<!\d)(?:20|FY\s?|['’]){y % 100:02d}(?!\d)", rest, re.I)}
    return [y for i, y in enumerate(years) if i in (0, len(years) - 1) or y in named]


# --- what the source says about a figure ---

_CONTEXT = {
    "quarter": re.compile(r"\bquarter(?:s|ly)?\b|\bthree months ended\b", re.I),
    "discontinued": re.compile(r"\bdiscontinued operations?\b", re.I),
    "parent_only": re.compile(r"\bparent[- ]company[- ]only\b|\(parent company\)|\bof registrant\b|"
                              r"\bparent company (?:condensed|financial)\b", re.I),
}
_NOT_DISCONTINUED = re.compile(r"\b(?:continuing|excluding|recast|excludes?|other than)\b", re.I)


def contexts(label: str, header: str, heading: str, meta: dict) -> set[str]:
    """Reasons a figure may cover less than the whole company and year."""
    out = set()
    if _CONTEXT["quarter"].search(header) or _CONTEXT["quarter"].search(label):
        out.add("quarter")
    for text in (label, heading, meta.get("subsection") or ""):
        if _CONTEXT["discontinued"].search(text) and not _NOT_DISCONTINUED.search(text):
            out.add("discontinued")
        if _CONTEXT["parent_only"].search(text):
            out.add("parent_only")
    # Schedules after the statements repeat them for the parent company alone.
    title = meta.get("subsection") or ""
    if str(meta.get("item")) == "15" and re.match(r"\s*condensed\b(?!.*consolidated)", title, re.I):
        out.add("parent_only")
    return out


# --- the checks ---

_SOURCE_WORD = r"(?:sources?|passages?|excerpts?|text|filings?|documents?|context|information|data)"
_GIVE = r"(?:provide|contain|include|state|disclose|specify|give|mention|report|show|list)"
_GIVEN = r"(?:provided|contained|included|stated|disclosed|specified|given|mentioned|reported|shown|listed|available|found)"
_MISSING = re.compile(
    rf"\b{_SOURCE_WORD}\b[^.;]{{0,30}}\b(?:do|does|did)(?: not|n't)\b[^.;]{{0,25}}\b{_GIVE}\b|"
    rf"\b(?:is|are|was|were)(?: not|n't)\b(?:\s+\w+){{0,2}}\s+{_GIVEN}\b[^.;]{{0,30}}\b{_SOURCE_WORD}\b|"
    rf"\b(?:is|are|was|were)(?: not|n't)\b(?:\s+\w+){{0,2}}\s+(?:provided|available|disclosed|given|stated)\s*(?:[.;,]|$)", re.I)
_PLAIN = {"total", "net", "balance", "the", "and", "for", "from", "other", "year", "years", "ended", "at",
          "of", "in", "as", "to", "by", "on"}


def admits_missing(text: str) -> bool:
    return bool(_MISSING.search(text))


def _words(labels: set[str]) -> set[str]:
    found = {w for label in labels for w in re.findall(r"[a-z]{3,}", label.lower())}
    return {w.rstrip("s") for w in found} - _PLAIN


def _same_item(a: Figure, b: Figure) -> bool:
    """False only when both figures have telling row labels with no word in common."""
    left, right = _words(a.labels), _words(b.labels)
    return not left or not right or bool(left & right)


def check(question: str, scope, claims: list[str], figures: list[Figure],
          checks=CHECKS, names: dict[str, str] | None = None) -> tuple[str, str] | None:
    """(check that failed, what is missing) or None when the answer fits. `names`: ticker -> company."""
    kinds = asked_kinds(question)
    if kinds is None:
        return None

    if "admits_missing" in checks:
        for text in claims:
            if admits_missing(text):
                return "admits_missing", "The model said the passages do not give the figure."

    if "wrong_context" in checks:
        usable = [f for f in figures if not any(not _CONTEXT[c].search(question) for c in f.context)]
        if figures and not usable:
            return "wrong_context", "The figures found cover only part of the company or the year."
        figures = usable

    fitting = [f for f in figures if f.kind in kinds]
    if _CHANGE.search(question) and not _BOTH_AMOUNTS.search(question) \
            and any(f.calculated or f.kind == "percent" for f in fitting):
        return None  # the size of the change is itself the answer
    fitting = [f for f in fitting if not f.calculated]
    if "wrong_kind" in checks and not fitting:
        return "wrong_kind", "The passages found do not give the amount asked for."

    if "incomplete" in checks and getattr(scope, "comparison", False):
        tickers, years = list(scope.tickers), asked_years(question, list(scope.years))
        if len(tickers) > 1:
            for ticker in tickers:
                if not any(ticker in f.tickers for f in fitting):
                    return "incomplete", f"No matching figure was found for {(names or {}).get(ticker, ticker)}."
        elif len(years) > 1:
            undated = [f for f in fitting if f.year is None]
            sides = [[f for f in fitting if f.year == year] or undated for year in years]
            for year, side in zip(years, sides):
                if not side:
                    return "incomplete", f"No matching figure was found for fiscal {year}."
            if not any(_same_item(a, b) for a in sides[0] for b in sides[-1]):
                return "incomplete", "The figures found for the two years are for different items."
    return None
