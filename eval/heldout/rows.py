"""Printed table rows of a filing, read from its text and never from its XBRL tags.

The gold answers of the held-out test come from here: the caption, the row label, the column heading
and the printed cell. That keeps them independent of the tags that the system under test reads.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

from secrag import parse

_YEAR = re.compile(r"\b(20[0-3]\d)\b")
_CELL = re.compile(r"^\(?-?\s*\$?\s*\(?(\d[\d,]*(?:\.\d+)?|\.\d+)\)?\s*%?\s*\)?$")
_SCALE = re.compile(r"\bin (thousands|millions|billions)\b|\b(thousands|millions|billions) of (?:U\.?S\.? )?dollars\b", re.I)
_MONTH = re.compile(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\b")
_POWER = {"thousands": 3, "millions": 6, "billions": 9}
_STATEMENT = (
    ("income", r"statements? of (?:consolidated )?(?:income|earnings|operations)|income statements?|(?:results of operations|earnings statements?)"),
    ("balance", r"balance sheets?|statements? of financial (?:position|condition)"),
    ("cash_flow", r"statements? of (?:consolidated )?cash flows?|cash flows? statements?"),
)
# The whole title must name a statement. "... recorded on the Consolidated Balance Sheets were:" does not.
_TITLES = [(name, re.compile(rf"^(?:[\w.,&'’ ]{{0,60}}\b)?(?:consolidated )?(?:{pattern})(?:\s*[(—–-].*)?$", re.I)) for name, pattern in _STATEMENT]
_NOT_STATEMENT = re.compile(r"comprehensive|\bparent\b|condensed|\bnotes? \d|schedule|following|reconcil|impact of|derivativ|information|accounts\b", re.I)


# Repairs made after the held-out filings were downloaded and before any question was worded: see the protocol.
_ONLY_DATES = re.compile(rf"^(?:(?:for )?(?:the )?(?:fiscal )?years? ended |at |as of )?(?:{_MONTH.pattern}|\d{{1,2}}|20\d\d|and|,|\s)+$", re.I)
_TITLE_LINES = 3                # a title stands at most this many short lines above its table
_POINTER = 10                   # an Item 8 with fewer tables only says where the statements are
_FULL = 8                       # a statement has at least this many lines of figures


@dataclass(frozen=True)
class Row:
    filing_id: str
    statement: str              # income | balance | cash_flow | "" for a table in a note
    caption: str
    parents: str                # unnumbered heading lines above the row, inside the table
    label: str
    cells: tuple                # ((year, printed), ...)
    scale: int | None           # power of ten declared by the table
    order: int
    dated: bool | None = False  # the columns are calendar dates (None: only the caption says so)


def number(printed: str) -> Decimal | None:
    """Signed value as printed; brackets mean negative."""
    found = _CELL.match(printed.replace("−", "-").replace("–", "-").strip())
    if not found:
        return None
    value = Decimal(found.group(1).replace(",", ""))
    return -value if "(" in printed or printed.strip().startswith("-") else value


def statement_of(caption: str) -> str:
    if _NOT_STATEMENT.search(caption):
        return ""
    return next((name for part in caption.split(" / ") for name, title in _TITLES if title.match(part.strip())), "")


def _closes(label: str, headings: list[str]) -> bool:
    """A total ends its heading: "Long-term debt" after "Total current liabilities" is not a current liability."""
    text = label.lower().strip()
    return text.startswith(("total", "net ", "gross ")) or any(text.startswith(h.lower().strip(" :")) for h in headings if h.strip(" :"))


def _caption(block, above: list[str]) -> str:
    """The section heading and the table's own heading lines. When neither names a statement, a title in the lines right above does."""
    lines = block.text.split("\n")
    own = " / ".join(x for x in (block.subsection, *(ln for ln in lines[:block.header_lines] if "|" not in ln)) if x)
    if statement_of(own) or block.subsection and not _ONLY_DATES.match(block.subsection) and block.subsection in above:
        return own
    title = next((line for line in reversed(above) if statement_of(line)), None)
    return f"{title} / {own}" if title and statement_of(f"{title} / {own}") else own


def statement_tables(blocks: list) -> Iterator[tuple]:
    """(table, caption) of the financial statements and notes: Item 8, or, when Item 8 only points elsewhere, everything
    from the first full statement on."""
    found, above = [], []
    for block in blocks:
        if block.kind == "table":
            found.append((block, _caption(block, above)))
            above = []
        else:
            above = [*above, block.text][-_TITLE_LINES:] if len(block.text) <= 120 else []
    inside = [(b, c) for b, c in found if b.item == "8"]
    if len(inside) >= _POINTER:
        yield from inside
        return
    start = next((i for i, (b, c) in enumerate(found) if statement_of(c) and sum("|" in ln for ln in b.text.split("\n")) > _FULL), None)
    if start is not None:
        yield from found[start:]


def rows(filing_id: str, html: str) -> Iterator[Row]:
    """Rows of the financial statements and their notes whose columns are plain years."""
    for block, caption in statement_tables(parse.parse_filing(html).blocks):
        lines = block.text.split("\n")
        years: list[int] = []
        parents: list[str] = []
        head = " ".join(lines[:max(block.header_lines, 1)])
        scale = _SCALE.search(f"{caption} {head}")
        dated, before = False, ""
        for line in lines:
            parts = [p.strip() for p in line.split("|")]
            found = [_YEAR.findall(p) for p in parts]
            columns = [f[0] for f in found[1:] if len(f) == 1]
            if columns and len(columns) == len(parts) - 1 and not any(number(p) is not None and not _YEAR.fullmatch(p) for p in parts[1:]):
                years, parents = [int(c) for c in columns], []
                dated = True if _MONTH.search(line) or _MONTH.search(before) else None if _MONTH.search(caption) else False
                continue
            before = line
            if len(parts) == 1:
                parents = [parts[0]]
                continue
            values = [number(p) for p in parts[1:]]
            if years and len(set(years)) == len(years) == len(values) and None not in values and parts[0]:
                yield Row(filing_id, statement_of(caption), caption, " / ".join(parents), parts[0],
                          tuple(zip(years, parts[1:])), _POWER[(scale.group(1) or scale.group(2)).lower()] if scale else None, block.order, dated)
            if parts[0] and _closes(parts[0], parents):
                parents = []
