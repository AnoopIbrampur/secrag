"""Deterministic checks of model claims against the passages they cite.

This shows that a figure appears in a cited passage, for the named company and
period. It does not show that the sentence means what the passage means: a right
number attached to the wrong row label passes, and a claim without numbers is
checked only for citation, company and period.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, Field

from . import fit, scope as scope_mod


class Claim(BaseModel):
    text: str
    citations: list[int] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    verification: str = ""      # verified | text_supported; "" when facts are not in use
    facts: list[str] = Field(default_factory=list)      # ids of the tagged cells behind it


class RejectedClaim(BaseModel):
    text: str
    citations: list[int] = Field(default_factory=list)
    reason: str
    detail: str = ""


class Check(BaseModel):
    claim: int
    check: str
    detail: str = ""


class ValidationReport(BaseModel):
    accepted: list[Claim] = Field(default_factory=list)
    rejected: list[RejectedClaim] = Field(default_factory=list)
    checks: list[Check] = Field(default_factory=list)
    figures: list = Field(default_factory=list, exclude=True)  # fit.Figure, accepted claims only


# --- numbers ---

_SCALES = {"thousand": Decimal(10**3), "million": Decimal(10**6),
           "billion": Decimal(10**9), "trillion": Decimal(10**12),
           "bn": Decimal(10**9), "m": Decimal(10**6), "b": Decimal(10**9)}

_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9.,])(?<![A-Za-z]-)"
    r"(?P<open>\()?\s?(?P<sign>[-−])?(?P<cur1>\$)?\s?(?P<open2>\()?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\d]|[A-Za-z](?<![MBmb]))"
    r"(?P<close>\))?"
    r"(?:\s?(?P<unit>%|percent(?:age points?)?\b|basis points?\b|bps\b|"
    r"(?:thousand|million|billion|trillion)s?\b|bn\b|[MB]\b))?")

_MONTH = (r"(?:January|February|March|April|May|June|July|August|September|October|"
          r"November|December|(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\b\.?)")
_NOT_QUANTITIES = [
    r"\[\s*\d+(?:\s*,\s*\d+)*\s*\]",                       # citation markers
    rf"\b{_MONTH}\s+\d{{1,2}}\b(?:,?\s+(?:19|20)\d\d\b)?",  # dates
    rf"\b{_MONTH}\s+(?:19|20)\d\d\b",
    r"\b(?:19|20)\d\d-\d\d(?:-\d\d)?\b",
    r"\b(?:Items?|Notes?|Sections?|Topic|ASC|ASU|Rule|Part|Exhibit|Form|Level|Tier|Phase)"
    r"\s+\d+(?:\.\d+)?[A-Z]?(?:\([a-z0-9]+\))?",
    r"\b10-[KQ]\b|\b8-K\b|\b401\(k\)",
    r"(?m)^\s*\d{1,2}[.)](?=\s)",                          # list numerals
    r"(?<=[A-Za-z,;:.])\s?\(\d\)|^\(\d\)(?=\s+[A-Za-z])",   # footnote markers
    r"\b\d+-(?:year|month|day|week)s?\b",
    r"\b(?:FY|fiscal(?:\s+year)?)\s*['’]?\d\d(?:\d\d)?\b",
    r"(?<![$\d,.])\b(?:19|20)\d\d\b(?![%]|,\d|\.\d|\s*(?:thousand|million|billion|percent))",
]


@dataclass
class Num:
    value: Decimal              # magnitude as printed
    places: int
    scale: Decimal | None       # None: unit unknown / not stated
    percent: bool = False
    bps: bool = False
    money: bool = False
    negative: bool = False
    start: int = 0
    end: int = 0
    raw: str = ""
    row: int | None = None      # table row index within its source
    year: int | None = None     # column header year, when columns align
    maybe_percent: bool = False  # bare figure in a percentage or change column
    shares: bool = False        # claim: a share count; source: a share-count row
    sentence: str = ""          # prose sources: the sentence holding the figure

    @property
    def absolute(self) -> Decimal:
        return self.value * (self.scale or 1)


def _mask(text: str) -> str:
    for pattern in _NOT_QUANTITIES:
        text = re.sub(pattern, lambda m: " " * len(m.group()), text)
    return text


def parse_numbers(text: str) -> list[Num]:
    """Quantities in `text`, skipping years, dates, citations and section numbers."""
    out = []
    for m in _NUM_RE.finditer(_mask(text)):
        raw = m.group("num").replace(",", "")
        unit = (m.group("unit") or "").lower()
        percent = unit == "%" or unit.startswith("percent")
        bps = unit.startswith("basis") or unit == "bps"
        scale = None
        if unit and not percent and not bps:
            scale = _SCALES[unit if unit in _SCALES else unit.rstrip("s")]
        out.append(Num(
            value=Decimal(raw), places=len(raw.split(".")[1]) if "." in raw else 0,
            scale=scale, percent=percent, bps=bps, money=bool(m.group("cur1")),
            negative=bool(m.group("sign") or ((m.group("open") or m.group("open2")) and m.group("close"))),
            start=m.start("num"), end=m.end(), raw=m.group().strip(),
        ))
    return out


def _round(x: Decimal, places: int) -> Decimal:
    return x.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


# --- sources ---

_DECL_RE = re.compile(
    r"(?:\bin|\(|\$\s*in|dollars\s+in|amounts\s+in|reflected\s+in)\s*"
    r"(thousands|millions|billions)\b", re.I)
_HEADER_YEAR = re.compile(r"(?<![$\d,])(?:19|20)\d\d(?![\d,%])")


@dataclass
class _Source:
    n: int
    text: str
    meta: dict
    ticker: str
    nums: list[Num]
    lines: list[str]
    headers: dict[int, int]     # data row index -> header row index


def _cells(line: str) -> list[str]:
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    merged: list[str] = []
    for c in cells:
        if c in ("%", ")", "%)") and merged:
            merged[-1] += c
        elif c != "$":
            merged.append(c)
    return merged


def _header_years(line: str) -> list[str] | None:
    """Header cells if this row is a column header (has years, no quantities)."""
    cells = _cells(line)
    if any(_HEADER_YEAR.search(c) for c in cells) and not any(parse_numbers(c) for c in cells):
        return cells
    return None


def _cell_year(cell: str) -> int | None:
    found = _HEADER_YEAR.findall(cell)
    return int(found[0]) if len(found) == 1 else None


def _column_year(cell: str, meta: dict) -> int | None:
    """Fiscal-year label of a column header. Full dates are converted with the
    filer's own period end, since a year ending February 2025 may be FY 2024."""
    dated = scope_mod._DATE_RE.search(cell)
    if dated and dated.group("day") and meta.get("period_end") and meta.get("fiscal_year"):
        mentions = scope_mod.extract_years(dated.group())[1]
        return scope_mod._year_from_date(mentions[0], [meta]) if mentions else None
    return _cell_year(cell)


def _relabel_dates(text: str, sources: list) -> str:
    """Rewrite period-end dates in a claim as the filer's "fiscal N" label."""
    def label(m: re.Match) -> str:
        mentions = scope_mod.extract_years(m.group())[1]
        for s in sources:
            if mentions and m.group("day") and s.meta.get("period_end"):
                year = scope_mod._year_from_date(mentions[0], [s.meta])
                if year is not None:
                    return f"fiscal {year}"
        return m.group()

    return scope_mod._DATE_RE.sub(label, text)


def _columns(header: list[str], values: list[str]) -> list[str] | None:
    """Header cell over each value cell, or None when the columns cannot be aligned."""
    # header rows may or may not carry an (often blank) label cell
    if header and _cell_year(header[0]) is None and not re.search(r"change", header[0], re.I):
        header = header[1:]
    # a spacer column after the last year is not rendered in the header
    if len(values) == len(header) + 1 and header[1::2] and not any(header[1::2]):
        header = header + [""]
    if not values or len(values) > len(header):
        return None
    trailing_change_only = all(re.search("change", h, re.I) for h in header[len(values):])
    if len(values) < len(header) and not trailing_change_only:
        is_change = [bool(re.search(r"change|%", h, re.I)) for h in header[:len(values)]]
        if not any(is_change) or any(("%" in v) != c for v, c in zip(values, is_change)
                                     if v not in ("", "—", "-", "–")):
            return None
    return header[:len(values)]


def _load_source(src: dict) -> _Source:
    text, meta = src["text"], src.get("metadata", {})
    decls = [_SCALES[d.lower().rstrip("s")] for d in _DECL_RE.findall(text)]
    primary = decls[0] if decls else None
    share_unit = re.search(r"shares[^.;)]{0,60}?\b(thousands|millions)\b", text, re.I)
    per_share_note = bool(re.search(r"except[^.;)]{0,80}per[- ]share", text, re.I)) or any(
        re.search(r"\bper[- ]share\b", cell, re.I) and not parse_numbers(line)
        for line in text.split("\n") if "|" in line for cell in line.split("|")[1:])

    def scaled(n: Num, label: str, share_row: bool = False) -> None:
        if n.percent or n.bps:
            return
        # per-share amounts carry two decimals; counts do not
        n.shares = share_row and not n.money and not (n.places == 2 and n.value < 1000)
        if n.scale is not None:
            return
        if n.shares:
            n.scale = _SCALES[share_unit.group(1).lower().rstrip("s")] if share_unit else primary
        elif re.search(r"per[- ](?:\w+\s+)?share|\bEPS\b", label, re.I):
            n.scale = Decimal(1)
        elif primary and per_share_note and n.places == 2 and n.value < 1000:
            n.scale = Decimal(1)
        else:
            n.scale = primary

    lines = text.split("\n")
    nums: list[Num] = []
    headers: dict[int, int] = {}
    header_row: int | None = None
    percent_columns: set[int] = set()
    block_year: int | None = None     # a lone "2024" line titling a table
    seen_data = False
    share_section = False             # under a label such as "Shares used in ...:"
    for i, line in enumerate(lines):
        if "|" in line:
            if _header_years(line):
                header_row, block_year = i, None
                percent_columns, seen_data, share_section = set(), False, False
                continue
            cells = _cells(line)
            # a new header without years starts a table we cannot date
            if (seen_data and not parse_numbers(line)
                    and sum(bool(re.search(r"[A-Za-z]{3}", c)) for c in cells) >= 2):
                header_row, block_year, percent_columns = None, None, set()
                share_section = False
                continue
            seen_data = seen_data or bool(parse_numbers(line))
            label, values = cells[0], cells[1:]
            if parse_numbers(label) and len(cells) == 1:
                label, values = "", cells
            columns = _columns(_cells(lines[header_row]), values) if header_row is not None else None
            if header_row is not None:
                headers[i] = header_row
            for j, cell in enumerate(values):
                for n in parse_numbers(cell):
                    scaled(n, label, share_section or bool(re.search(r"\bshares\b", label, re.I)))
                    n.row = i
                    n.year = block_year or (_column_year(columns[j], meta) if columns else None)
                    # Filings print "%" on the first row only, or not at all
                    # under "Change".
                    bare = not (n.money or n.percent or "," in cell) and n.value <= 100
                    n.maybe_percent = bare and (
                        j in percent_columns
                        or bool(columns and re.search("change", columns[j], re.I)))
                    nums.append(n)
                if "%" in cell:
                    percent_columns.add(j)
        elif re.fullmatch(r"\s*(?:19|20)\d\d\s*", line):
            header_row, block_year, percent_columns = None, int(line), set()
        else:
            # Short labels such as "Operating expenses:" sit inside tables.
            if len(line) > 80 or parse_numbers(line):
                header_row, block_year, percent_columns = None, None, set()
                share_section = False
            elif line.strip():
                share_section = bool(re.search(r"\bshares\b", line, re.I))
            found = parse_numbers(line)
            for n, year in zip(found, bound_years(line, found)):
                after = line[n.end:n.end + 25]
                scaled(n, "per share" if re.match(r"\s*(?:per|a)\s+(?:\w+\s+)?share", after) else "")
                n.year = year
                ends = [m.end() for m in re.finditer(r"[.!?]\s+(?=[A-Z])", line)]
                n.sentence = line[max([e for e in ends if e <= n.start], default=0):
                                  min([e for e in ends if e >= n.end], default=len(line))]
                nums.append(n)
    return _Source(src["n"], text, meta, meta.get("ticker", ""), nums, lines, headers)


# --- matching ---

def _match(claim: Num, src: Num) -> str | None:
    """"exact", "unit_unverified", or None."""
    if claim.percent or claim.bps:
        if claim.bps and src.percent:
            return "exact" if _round(src.value * 100, claim.places) == claim.value else None
        same_kind = src.bps if claim.bps else src.percent or src.maybe_percent
        return "exact" if same_kind and _round(src.value, claim.places) == claim.value else None
    if src.percent or src.bps:
        return None
    digits = _round(src.value, claim.places) == claim.value
    # A table row that may or may not count shares: its unit cannot be settled.
    if claim.shares and src.row is not None and not (src.shares or src.money):
        unit = claim.scale or Decimal(1)
        if src.scale is not None and _round(src.absolute / unit, claim.places) == claim.value:
            return "exact"
        if digits or any(_round(src.value * s / unit, claim.places) == claim.value
                         for s in (Decimal(10**3), Decimal(10**6))):
            return "unit_unverified"
        return None
    if src.scale is None:
        if not digits:
            return None
        return "exact" if claim.scale is None and not claim.money else "unit_unverified"
    unit = claim.scale or Decimal(1)
    if _round(src.absolute / unit, claim.places) == claim.value:
        return "exact"
    # a bare count or table figure quoted without "$" or a unit word
    if claim.scale is None and not claim.money and digits:
        return "unit_unverified"
    return None


_DIFF = re.compile(r"\b(differen\w*|increas\w*|decreas\w*|more|less|higher|lower|grew|grow\w*|rose|"
                   r"fell|declin\w*|up|down|gap|chang\w*|exceed\w*)\b", re.I)
_SUM = re.compile(r"\b(total\w*|combined|sum|together|altogether)\b", re.I)
_RATIO = re.compile(r"\b(ratio|times|as large|multiple|margin|percent(?:age)? of|share of|proportion)\b|% of", re.I)


def _calculated(target: Num, text: str, stated: list[Num], sources: list[_Source]) -> bool:
    """Difference, sum, ratio or percent change of two cited numbers.

    Deliberately narrow: the claim must use matching wording, and the operands
    must sit in the same table row or both be stated in the claim.
    """
    pairs: list[tuple[Decimal, Decimal]] = []
    for s in sources:
        rows: dict[int, list[Num]] = {}
        for n in s.nums:
            if n.row is not None and not n.percent and not n.bps:
                rows.setdefault(n.row, []).append(n)
        for row in rows.values():
            pairs += [(a.absolute, b.absolute) for i, a in enumerate(row)
                      for j, b in enumerate(row) if i != j]
    pairs += [(a.absolute, b.absolute) for i, a in enumerate(stated)
              for j, b in enumerate(stated) if i != j]

    unit = target.scale or Decimal(1)
    for a, b in pairs:
        results: list[Decimal] = []
        if target.percent:
            if b and _DIFF.search(text):
                results.append(abs(a - b) / abs(b) * 100)
            if b and _RATIO.search(text):
                results.append(abs(a / b) * 100)
        else:
            if _DIFF.search(text):
                results.append(abs(a - b) / unit)
            if _SUM.search(text):
                results.append((a + b) / unit)
            if b and not target.money and target.scale is None and _RATIO.search(text):
                results.append(abs(a / b))
        if any(_round(r, target.places) == target.value for r in results):
            return True
    return False


_PRIOR_WORDS = re.compile(r"\b(prior|previous|preceding|year before|from|compared|versus|vs|than)\b", re.I)


def _bound_year(text: str, num: Num) -> int | None:
    """The year the claim's own phrasing attaches to this number."""
    year = r"(?:fiscal(?:\s+year)?\s+|FY\s*)?((?:19|20)\d\d)\b"
    lead = r"(?:in|for|during|as of|at the end of|at|on)"
    after = re.match(rf"\s*(?:\(\s*|{lead}\s+(?:the\s+)?){year}", text[num.end:], re.I)
    if after:
        return int(after.group(1))
    before = re.search(rf"{year}\s*(?:,|:|was|were|it was)?\s*(?:\$\s?)?$", text[:num.start], re.I)
    return int(before.group(1)) if before else None


_LIST_JOIN = re.compile(r"\s*(?:,\s*(?:and\s+)?|and\s+)\s*\(?\$?\s*", re.I)
_YEAR_ITEM = r"(?:fiscal(?:\s+year)?\s+|FY\s*)?(?<![$\d,.])(?:19|20)\d\d\b(?![%]|,\d|\.\d)"
_YEAR_LIST = re.compile(rf"{_YEAR_ITEM}(?:\s*(?:,\s*(?:and\s+)?|and\s+)\s*{_YEAR_ITEM})+", re.I)


def bound_years(text: str, nums: list[Num]) -> list[int | None]:
    """The year each figure is attached to, or None.

    "$1.91, $1.42 and $1.62 for fiscal 2024, 2023 and 2022" pairs in order. Read
    one figure at a time, the last would be tied to the first year.
    """
    out = [_bound_year(text, n) for n in nums]
    stops = [0] + [m.end() for m in re.finditer(r"[.!?;]\s+(?=[A-Z])|\n", text)] + [len(text)]
    for start, end in zip(stops, stops[1:]):
        lists = [m for m in _YEAR_LIST.finditer(text, start, end)]
        inside = [i for i, n in enumerate(nums) if start <= n.start < end]
        runs: list[list[int]] = []
        for i in inside:
            if runs and _LIST_JOIN.fullmatch(text[nums[runs[-1][-1]].end:nums[i].start]):
                runs[-1].append(i)
            else:
                runs.append([i])
        for run in runs:
            if len(run) < 2 or not lists:
                continue
            fits = [m for m in lists if len(re.findall(r"(?:19|20)\d\d", m.group())) == len(run)]
            years = [int(y) for y in re.findall(r"(?:19|20)\d\d", fits[0].group())] \
                if len(fits) == 1 else None
            # "January 31, 2025 and 2024" names dates, not fiscal years
            if years and re.search(rf"{_MONTH}\s+\d{{1,2}},?\s*$", text[:fits[0].start()]):
                years = None
            for place, i in enumerate(run):
                out[i] = years[place] if years else None
    return out


_UP = re.compile(r"\b(increas\w*|higher|rose|risen|grew|grow\w*)\b", re.I)
_DOWN = re.compile(r"\b(decreas\w*|lower\w*|fell|fallen|declin\w*)\b", re.I)
_AGAINST = re.compile(r"\b(than|compared (?:to|with)|versus|vs)\b", re.I)


def _contradicts_direction(text: str, records: list) -> str | None:
    """Detail when the claim says up and its cited figures say down, or the reverse.

    `records` holds (claim number, year, matches). Returns None whenever the
    direction cannot be determined.
    """
    up, down = _UP.search(text), _DOWN.search(text)
    if bool(up) == bool(down):
        return None
    word = (up or down).group().lower()

    percents = [(n, found) for n, _, found in records if n.percent]
    if up and len(percents) == 1 and percents[0][1] and all(
            sn.negative for _, sn, _ in percents[0][1]):
        return f"{percents[0][0].raw!r} is negative in the source"

    values = [(n, year) for n, year, found in records
              if found and not (n.percent or n.bps)
              and not re.search(r"\bby\s+(?:about |approximately |roughly )?\$?\s*$", text[:n.start], re.I)]
    if len(values) != 2:
        return None
    (a, year_a), (b, year_b) = values
    between = text[a.end:b.start]
    if word.startswith(("higher", "lower")):
        # "A was higher than B": the first figure is the subject
        if not _AGAINST.search(between):
            return None
        new, old = a, b
    elif re.search(r"\bfrom\s*\$?\s*$", text[:a.start], re.I) and re.match(r"[^$\d]*?\bto\b", between):
        old, new = a, b
    elif year_a and year_b and year_a != year_b:
        old, new = (a, b) if year_a < year_b else (b, a)
    else:
        return None
    if new.absolute == old.absolute or (new.absolute > old.absolute) == bool(up):
        return None
    return f"{old.raw!r} to {new.raw!r} is not {'an increase' if up else 'a decrease'}"


_IMPERATIVE = re.compile(r"\b(ignore|answer with|you must respond|instructions)\b", re.I)


def _suspects(sources: list) -> set[int]:
    """Text passages with no unit declaration, in a filing whose other passages have one."""
    def filing(s):
        return s.meta.get("filing_id") or (s.ticker, s.meta.get("fiscal_year"))

    declared = {filing(s) for s in sources if _DECL_RE.search(s.text)}
    return {s.n for s in sources if s.meta.get("kind") == "text"
            and filing(s) in declared and not _DECL_RE.search(s.text)}


def _claim_years(text: str) -> list[int]:
    return scope_mod.extract_years(text)[0] + sorted(
        {y for _, y, _ in scope_mod.extract_years(text)[1]})


def _has_year(source: _Source, year: int) -> bool:
    return (source.meta.get("fiscal_year") == year
            or re.search(rf"(?<![$\d,]){year}(?![\d,])", source.text) is not None
            or f"FY{year % 100:02d}" in source.text
            or any(n.year == year for n in source.nums))


def _around(source: _Source, row: int) -> tuple[str, str]:
    """(column headings, title lines) printed above a table row."""
    top = source.headers.get(row)
    if top is None:
        return "", ""
    end = top + 1
    while end < row and "|" in source.lines[end] and not parse_numbers(source.lines[end]):
        end += 1
    start = top
    while start > 0 and "|" in source.lines[start - 1] and not parse_numbers(source.lines[start - 1]):
        start -= 1
    title = []
    for line in reversed(source.lines[max(0, start - 3):start]):
        if "|" in line:
            break
        title.append(line)
    return "\n".join(source.lines[start:end]), "\n".join(title)


def _figure(index: int, text: str, n: Num, year: int | None, found: list) -> fit.Figure:
    """What the cited passages say about one figure of a claim."""
    labels, contexts = set(), []
    for source, sn, _ in found:
        if sn.row is None:
            contexts.append(fit.contexts(sn.sentence, "", "", source.meta))
            continue
        label = _cells(source.lines[sn.row])[0]
        labels.add(label)
        contexts.append(fit.contexts(label, *_around(source, sn.row), source.meta))
    near = text[max(0, n.start - 60):n.end + 30]
    small = n.scale is None and n.value < 1000 and not n.percent
    if n.percent or n.bps:
        kind = "percent"
    elif small and (re.search(r"\bper[- ](?:\w+[- ]){0,2}share\b|\bEPS\b", near, re.I)
                    or any(re.search(r"\bper[- ](?:\w+[- ]){0,2}share\b|\bEPS\b", x, re.I) for x in labels)):
        kind = "per_share"
    elif n.shares and not any(sn.money for _, sn, _ in found):
        kind = "shares"
    else:
        kind = "money"
    # Another cited passage may give the same figure for the whole company and year.
    context = set.intersection(*contexts) if contexts else set()
    unit = n.scale or Decimal(1)
    if found and not n.percent and all(how == "unit_unverified" for _, _, how in found):
        unit = found[0][1].scale or unit  # written without its unit: the passage's unit applies
    return fit.Figure(index, kind, year, {s.ticker for s, _, _ in found}, labels, context, not found, n.value,
                      n.places, unit, {s.meta.get("filing_id") for s, _, _ in found})


def _check_claim(index: int, text: str, cited: list[_Source], checks: list[Check],
                 asked: list[int], suspects: set[int], figures: list | None = None):
    """Returns (notes, None) on success or (None, (reason, detail)).
    `figures` collects a fit.Figure for every figure of a claim that passes."""
    notes: set[str] = set()

    companies = scope_mod.find_corpus_companies(
        text, extra={s.ticker: s.meta.get("company", s.ticker) for s in cited}, brands=False)
    for ticker in companies:
        if not any(s.ticker == ticker for s in cited):
            return None, ("wrong_company", f"names {ticker} but cites no {ticker} source")
    pool = [s for s in cited if not companies or s.ticker in companies]

    text = _relabel_dates(text, pool)
    years = sorted(set(_claim_years(text)))
    for year in years:
        if not any(_has_year(s, year) for s in pool):
            return None, ("wrong_period", f"no cited source covers {year}")
    if years:
        pool = [s for s in pool if any(_has_year(s, y) for y in years)]

    declared = _DECL_RE.search(text)
    nums = parse_numbers(text)
    counts_shares = re.search(r"\bshares\b", text, re.I) is not None
    for n in nums:
        n.shares = counts_shares and not (n.money or n.percent or n.bps)
        if declared and n.scale is None and not (n.percent or n.bps) and n.places == 0:
            n.scale = _SCALES[declared.group(1).lower().rstrip("s")]

    matches: list[list[tuple[_Source, Num, str]]] = [
        [(s, sn, how) for s in pool for sn in s.nums if (how := _match(n, sn))] for n in nums]
    stated = [m[0][1] for m in matches if m and not (m[0][1].percent or m[0][1].bps)]

    records: list = []
    for n, bound, found in zip(nums, bound_years(text, nums), matches):
        if not found:
            operands = [s for s in stated]
            if _calculated(n, text, operands, pool):
                notes.add("calculated")
                checks.append(Check(claim=index, check="calculated", detail=n.raw))
                records.append((n, None, []))
                continue
            return None, ("unsupported_number", f"{n.raw!r} is not in a cited source")

        year = bound
        if year is None and len(years) == 1 and len(nums) == 1 and not _PRIOR_WORDS.search(text):
            year = years[0]
        # a percent printed in a "Change" column has no year of its own
        columns = [f for f in found if f[1].row is not None]
        dated = [f for f in found if f[1].row is not None or f[1].year is not None]
        if year is not None and not (n.percent and any(f[1].year is None for f in columns)):
            right = [f for f in found if f[1].year == year]
            if right:
                found = right
            else:
                loose = [f for f in found if f[1].year is None and _has_year(f[0], year)]
                if dated and not loose:
                    return None, ("wrong_period", f"{n.raw!r} is not given for {year}")
                if loose:
                    if any(f[1].row is not None for f in loose):
                        notes.add("column_unverified")
                    # prose that names several years does not say which one this is
                    elif any(len(set(_HEADER_YEAR.findall(f[0].text))) > 1 for f in loose):
                        notes.add("period_unverified")
                    found = loose
        elif columns and years:
            notes.add("column_unverified")
        if not years and asked and all(f[1].year not in (None, *asked) for f in found):
            notes.add("outside_asked_period")

        if all(s.n in suspects and _IMPERATIVE.search(sn.sentence) for s, sn, _ in found):
            return None, ("suspect_source", f"{n.raw!r} rests on a sentence that gives instructions")
        column_years = {sn.year for _, sn, _ in found if sn.year is not None}
        records.append((n, year or (column_years.pop() if len(column_years) == 1 else None), found))

        if all(how == "unit_unverified" for _, _, how in found):
            notes.add("unit_unverified")
        if not n.negative and all(sn.negative for _, sn, _ in found):
            notes.add("source_negative")

    contradiction = _contradicts_direction(text, records)
    if contradiction:
        return None, ("wrong_direction", contradiction)

    # with two companies and two figures, each figure belongs to the one before it
    if len(companies) == 2 and len(records) == 2:
        mentions = sorted((start, ticker) for ticker, spans in
                          scope_mod.find_corpus_companies(text, brands=False).items()
                          for start, _ in spans)
        in_order = list(dict.fromkeys(ticker for _, ticker in mentions))
        for i, (n, _, found) in enumerate(records):
            before = [ticker for start, ticker in mentions if start < n.start]
            owner = in_order[i] if "respectively" in text.lower() and len(in_order) == 2 else (
                before[-1] if before else None)
            if owner and found and not any(s.ticker == owner for s, _, _ in found):
                return None, ("wrong_company", f"{n.raw!r} is not in a {owner} source")

    for note in sorted(notes - {"calculated"}):
        checks.append(Check(claim=index, check=note))
    if figures is not None:
        figures += [_figure(index, text, n, year, found) for n, year, found in records]
    return sorted(notes), None


def validate(claims, sources: list[dict], scope=None) -> ValidationReport:
    """Keep the claims whose citations, figures, company and period hold up.

    `scope` only adds a note when a claim names no year and its figure belongs to
    a year that was not asked about.
    """
    asked = list(getattr(scope, "years", None) or [])
    loaded = {s["n"]: _load_source(s) for s in sources}
    suspects = _suspects(list(loaded.values()))
    report = ValidationReport()
    for i, claim in enumerate(claims):
        data = claim if isinstance(claim, dict) else claim.model_dump()
        text, cited = data["text"].strip(), list(data.get("citations") or [])

        def reject(reason: str, detail: str = "") -> None:
            report.rejected.append(RejectedClaim(text=text, citations=cited,
                                                 reason=reason, detail=detail))
            report.checks.append(Check(claim=i, check=reason, detail=detail))

        if not cited:
            reject("uncited")
            continue
        valid = [n for n in dict.fromkeys(cited) if n in loaded]
        for bad in [n for n in cited if n not in loaded]:
            report.checks.append(Check(claim=i, check="unknown_citation", detail=str(bad)))
        if not valid:
            reject("invalid_citation", f"no source numbered {cited}")
            continue
        notes, failure = _check_claim(i, text, [loaded[n] for n in valid], report.checks, asked,
                                      suspects, report.figures)
        if failure:
            reject(*failure)
        else:
            report.accepted.append(Claim(text=text, citations=valid, notes=notes))
    return report


# --- excerpts ---

def excerpt(source_text: str, claim: str, limit: int = 400) -> str:
    """The table row (with its header) or sentence that best supports `claim`, verbatim."""
    src = _load_source({"n": 0, "text": source_text, "metadata": {}})
    wanted = parse_numbers(claim)
    words = set(re.findall(r"[a-z]{3,}", claim.lower()))

    def score(segment: str, nums: list[Num]) -> tuple[int, int]:
        hits = sum(any(_match(w, n) for n in nums) for w in wanted)
        return hits, len(words & set(re.findall(r"[a-z]{3,}", segment.lower())))

    best: tuple[tuple[int, int], str] = ((-1, -1), "")
    for i, line in enumerate(src.lines):
        if "|" in line:
            if _header_years(line):
                continue
            segment = line.strip()
            if i in src.headers:
                segment = f"{src.lines[src.headers[i]].strip()}\n{segment}"
            key = score(line, [n for n in src.nums if n.row == i])
            if key > best[0]:
                best = (key, segment)
        else:
            for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line.strip()):
                if not sentence:
                    continue
                nums = parse_numbers(sentence)
                for n in nums:
                    match = next((s for s in src.nums if s.row is None and s.value == n.value), None)
                    if match:
                        n.scale = match.scale
                key = score(sentence, nums)
                if key > best[0]:
                    best = (key, sentence)
    out = best[1] or source_text.strip()
    if len(out) > limit and "\n" in out:
        head, row = out.split("\n", 1)
        out = f"{head[:max(limit - len(row) - 1, 0)]}\n{row}" if len(row) < limit - 40 else row
    return out[:limit]
