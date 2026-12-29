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
_SCALE = re.compile(r"\bin (thousands|millions|billions)\b", re.I)
_POWER = {"thousands": 3, "millions": 6, "billions": 9}
_STATEMENT = (
    ("income", re.compile(r"statements? of (?:consolidated )?(?:income|earnings|operations)|income statements?", re.I)),
    ("balance", re.compile(r"balance sheets?|statements? of financial (?:position|condition)", re.I)),
    ("cash_flow", re.compile(r"statements? of (?:consolidated )?cash flows?|cash flows? statements?", re.I)),
)
_NOT_STATEMENT = re.compile(r"comprehensive|parent|condensed|note\b|schedule", re.I)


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
    return next((name for name, pattern in _STATEMENT if pattern.search(caption)), "")


def rows(filing_id: str, html: str) -> Iterator[Row]:
    """Rows of Item 8 tables whose columns are plain years."""
    for block in parse.parse_filing(html).blocks:
        if block.kind != "table" or block.item != "8":
            continue
        lines = block.text.split("\n")
        years: list[int] = []
        parents: list[str] = []
        head = " ".join(lines[:max(block.header_lines, 1)])
        caption = " / ".join(x for x in (block.subsection, *(ln for ln in lines[:block.header_lines] if "|" not in ln)) if x)
        scale = _SCALE.search(f"{caption} {head}")
        for line in lines:
            parts = [p.strip() for p in line.split("|")]
            found = [_YEAR.findall(p) for p in parts]
            columns = [f[0] for f in found[1:] if len(f) == 1]
            if columns and len(columns) == len(parts) - 1 and not any(number(p) is not None and not _YEAR.fullmatch(p) for p in parts[1:]):
                years, parents = [int(c) for c in columns], []
                continue
            if len(parts) == 1:
                parents = [parts[0]]
                continue
            values = [number(p) for p in parts[1:]]
            if years and len(set(years)) == len(years) == len(values) and None not in values and parts[0]:
                yield Row(filing_id, statement_of(caption), caption, " / ".join(parents), parts[0],
                          tuple(zip(years, parts[1:])), _POWER[scale.group(1).lower()] if scale else None, block.order)
