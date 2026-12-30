"""Deterministic extraction of inline XBRL numeric facts from raw filing HTML.

    python -m secrag.facts build

Writes one ``data/parsed/facts/{accession}.jsonl.gz`` per manifest filing, one
JSON object per *visible* occurrence of an ``ix:nonFraction`` element.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from lxml import etree

from . import config, corpus

MAX_WORKERS = 4
SURROUNDING_CHARS = 200
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none", re.I)
_HIDDEN_TAGS = {"ix:header", "ix:hidden", "script", "style"}
_BLOCK_TAGS = {"p", "div", "li", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "body"}


@dataclass
class Fact:
    concept: str
    value: str              # plain decimal string, after scale and sign
    displayed: str          # text as printed
    unit: str               # USD, USD/shares, shares, pure, ...
    period_start: str | None
    period_end: str         # an instant uses period_end only
    dimensions: dict[str, str]
    row_label: str
    in_table: bool
    surrounding: str
    decimals: str = ""      # precision as tagged: "-6" is millions, "INF" is exact
    scale: int = 0          # power of ten between the printed and the actual value
    element: str = ""       # id of the tag, so a link can open the exact cell
    table: int = -1         # which table of the document it is in, counted from 0; -1 in prose
    bracketed: bool | None = None   # whether its cell prints a bracket or a minus; None in prose


# --- values ------------------------------------------------------------------

_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2)}
_MAGNITUDES = {"thousand": 10**3, "million": 10**6, "billion": 10**9}


def _words_to_number(text: str) -> Decimal:
    words = [w for w in re.split(r"[\s,\-]+", text.lower()) if w and w != "and"]
    if words in (["no"], ["none"]):
        return Decimal(0)
    total = current = 0
    for word in words:
        if word in _UNITS:
            current += _UNITS[word]
        elif word in _TENS:
            current += _TENS[word]
        elif word == "hundred":
            current *= 100
        elif word in _MAGNITUDES:
            total += current * _MAGNITUDES[word]
            current = 0
        else:
            raise ValueError(f"not a number word: {word!r}")
    if not words:
        raise ValueError("empty")
    return Decimal(total + current)


def transform(text: str, fmt: str | None) -> Decimal:
    """Apply an ixt transform (old and new spellings). Raises ValueError."""
    name = (fmt or "").split(":")[-1].lower().replace("-", "")
    if name in ("zerodash", "fixedzero", "numdash"):
        return Decimal(0)
    if name in ("numwordsen", "numwords"):
        return _words_to_number(text)
    compact = re.sub(r"\s", "", text)
    if name in ("numdotdecimal", "numcommadot"):
        compact = re.sub(r"[^0-9.]", "", compact)
    elif name in ("numcommadecimal", "numdotcomma"):
        compact = re.sub(r"[^0-9,]", "", compact).replace(",", ".")
    elif name:
        raise ValueError(f"unhandled format {fmt!r}")
    try:
        number = Decimal(compact)
    except InvalidOperation:
        raise ValueError(f"not a number under format {fmt!r}: {text!r}") from None
    return number


def _value(element, displayed: str) -> str:
    number = transform(displayed, element.get("format"))
    number = number.scaleb(int(element.get("scale") or 0))
    # Sign comes only from the attribute; printed parentheses are presentation.
    if element.get("sign") == "-" and number:
        number = -number
    return format(number, "f")


# --- document helpers ----------------------------------------------------------

def _local(tag) -> str:
    return tag.split(":")[-1] if isinstance(tag, str) else ""


def _clean(text: str) -> str:
    return " ".join(text.split())


_NEGATIVE = re.compile(r"\W?\s*[(\-\u2212\u2013]\s*\$?\s*[\d.]")


def _bracketed(element) -> bool | None:
    """Whether the figure is printed as a negative. The bracket is outside the tag, and the tag's own sign can differ."""
    cell = next((a for a in element.iterancestors() if a.tag in ("td", "th")), None)
    return None if cell is None else bool(_NEGATIVE.match(_text(cell, {"ix:exclude"}).strip()))


def _text(element, skip: set[str] = frozenset()) -> str:
    """Text of an element, leaving out subtrees whose tag is in ``skip``."""
    parts: list[str] = []
    walker = etree.iterwalk(element, events=("start", "end"))
    for event, el in walker:
        if event == "start":
            if el is not element and el.tag in skip:
                walker.skip_subtree()
            elif el.text:
                parts.append(el.text)
        elif el is not element and el.tail:
            parts.append(el.tail)
    return "".join(parts)


def _is_hidden_node(el) -> bool:
    return el.tag in _HIDDEN_TAGS or bool(_HIDDEN_STYLE.search(el.get("style") or ""))


def _measure(el) -> str:
    return "*".join(_clean(m.text or "").split(":")[-1]
                    for m in el.iter() if _local(m.tag) == "measure")


def _contexts_and_units(root) -> tuple[dict, dict]:
    contexts: dict[str, tuple] = {}
    units: dict[str, str] = {}
    for el in root.iter(etree.Element):
        kind = _local(el.tag)
        if kind == "context" and el.get("id"):
            dates: dict[str, str] = {}
            dims: dict[str, str] = {}
            for child in el.iter(etree.Element):
                name = _local(child.tag)
                if name in ("startdate", "enddate", "instant"):
                    dates[name] = _clean(child.text or "")[:10]
                elif name in ("explicitmember", "typedmember"):
                    dims[child.get("dimension", "")] = _clean("".join(child.itertext()))
            end = dates.get("instant") or dates.get("enddate")
            if end:
                contexts[el.get("id")] = (dates.get("startdate"), end, dims)
        elif kind == "unit" and el.get("id"):
            divide = next((c for c in el if _local(c.tag) == "divide"), None)
            if divide is None:
                units[el.get("id")] = _measure(el)
            else:
                units[el.get("id")] = "/".join(_measure(side) for side in divide)
    return contexts, units


class _Locator:
    """Where a fact appears: its table row label, or the surrounding prose."""

    def __init__(self):
        self.rows: dict = {}
        self.blocks: dict = {}

    def row_label(self, tr) -> str:
        if tr not in self.rows:
            label = ""
            for cell in tr:
                if cell.tag in ("td", "th"):
                    label = _clean(_text(cell, _HIDDEN_TAGS))
                    if label:
                        break
            self.rows[tr] = label
        return self.rows[tr]

    def surrounding(self, element) -> str:
        block = next((a for a in element.iterancestors() if a.tag in _BLOCK_TAGS), None)
        if block is None:
            block = element.getparent()
        if block not in self.blocks:
            self.blocks[block] = self._render(block)
        text, offsets = self.blocks[block]
        start = max(0, offsets.get(element, 0) - SURROUNDING_CHARS // 2)
        return text[start:start + SURROUNDING_CHARS].strip()

    @staticmethod
    def _render(block) -> tuple[str, dict]:
        parts: list[str] = []
        offsets: dict = {}
        length = 0

        def add(raw: str | None):
            nonlocal length
            if raw:
                piece = re.sub(r"\s+", " ", raw)
                parts.append(piece)
                length += len(piece)

        walker = etree.iterwalk(block, events=("start", "end"))
        for event, el in walker:
            if event == "start":
                if el is not block and _is_hidden_node(el):
                    walker.skip_subtree()
                    continue
                if el.tag == "ix:nonfraction":
                    offsets[el] = length
                add(el.text)
            elif el is not block:
                add(el.tail)
        return "".join(parts), offsets


# --- extraction ----------------------------------------------------------------

def extract_facts(html: str | bytes, stats: Counter | None = None) -> list[Fact]:
    """All visible numeric facts, in document order, one per occurrence.

    ``stats``, if given, counts facts that were dropped and why.
    """
    stats = Counter() if stats is None else stats
    data = html.encode("utf-8") if isinstance(html, str) else html
    root = etree.fromstring(data, etree.HTMLParser(huge_tree=True, encoding="utf-8"))
    contexts, units = _contexts_and_units(root)
    locator = _Locator()
    facts: list[Fact] = []
    tables: dict = {}
    for el in root.iter("ix:nonfraction"):
        tr = table = None
        hidden = _is_hidden_node(el)
        for ancestor in el.iterancestors():
            hidden = hidden or _is_hidden_node(ancestor)
            if tr is None and ancestor.tag == "tr":
                tr = ancestor
            if table is None and ancestor.tag == "table":
                table = ancestor
        if hidden:
            continue
        if (el.get("xsi:nil") or "").lower() in ("true", "1"):
            stats["nil"] += 1
            continue
        context = contexts.get(el.get("contextref"))
        if context is None:
            stats["missing context"] += 1
            continue
        displayed = _clean(_text(el, {"ix:exclude"}))
        try:
            value = _value(el, displayed)
        except ValueError:
            stats[f"unparsed format={el.get('format')} text={displayed[:30]!r}"] += 1
            continue
        unit_ref = el.get("unitref") or ""
        start, end, dims = context
        facts.append(Fact(
            concept=el.get("name") or "", value=value, displayed=displayed,
            unit=units.get(unit_ref, unit_ref), period_start=start, period_end=end,
            dimensions=dict(dims),
            row_label=locator.row_label(tr) if tr is not None else "",
            in_table=tr is not None,
            surrounding="" if tr is not None else locator.surrounding(el),
            decimals=el.get("decimals") or "", scale=int(el.get("scale") or 0), element=el.get("id") or "",
            table=-1 if table is None else tables.setdefault(table, len(tables)), bracketed=_bracketed(el),
        ))
    return facts


# --- build ---------------------------------------------------------------------

SANITY = {
    "revenue": ("us-gaap:Revenues",
                "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
                "us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax"),
    # Some filers (CAT) never tag NetIncomeLoss; the fallback is named in the output.
    "net_income": ("us-gaap:NetIncomeLoss",
                   "us-gaap:NetIncomeLossAvailableToCommonStockholdersBasic"),
    "assets": ("us-gaap:Assets",),
    "eps_diluted": ("us-gaap:EarningsPerShareDiluted",),
}


def sanity_values(facts: list[Fact], period_end: str) -> dict:
    """Undimensioned current-year values as {name: (value, concept) or None}."""
    out: dict = {}
    for name, concepts in SANITY.items():
        out[name] = None
        for concept in concepts:
            matches = []
            for f in facts:
                if f.concept != concept or f.dimensions or f.period_end != period_end:
                    continue
                if name == "assets":
                    if f.period_start:
                        continue
                elif not (f.period_start and 350 <= (
                        date.fromisoformat(f.period_end)
                        - date.fromisoformat(f.period_start)).days <= 380):
                    continue
                matches.append(f)
            if matches:
                # Prefer the table occurrence, then the least rounded one.
                best = min(matches, key=lambda f: (
                    not f.in_table, len(f.value) - len(f.value.rstrip("0"))))
                out[name] = (best.value, concept.split(":")[1])
                break
    return out


def build_one(job: tuple[str, str, str]) -> dict:
    """Extract one filing and write its facts file (runs in a worker process)."""
    root, accession, period_end = Path(job[0]), job[1], job[2]
    html = corpus.read_raw(root / corpus.raw_relpath(accession))
    if html is None:
        return {"accession": accession, "error": "raw file missing"}
    stats: Counter = Counter()
    facts = extract_facts(html, stats)
    lines = "".join(json.dumps(asdict(f), ensure_ascii=False) + "\n" for f in facts)
    corpus.atomic_write(root / "data" / "parsed" / "facts" / f"{accession}.jsonl.gz",
                        gzip.compress(lines.encode("utf-8"), mtime=0))
    return {"accession": accession, "error": None, "n": len(facts), "stats": dict(stats),
            "sanity": sanity_values(facts, period_end)}


def _show(name: str, hit) -> str:
    if hit is None:
        return "-"
    number = Decimal(hit[0])
    return f"{number:.2f}" if name == "eps_diluted" else f"{number / 10**6:,.0f}"


def build(root: Path = config.ROOT, workers: int = MAX_WORKERS) -> int:
    filings = [f for f in corpus.load_manifest(root)["filings"] if f["status"] == "ok"]
    jobs = [(str(root), f["accession"], f["period_end"]) for f in filings]
    with ProcessPoolExecutor(max_workers=min(workers, MAX_WORKERS)) as pool:
        results = list(pool.map(build_one, jobs))

    print("USD millions; EPS in USD/share; current fiscal year, no dimensions")
    print(f"{'filing_id':12} {'facts':>6} {'revenue':>10} {'net_income':>10} "
          f"{'assets':>11} {'eps':>7}  revenue concept")
    failures = 0
    dropped: Counter = Counter()
    for filing, result in zip(filings, results):
        if result["error"]:
            failures += 1
            print(f"{filing['filing_id']:12} ERROR {result['error']}")
            continue
        dropped.update(result["stats"])
        s = result["sanity"]
        print(f"{filing['filing_id']:12} {result['n']:>6} "
              f"{_show('revenue', s['revenue']):>10} {_show('net_income', s['net_income']):>10} "
              f"{_show('assets', s['assets']):>11} {_show('eps_diluted', s['eps_diluted']):>7}  "
              f"{s['revenue'][1] if s['revenue'] else '-'}"
              + (f"  (net_income: {s['net_income'][1]})"
                 if s["net_income"] and s["net_income"][1] != "NetIncomeLoss" else ""))
    for reason, count in sorted(dropped.items()):
        print(f"not extracted: {count} x {reason}")
    return failures


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="secrag.facts")
    ap.add_argument("command", choices=["build"])
    ap.parse_args(argv)
    return 1 if build() else 0


if __name__ == "__main__":
    sys.exit(main())
