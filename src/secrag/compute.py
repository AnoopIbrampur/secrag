"""Carry out a plan: read the facts, calculate, and word the result.

Every figure shown is a tagged fact or simple arithmetic on tagged facts, each listed with the
facts it used. No language model writes a number here. When a comparison lacks one side there is
no conclusion, only what was found and what is missing.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, Field

from . import resolve
from .factstore import Fact, FactStore
from .resolve import Metric, Plan

MILLION = Decimal(10**6)


class FactOut(BaseModel):
    """One verified figure and where it is printed."""
    id: str
    ticker: str
    company: str
    metric: str                 # catalogue key, or tag:<concept>
    name: str
    definition: str
    concept: str
    standard: bool              # a US GAAP tag, not one the company made up
    fiscal_year: int
    period_start: str | None
    period_end: str
    unit: str
    value: str                  # signed, in whole units
    display: str
    printed: str                # as it stands in the cell
    row_label: str
    filing_id: str
    url: str
    caveat: str = ""            # how this differs from the usual measure of that name
    turned: bool = False        # shown with the printed sign, which is the opposite of the tag's
    notes: list[str] = Field(default_factory=list)


class Calculation(BaseModel):
    kind: Literal["difference", "percent_change", "percentage", "multiple", "subtraction"]
    of: list[str]               # fact ids, in order
    value: str
    display: str


class Missing(BaseModel):
    ticker: str
    company: str
    fiscal_year: int
    name: str
    why: str
    passages: list[int] = Field(default_factory=list)  # sources[].n from a second search for just this figure


@dataclass
class Outcome:
    verification: str           # verified | ambiguous | insufficient
    text: str
    claims: list[tuple[str, list[str]]] = field(default_factory=list)   # (sentence, fact ids)
    facts: list[FactOut] = field(default_factory=list)
    calculations: list[Calculation] = field(default_factory=list)
    missing: list[Missing] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)


# --- wording ---

def _round(value: Decimal, places: int) -> str:
    return f"{value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP):,f}"


def _trim(text: str) -> str:
    return text.rstrip("0").rstrip(".") if "." in text else text


def _percent(value: Decimal) -> str:
    """One decimal, or two significant digits below 1%, where one decimal would hide much of the figure."""
    size = abs(value)
    return f"{_round(value, 1 if size >= 1 or not size else 1 - size.adjusted())}%"


def show(value: Decimal, unit: str, scale: int = 6, printed: str = "") -> str:
    """The value with its unit, at the precision it was printed."""
    sign, size = ("-" if value < 0 else ""), abs(value)
    places = len(printed.split(".")[1]) if "." in printed else 0
    if unit == "pure":
        return f"{sign}{_trim(_round(size * 100, 2))}%"
    if unit.startswith("USD/"):
        return f"{sign}${_round(size, max(2, places))} per share"
    dollar, tail = ("$", "") if unit == "USD" else ("", " shares" if unit == "shares" else f" {unit}")
    if scale >= 9 and size >= 10**9:
        return f"{sign}{dollar}{_round(size / 10**9, places)} billion{tail}"
    if size >= MILLION:
        return f"{sign}{dollar}{_trim(_round(size / MILLION, 3))} million{tail}"
    return f"{sign}{dollar}{_trim(_round(size, 2))}{tail}"


def _date(text: str) -> str:
    day = date.fromisoformat(text)
    return f"{day:%B} {day.day}, {day.year}"


def short_name(ticker: str, fallback: str) -> str:
    from .scope import aliases

    return (aliases().get(ticker, {}).get("names") or [fallback])[0]


def _its(name: str) -> str:
    return name + ("'" if name.endswith("s") else "'s")


def _article(name: str) -> str:
    return "a " if name.startswith("difference") else "" if name in ("free cash flow", "working capital") or " as a percentage of " in name else \
        "an " if name[0] in "aeiou" else "a "


# --- reading ---

def _read(store: FactStore, metric: Metric, ticker: str, year: int,
          allowed: list[str] | None, printed: str = "") -> tuple[Fact | None, Fact | None, str, str]:
    """(fact, restated value, caveat, why there is none)"""
    if store.filing_for(ticker, year, allowed) is None:
        return None, None, "", "no indexed filing reports that year"
    fits = []
    for concept in metric.concepts:
        found = store.lookup(ticker, concept, year, metric.instant, allowed)
        if found.conflict:
            return None, None, "", "the filing tags two different figures for it"
        if found.fact and found.fact.unit == metric.unit:
            fits.append(found)
    if fits:
        first = fits[0]
        if named := next((f for f in fits if f.fact.concept == printed), None):  # the line that has exactly the name asked for
            return named.fact, named.restated, "", ""
        if any(not f.fact.agrees(first.fact) for f in fits[1:]):
            # Companies use neighbouring tags for different lines. The one on the primary statement is the
            # headline figure; without that there is no safe choice.
            first = next((f for f in fits if store.on_face(f.fact, metric.statement)), None)
            if first is None:
                given = "; ".join(f'"{f.fact.label or f.fact.concept.split(":")[1]}" '
                                  f"{show(f.fact.value, f.fact.unit, f.fact.scale, f.fact.displayed)}" for f in fits)
                return None, None, "", f"the filing gives different figures that fit the name ({given})"
        return first.fact, first.restated, "", ""
    why = "the company does not report a whole-company figure under this name"
    for concept, note, usable in metric.near:
        found = store.lookup(ticker, concept, year, metric.instant, allowed)
        if found.fact and found.fact.unit == metric.unit:
            if usable:
                return found.fact, found.restated, note, ""
            shown = show(found.fact.value, found.fact.unit, found.fact.scale, found.fact.displayed)
            why += f'. The nearest line is "{found.fact.label or concept.split(":")[1]}", {shown}, which is not the same: {note[0].lower()}{note[1:].rstrip(".")}'
            break
    return None, None, "", why


def _printed_the_other_way(store: FactStore, fact: Fact) -> bool:
    """The company's line counts up what its tag counts down: "Foreign currency adjustments 191" is tagged as a gain
    of -191. An answer that uses the line's own name must use the line's own sign."""
    ticker = store.filings[fact.filing_id]["ticker"]
    same = [f for fid, filing in store.filings.items() if filing["ticker"] == ticker for f in store.by_filing.get(fid, ())
            if f.concept == fact.concept and f.label == fact.label and f.consolidated and f.value and f.bracketed is not None]
    return any(f.value < 0 and not f.bracketed for f in same) and not any(f.value < 0 and f.bracketed for f in same)


class _Reader:
    def __init__(self, store: FactStore, allowed: list[str] | None, added_year: int | None = None, printed: dict | None = None):
        self.store, self.allowed, self.added_year = store, allowed, added_year
        self.printed = printed or {}
        self.facts: dict[str, FactOut] = {}
        self.missing: list[Missing] = []
        self.names = {f["ticker"]: f["company"] for f in store.filings.values()}

    def company(self, ticker: str) -> str:
        return short_name(ticker, self.names.get(ticker, ticker))

    def get(self, metric: Metric, ticker: str, year: int) -> FactOut | None:
        fact, restated, caveat, why = _read(self.store, metric, ticker, year, self.allowed, self.printed.get(ticker, ""))
        if fact is None and year == self.added_year:  # not in the filing asked about, so use that year's own
            fact, restated, caveat, why = _read(self.store, metric, ticker, year, None)
        notes: list[str] = []
        turned = metric.reverse or bool(fact) and metric.key.startswith("tag:") and _printed_the_other_way(self.store, fact)
        if turned:
            if fact:
                notes.append(f"Shown with the sign the filing prints. Its tag counts the other way: {show(fact.value, fact.unit, fact.scale, fact.displayed)}.")
            fact, restated = (f and replace(f, value=-f.value) for f in (fact, restated))
        if fact is None:
            self.missing.append(Missing(ticker=ticker, company=self.company(ticker), fiscal_year=year,
                                        name=metric.name, why=why))
            return None
        if restated:
            later = self.store.filings[restated.filing_id]["fiscal_year"]
            notes.append(f"The fiscal {later} filing gives {show(restated.value, restated.unit, restated.scale, restated.displayed)} "
                         f"for the same year, so the figure was later revised.")
        if fact.concept == self.printed.get(ticker):
            for concept in metric.concepts:
                near = self.store.lookup(ticker, concept, year, metric.instant, self.allowed).fact
                if near and near.label and near.unit == fact.unit and not near.agrees(fact):
                    notes.append(f'The filing also gives "{near.label}": {show(near.value, near.unit, near.scale, near.displayed)}.')
        for key in metric.see_also:
            other = resolve.catalogue()["metrics"][key]
            near, _, _, _ = _read(self.store, other, ticker, year, self.allowed)
            if near and near.concept != fact.concept and not near.agrees(fact):
                notes.append(f"Not the same as {other.name}: {show(near.value, near.unit, near.scale, near.displayed)}.")
        out = FactOut(id=fact.id, ticker=ticker, company=self.company(ticker), metric=metric.key, name=metric.name,
                      definition=metric.definition, concept=fact.concept, standard=fact.standard, fiscal_year=year,
                      period_start=fact.start, period_end=fact.end, unit=fact.unit, value=str(fact.value),
                      display=show(fact.value, fact.unit, fact.scale, fact.displayed), printed=fact.displayed,
                      row_label=fact.label, filing_id=fact.filing_id, url=self.store.url(fact), caveat=caveat, notes=notes, turned=turned)
        self.facts.setdefault(out.id + metric.key, out)
        return out


def sentence(f: FactOut) -> str:
    when = f"at the end of fiscal {f.fiscal_year} ({_date(f.period_end)})" if f.period_start is None \
        else f"in fiscal {f.fiscal_year} (year ended {_date(f.period_end)})"
    return f"{f.company} reported {f.name} of {f.display} {when}{f' ({f.caveat})' if f.caveat else ''}."


def _mixed(facts: list[FactOut]) -> str:
    """How the sides of a comparison differ in what they measure, or ""."""
    if len({f.turned for f in facts}) > 1:
        return "signs"
    if len({bool(f.caveat) for f in facts}) > 1 or len({f.caveat for f in facts}) > 1:
        return "differs"
    return "tags" if len({f.concept for f in facts}) > 1 else ""


def _apart(facts: list[FactOut]) -> tuple[str, list[str]]:
    if len({f.turned for f in facts}) > 1:
        return ("No comparison is given, because one of these lines is printed with the opposite sign to its tag, so a gain could be ranked "
                "against a loss.", [f.id for f in facts])
    odd = [f for f in facts if f.caveat]
    return ("No comparison is given, because the figures do not measure the same thing: "
            + "; ".join(f"{f.company}, fiscal {f.fiscal_year}, is {f.caveat}" for f in odd) + ".", [f.id for f in facts])


def _tag_note(facts: list[FactOut]) -> str:
    used = "; ".join(f"{f.company} {f.fiscal_year}: {f.concept.split(':')[1]}" for f in facts)
    return f"These figures carry different tags for the same line, so their definitions may differ slightly ({used})."


# --- calculating ---

def _size(a: FactOut, b: FactOut) -> str:
    """The absolute gap between two figures, worded in their unit."""
    gap = abs(Decimal(a.value) - Decimal(b.value))
    if a.unit == "pure":
        return f"{_trim(_round(gap * 100, 2))} percentage points"
    return show(gap, a.unit)


def _gap(a: FactOut, b: FactOut) -> Calculation:
    return Calculation(kind="difference", of=[a.id, b.id], value=str(Decimal(a.value) - Decimal(b.value)),
                       display=_size(a, b))


def _change(old: FactOut, new: FactOut) -> Calculation | None:
    """Percent change. None from zero or below, where a percentage misleads."""
    before, after = Decimal(old.value), Decimal(new.value)
    if before <= 0 or after < 0 or old.unit == "pure":
        return None
    change = (after - before) / before * 100
    return Calculation(kind="percent_change", of=[old.id, new.id], value=str(change / 100),
                       display=_percent(abs(change)))


def _ratio(plan: Plan, a: FactOut, b: FactOut) -> Calculation | None:
    x, y, op = Decimal(a.value), Decimal(b.value), plan.ratio.op
    if op == "-":
        return Calculation(kind="subtraction", of=[a.id, b.id], value=str(x - y), display=show(x - y, a.unit))
    if y <= 0:
        return None
    if op == "/":
        return Calculation(kind="percentage", of=[a.id, b.id], value=str(x / y), display=_percent(x / y * 100))
    return Calculation(kind="multiple", of=[a.id, b.id], value=str(x / y), display=_round(x / y, 2))


def run(plan: Plan, store: FactStore, allowed: list[str] | None = None) -> Outcome:
    reader = _Reader(store, allowed, plan.added_year, plan.printed)
    if plan.options:
        return _options(plan, reader)
    if plan.ratio:
        return _ratios(plan, reader)

    claims: list[tuple[str, list[str]]] = []
    calculations: list[Calculation] = []
    ends: list[str] = []
    for metric in plan.metrics:
        grid = {(t, y): reader.get(metric, t, y) for t in plan.tickers for y in plan.years}
        have = [f for f in grid.values() if f]
        if plan.operation == "rank":
            ends += _rank(plan, metric, have, claims)
            continue
        claims += [(sentence(f), [f.id]) for f in have]
        if len(have) < len(grid):
            continue
        sets = [[grid[t, year] for t in plan.tickers] for year in plan.years] if plan.operation == "compare_companies" else []
        spans = [[grid[t, y] for y in sorted(plan.years)] for t in plan.tickers] if len(plan.years) > 1 else []
        for i, facts in enumerate([*sets, *spans]):
            mixed = _mixed(facts)
            if mixed in ("differs", "signs"):
                claims.append(_apart(facts))
                continue
            if mixed:
                ends.append(_tag_note(facts))
            if i < len(sets):
                ends += _between(metric, facts, facts[0].fiscal_year, claims, calculations)
            else:
                _over_time(metric, facts, claims, calculations)
    return _finish(plan, reader, claims, calculations, ends)


def _between(metric: Metric, facts: list[FactOut], year: int, claims, calculations) -> list[str]:
    order = sorted(facts, key=lambda f: Decimal(f.value), reverse=True)
    top, rest = order[0], order[1:]
    if Decimal(top.value) == Decimal(rest[0].value):
        claims.append((f"The figures for {top.company} and {rest[0].company} are equal in fiscal {year}.", [f.id for f in order]))
    else:
        gap = _gap(top, rest[0])
        calculations.append(gap)
        minus = " (both are negative, so it is the smaller outflow)" if Decimal(top.value) < 0 else ""
        than = rest[0].company if len(rest) == 1 else f"the next, {rest[0].company},"
        claims.append((f"{_its(top.company)} figure was higher than {than if len(rest) > 1 else _its(than)} by "
                       f"{gap.display} in fiscal {year}{minus}.", [f.id for f in order]))
    days = [date.fromisoformat(f.period_end) for f in facts]
    return [f"The fiscal years end on different dates: " + ", ".join(
        f"{f.company} {_date(f.period_end)}" for f in facts) + "."] if (max(days) - min(days)).days > 45 else []


def _over_time(metric: Metric, facts: list[FactOut], claims, calculations) -> None:
    old, new = facts[0], facts[-1]
    before, after = Decimal(old.value), Decimal(new.value)
    span = f"from fiscal {old.fiscal_year} to fiscal {new.fiscal_year}"
    if before == after:
        claims.append((f"It did not change {span}.", [old.id, new.id]))
        return
    gap, change = _gap(new, old), _change(old, new)
    calculations += [c for c in (gap, change) if c]
    share = f", or {change.display}," if change else ""
    if change is None and new.unit != "pure":
        span += ". No percentage is given, because one of the figures is zero or negative"
    claims.append((f"{_its(new.company)} figure {'rose' if after > before else 'fell'} by {gap.display}{share} {span}.",
                   [old.id, new.id]))


def _rank(plan: Plan, metric: Metric, have: list[FactOut], claims) -> list[str]:
    for year in plan.years:
        order = sorted((f for f in have if f.fiscal_year == year), key=lambda f: Decimal(f.value),
                       reverse=not plan.lowest)
        if not order:
            continue
        first = order[0]
        claims.append((f"Of the {len(order)} indexed companies that report it, {first.company} had the "
                       f"{'lowest' if plan.lowest else 'highest'} {metric.name} for fiscal {year}: {first.display}.", [first.id]))
        rest = "; ".join(f"{f.company} {f.display}" for f in order[1:])
        if rest:
            claims.append((f"Then: {rest}.", [f.id for f in order[1:]]))
    return ["Fiscal years end on different dates, and only the indexed companies are ranked."]


def _ratios(plan: Plan, reader: _Reader) -> Outcome:
    claims, calculations, results = [], [], {}
    for ticker in plan.tickers:
        for year in plan.years:
            a, b = (reader.get(m, ticker, year) for m in plan.metrics)
            if not (a and b):
                continue
            result = _ratio(plan, a, b)
            if result is None:
                reader.missing.append(Missing(ticker=ticker, company=a.company, fiscal_year=year, name=plan.ratio.name,
                                              why="the figure to divide by is zero or negative"))
                continue
            calculations.append(result)
            results[ticker, year] = result
            how = {"-": "less", "/": "divided by", "x": "divided by"}[plan.ratio.op]
            claims.append((f"{a.company} had {_article(plan.ratio.name)}{plan.ratio.name} of {result.display} for fiscal {year}: "
                           f"{a.name} of {a.display} {how} {b.name} of {b.display}.", [a.id, b.id]))
    whole = len(results) == len(plan.tickers) * len(plan.years)
    if whole and len(results) > 1:
        def used(keys):
            return [i for k in keys for i in results[k].of]

        if plan.operation in ("compare_companies", "rank"):
            for year in plan.years:
                keys = sorted(((t, year) for t in plan.tickers), key=lambda k: Decimal(results[k].value), reverse=not plan.lowest)
                claims.append((f"{_its(reader.company(keys[0][0]))} figure was the {'lowest' if plan.lowest else 'higher' if len(keys) == 2 else 'highest'} "
                               f"in fiscal {year}.", used(keys)))
        elif plan.operation == "compare_years":
            old, new = ((plan.tickers[0], y) for y in (min(plan.years), max(plan.years)))
            x, y = Decimal(results[old].value), Decimal(results[new].value)
            claims.append((f"It {'rose' if y > x else 'fell' if y < x else 'did not change'} from fiscal {old[1]} to fiscal {new[1]}.",
                           used([old, new])))
    return _finish(plan, reader, claims, calculations, [])


def _options(plan: Plan, reader: _Reader) -> Outcome:
    """The wording fits several metrics. If the company reports one, or all agree, that answers it."""
    found: dict[str, list[FactOut]] = {}
    for metric in plan.options:
        facts = [f for t in plan.tickers for y in plan.years if (f := reader.get(metric, t, y))]
        if len(facts) == len(plan.tickers) * len(plan.years):
            found[metric.key] = facts
    values = {tuple(f.value for f in facts) for facts in found.values()}
    if len(values) == 1:
        key = next(iter(found))
        settled = Plan([m for m in plan.options if m.key == key], None, plan.tickers, plan.years, plan.operation,
                       plan.lowest, read_by=plan.read_by)
        out = run(settled, reader.store, reader.allowed)
        # the measure that covers every company is not what one of them prints under this name: say so
        for f in (f for f in reader.facts.values() if plan.mismatch and f.metric != key and all(f.value != x.value for x in out.facts)):
            text = f'{_its(f.company)} own line "{f.row_label.strip(" :")}" is {f.display}, under another tag ({resolve.tag_words(f.concept)}).'
            out.claims.append((text, [f.id]))
            out.facts.append(f)
            out.text += " " + text
        return out
    if not found:
        return _finish(plan, reader, [], [], [])
    claims = [(sentence(f), [f.id]) for facts in found.values() for f in facts]
    names = [m.name for m in plan.options if m.key in found]
    return Outcome("ambiguous", "The question could mean " + ", ".join(names[:-1]) + f" or {names[-1]}, which are "
                   "different figures. " + " ".join(t for t, _ in claims), claims, list(reader.facts.values()))


def _finish(plan: Plan, reader: _Reader, claims, calculations, assumptions: list[str]) -> Outcome:
    facts = list(reader.facts.values())
    if plan.operation == "rank" and claims:
        gone = sorted({m.company for m in reader.missing})
        if gone:
            assumptions = [*assumptions, f"Left out, because they do not report it: {', '.join(gone)}."]
        return Outcome("verified", " ".join(t for t, _ in claims), claims, facts, calculations, reader.missing, assumptions)
    if reader.missing:
        lines = [f"{m.name} for {m.company}, fiscal {m.fiscal_year}: {m.why}" for m in reader.missing]
        text = "Not enough evidence to answer. " + (plan.mismatch or "Missing: " + "; ".join(lines) + ".")
        if facts:
            text += " What was found is shown below, without a conclusion."
        return Outcome("insufficient", text, [(sentence(f), [f.id]) for f in facts], facts, [], reader.missing, assumptions)
    return Outcome("verified", " ".join(t for t, _ in claims), claims, facts, calculations, [], assumptions)
