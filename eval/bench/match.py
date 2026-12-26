"""Relevance matching between benchmark evidence and retrieved chunks.

The rule (see RUBRIC.md): text is lowercased and reduced to letters and digits.
A chunk satisfies a quote if it contains at least 60% of it as one contiguous
run. It satisfies a table fact if the value occurs within 200 normalized
characters after the row label. Chunks must come from the evidence filing.

Values are compared as whole number tokens taken from the original text (commas
removed, decimal point kept), so a value never matches inside a longer digit
run and 7.46 does not match 746.
"""

from __future__ import annotations

import math
import re
import sys
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path

from lxml import etree

ROOT = Path(__file__).resolve().parents[2]

WINDOW = 200
QUOTE_SHARE = 0.6

# Comma groups count only when complete, so "34,5501" never yields 34,550.
NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+")
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none", re.I)
_HIDDEN_TAGS = {"ix:header", "ix:hidden", "script", "style", "head"}
_BLOCK_TAGS = {"p", "div", "li", "tr", "td", "th", "table", "br", "hr", "ul", "ol",
               "h1", "h2", "h3", "h4", "h5", "h6", "body"}


def normalize(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum())


def number_tokens(text: str) -> list[tuple[str, int]]:
    """(canonical number, offset in ``normalize(text)``) for every number in text."""
    out: list[tuple[str, int]] = []
    position = last = 0
    for found in NUMBER.finditer(text):
        position += len(normalize(text[last:found.start()]))
        last = found.start()
        out.append((found.group().replace(",", ""), position))
    return out


def canonical_number(value: str) -> str | None:
    """The single number in a printed value such as "(1,234)" or "$ 7.46"."""
    found = NUMBER.findall(value)
    return found[0].replace(",", "") if len(found) == 1 else None


class Passage:
    """A text prepared once for many evidence checks."""

    def __init__(self, text: str):
        self.text = normalize(text)
        self.positions: dict[str, list[int]] = {}
        for number, position in number_tokens(text):
            self.positions.setdefault(number, []).append(position)

    def has_quote(self, quote: str) -> bool:
        wanted = normalize(quote)
        if not wanted:
            return False
        size = math.ceil(QUOTE_SHARE * len(wanted))
        return any(wanted[i:i + size] in self.text for i in range(len(wanted) - size + 1))

    def has_row(self, label: str, value: str) -> bool:
        wanted, number = normalize(label), canonical_number(value)
        if not wanted or number is None or number not in self.positions:
            return False
        start = self.text.find(wanted)
        while start >= 0:
            end = start + len(wanted)
            positions = self.positions[number]
            i = bisect_left(positions, end)
            if i < len(positions) and positions[i] < end + WINDOW:
                return True
            start = self.text.find(wanted, start + 1)
        return False

    def matches(self, evidence: dict) -> bool:
        if evidence.get("quote"):
            return self.has_quote(evidence["quote"])
        return self.has_row(evidence.get("label", ""), str(evidence.get("value", "")))


def satisfies(evidence: dict, chunk_text: str, chunk_accession: str) -> bool:
    if chunk_accession != evidence.get("accession"):
        return False
    return Passage(chunk_text).matches(evidence)


def visible_text(html: bytes) -> str:
    """Visible text with breaks at block and cell boundaries only.

    Deliberately independent of both project parsers.
    """
    root = etree.fromstring(html, etree.HTMLParser(huge_tree=True, encoding="utf-8"))
    parts: list[str] = []
    walker = etree.iterwalk(root, events=("start", "end"))
    skipped = set()
    for event, el in walker:
        if event == "start":
            if el.tag in _HIDDEN_TAGS or _HIDDEN_STYLE.search(el.get("style") or ""):
                skipped.add(el)
                walker.skip_subtree()
                continue
            if el.tag in _BLOCK_TAGS:
                parts.append("\n")
            parts.append(el.text or "")
        else:
            if el in skipped:
                skipped.discard(el)
            elif el.tag in _BLOCK_TAGS:
                parts.append("\n")
            parts.append(el.tail or "")
    return "".join(parts)


@lru_cache(maxsize=None)
def filing_passages(accession: str) -> tuple[Passage, Passage]:
    """(legacy text, raw visible text) of a corpus filing, prepared for matching."""
    sys.path.insert(0, str(ROOT / "src"))
    from secrag import corpus, ingest

    html = corpus.read_raw(ROOT / corpus.raw_relpath(accession))
    if html is None:
        raise FileNotFoundError(f"raw filing {accession} missing; run `python -m secrag.corpus sync`")
    return (Passage(ingest.extract_text(html.decode("utf-8", "replace"))),
            Passage(visible_text(html)))
