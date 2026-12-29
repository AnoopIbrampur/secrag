"""Rows and sentences: the small units a passage is ranked by.

A passage of up to 1,400 characters has one vector, which averages away the single
row or sentence that answers a question. Each passage is therefore also split into
units, and ranked by its best one. The passage itself is still what is shown.
"""

from __future__ import annotations

import re

from .chunk import _SENTENCE_RE

_VALUE = re.compile(r"\d|^[\s$()%\u2014\u2013-]*$")
_TITLE_CHARS = 80
_MIN_LETTERS = 3


def _letters(text: str) -> int:
    return sum(c.isalpha() for c in text)


def _title(metadata: dict) -> str:
    return (metadata.get("subsection") or metadata.get("section") or "")[:_TITLE_CHARS].strip()


def _rows(text: str) -> list[str]:
    """Row labels, each behind the heading row it sits under. Values are left out:
    a question never contains the figure it asks for."""
    out, heading = [], ""
    for line in text.split("\n"):
        cells = [c.strip() for c in line.split(" | ")]
        label = cells[0]
        if line.startswith("|") or _letters(label) < _MIN_LETTERS:  # column headings
            continue
        if len(cells) == 1:  # a heading, a caption or a note
            heading = label.rstrip(":") if len(label) <= _TITLE_CHARS else ""
            out.append(label)
        elif any(_VALUE.search(c) for c in cells[1:]):
            out.append(f"{heading}: {label}" if heading else label)
            if label.lower().startswith("total"):
                heading = ""
    return out


def _sentences(text: str) -> list[str]:
    return [s.strip() for line in text.split("\n") for s in _SENTENCE_RE.split(line)
            if _letters(s) >= _MIN_LETTERS]


def split(text: str, metadata: dict) -> list[str]:
    """Units of one passage, each led by its section title. Never empty for real text."""
    title = _title(metadata)
    parts = _rows(text) if metadata.get("kind") == "table" else _sentences(text)
    units = [p if not title or p.lower().startswith(title.lower()) else f"{title}: {p}"
             for p in parts or [text]]
    return list(dict.fromkeys(units))
