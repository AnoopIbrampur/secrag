"""Structured parsing of EDGAR 10-K HTML: blocks, tables and canonical Item sections.

``parse_filing(html)`` walks the document once, turns it into an ordered list of
heading / text / table blocks, and assigns each block to a canonical 10-K Item.
When the evidence for an Item is weak the block is left unlabeled (``item=""``).
"""

from __future__ import annotations

import math
import re
import warnings
from collections import defaultdict
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, NavigableString, Tag, XMLParsedAsHTMLWarning

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

PARSER_VERSION = "2.0.0"

ITEM_TITLES = {
    "1": "Business",
    "1A": "Risk Factors",
    "1B": "Unresolved Staff Comments",
    "1C": "Cybersecurity",
    "2": "Properties",
    "3": "Legal Proceedings",
    "4": "Mine Safety Disclosures",
    "5": "Market for Registrant's Common Equity",
    "6": "Reserved",
    "7": "Management's Discussion and Analysis",
    "7A": "Quantitative and Qualitative Disclosures About Market Risk",
    "8": "Financial Statements and Supplementary Data",
    "9": "Changes in and Disagreements With Accountants",
    "9A": "Controls and Procedures",
    "9B": "Other Information",
    "9C": "Disclosure Regarding Foreign Jurisdictions that Prevent Inspections",
    "10": "Directors, Executive Officers and Corporate Governance",
    "11": "Executive Compensation",
    "12": "Security Ownership of Certain Beneficial Owners and Management",
    "13": "Certain Relationships and Related Transactions",
    "14": "Principal Accountant Fees and Services",
    "15": "Exhibits and Financial Statement Schedules",
    "16": "Form 10-K Summary",
}
_ORDER = {k: i for i, k in enumerate(ITEM_TITLES)}

# First words a genuine heading title may start with.
_TITLE_KEYS = {
    "1": r"(description of )?(our )?business",
    "1A": r"risk",
    "1B": r"unresolved",
    "1C": r"cyber",
    "2": r"(description of )?propert",
    "3": r"legal",
    "4": r"(mine|\(?removed|submission)",
    "5": r"market",
    "6": r"\[?(reserved|selected)",
    "7": r"management",
    "7A": r"(quantitative|qualitative)",
    "8": r"(consolidated )?financial statements",
    "9": r"changes",
    "9A": r"controls",
    "9B": r"other",
    "9C": r"disclosure",
    "10": r"(directors|executive officers)",
    "11": r"executive",
    "12": r"security",
    "13": r"(certain|related)",
    "14": r"principal",
    "15": r"(exhibit|financial statement)",
    "16": r"(form 10|10-k|summary)",
}


@dataclass
class Block:
    kind: str  # "heading" | "text" | "table"
    text: str
    item: str = ""
    subsection: str = ""
    order: int = 0
    header_lines: int = 0  # tables: leading caption/header lines in ``text``


@dataclass
class Section:
    item: str
    label: str
    start: int  # first block order
    end: int  # last block order, inclusive
    n_chars: int = 0


@dataclass
class ParsedFiling:
    blocks: list[Block] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)


def section_label(item: str) -> str:
    return f"Item {item} - {ITEM_TITLES[item]}" if item in ITEM_TITLES else "Unlabeled"


# --------------------------------------------------------------------------- walk

_HIDDEN_STYLE = re.compile(r"display:\s*none", re.I)
_BOLD_STYLE = re.compile(r"font-weight:\s*(bold|[6-9]00)", re.I)
_SPACED_STYLE = re.compile(r"(padding-left|margin-left|display:\s*inline-block)", re.I)
_BREAK_STYLE = re.compile(r"(page-)?break-(before|after):\s*(always|page)", re.I)
_BLOCK_TAGS = {
    "address", "article", "blockquote", "body", "caption", "center", "dd", "div", "dl",
    "dt", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "html", "li",
    "main", "nav", "ol", "p", "pre", "section", "table", "tbody", "td", "tfoot", "th",
    "thead", "tr", "ul",
}


def _norm(text: str) -> str:
    text = text.replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class _Raw:
    kind: str
    text: str
    bold: bool = False
    linked: bool = False
    ids: list = field(default_factory=list)
    header_lines: int = 0
    page_edge: bool = False


class _Walker:
    def __init__(self) -> None:
        self.out: list[_Raw] = []
        self._parts: list[str] = []
        self._chars = 0
        self._bold_chars = 0
        self._linked = False
        self._ids: list[str] = []
        self.breaks: list[int] = []  # output positions where a page break occurs

    def add_text(self, s: str, bold: bool, linked: bool) -> None:
        self._parts.append(s)
        n = len(s.strip())
        if n:
            self._chars += n
            if bold:
                self._bold_chars += n
            if linked:
                self._linked = True

    def flush(self) -> None:
        text = _norm("".join(self._parts))
        if text:
            self.emit(_Raw("text", text, self._bold_chars >= 0.9 * self._chars, self._linked))
        self._parts, self._chars, self._bold_chars, self._linked = [], 0, 0, False

    def emit(self, raw: _Raw) -> None:
        raw.ids, self._ids = self._ids + raw.ids, []
        self.out.append(raw)

    def walk(self, root: Tag) -> None:
        # Explicit stack: filings nest deeply enough to threaten recursion.
        stack: list[tuple] = [("node", root, False, False)]
        while stack:
            op, node, bold, linked = stack.pop()
            if op == "exit":
                self.flush()
                if node is not None:  # page break after element
                    self.breaks.append(len(self.out))
                continue
            if isinstance(node, NavigableString):
                if type(node) is NavigableString or node.__class__.__name__ == "CData":
                    self.add_text(str(node), bold, linked)
                continue
            name = node.name
            if node.get("id"):
                if name in _BLOCK_TAGS:
                    self.flush()
                self._ids.append(node["id"])
            elif name == "a" and node.get("name"):
                self._ids.append(node["name"])
            style = node.get("style") or ""
            if name in ("b", "strong") or (style and _BOLD_STYLE.search(style)):
                bold = True
            if name == "a" and str(node.get("href", "")).startswith("#"):
                linked = True
            if name == "br":
                self._parts.append(" ")
                continue
            brk = _BREAK_STYLE.search(style) if style else None
            if name == "hr" or (brk and brk.group(2).lower() == "before"):
                self.flush()
                self.breaks.append(len(self.out))
            if name == "table":
                self.flush()
                if node.find("table") is None and self._table(node):
                    continue
            if name in _BLOCK_TAGS:
                self.flush()
                after = node if brk and brk.group(2).lower() == "after" else None
                stack.append(("exit", after, bold, linked))
            elif style and _SPACED_STYLE.search(style):
                self._parts.append(" ")
            for child in reversed(node.contents):
                stack.append(("node", child, bold, linked))

    def _table(self, table: Tag) -> bool:
        """Emit ``table`` as a data table; return False if it is only layout."""
        rows = _grid(table)
        if not rows or not _is_data_table(rows):
            return False
        text, header_lines = _render_table(rows)
        if not text:
            return True
        ids = [t["id"] for t in table.find_all(id=True)]
        links = table.find("a", href=re.compile("^#")) is not None
        self.emit(_Raw("table", text, linked=links, ids=ids, header_lines=header_lines))
        return True


# -------------------------------------------------------------------------- tables


@dataclass
class _Cell:
    start: int
    end: int
    text: str


def _cell_text(cell: Tag) -> str:
    parts: list[str] = []
    for node in cell.descendants:
        if isinstance(node, Tag):
            if node.name in _BLOCK_TAGS or node.name == "br":
                parts.append(" ")
        elif type(node) is NavigableString:
            parts.append(str(node))
    return _norm("".join(parts))


def _span(cell: Tag, attr: str) -> int:
    try:
        return max(1, min(int(cell.get(attr, 1)), 200))
    except (TypeError, ValueError):
        return 1


def _grid(table: Tag) -> list[list[_Cell]]:
    rows: list[list[_Cell]] = []
    occupied: dict[int, int] = {}  # column -> remaining rowspan
    for tr in table.find_all("tr"):
        col, cells = 0, []
        taken = {c for c, n in occupied.items() if n > 0}
        occupied = {c: n - 1 for c, n in occupied.items() if n > 1}
        for td in tr.find_all(["td", "th"], recursive=False):
            while col in taken:
                col += 1
            width, height = _span(td, "colspan"), _span(td, "rowspan")
            text = _cell_text(td)
            if text:
                cells.append(_Cell(col, col + width, text))
            if height > 1:
                for c in range(col, col + width):
                    occupied[c] = height - 1
            col += width
        if cells:
            rows.append(_merge_split_cells(cells))
    return rows


_NUMBERISH = re.compile(r"^[\$€£]?\s?\(?[\$€£]?\s?-?\d[\d,]*(\.\d+)?\s?\)?\s?(%|x|bps|pts?)?\)?$")
_DASH = re.compile(r"^[\$€£]?\s?[—–\-]+\s?%?$")
_PREFIX = {"$", "(", "$(", "($", "€", "£", "(€", "€("}
_SUFFIX = {")", "%", ")%", "%)", "x"}


def _is_value(text: str) -> bool:
    return bool(_NUMBERISH.match(text) or _DASH.match(text) or text in ("N/A", "NM", "N/M", "*"))


def _merge_split_cells(cells: list[_Cell]) -> list[_Cell]:
    out: list[_Cell] = []
    prefix, prefix_start = "", None
    for c in cells:
        if c.text in _PREFIX:
            prefix += c.text
            prefix_start = c.start if prefix_start is None else prefix_start
            continue
        if not prefix and c.text in _SUFFIX and out and re.search(r"[\d—–\-]\)?%?$", out[-1].text):
            out[-1] = _Cell(out[-1].start, c.end, out[-1].text + c.text)
            continue
        if prefix:
            c = _Cell(prefix_start, c.end, prefix + c.text)
            prefix, prefix_start = "", None
        out.append(c)
    if prefix:
        out.append(_Cell(prefix_start, prefix_start + 1, prefix))
    return out


_MARKER = re.compile(r"^([•●▪■◦○·\-–—*]|\(?[a-z0-9]{1,3}[\)\.]|\(\d{1,2}\))$", re.I)
_ITEM_CELL = re.compile(r"^(part\s+[iv]+\b.{0,3})?items?\s*\d{1,2}[A-C]?\b", re.I)


def _is_data_table(rows: list[list[_Cell]]) -> bool:
    multi = [r for r in rows if len(r) >= 2 and not _MARKER.match(r[0].text)]
    if not multi:
        return False
    if len(rows) <= 3 and any(_ITEM_CELL.match(r[0].text) for r in rows):
        return False  # a heading laid out as a table
    if len(rows) <= 2 and not any(_is_value(c.text) for r in multi for c in r[1:]):
        return False  # running header/footer or side-by-side prose
    lengths = [len(c.text) for r in rows for c in r]
    return sum(lengths) / len(lengths) <= 200


_MONTH = r"(january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)"
_PERIOD = re.compile(
    rf"^\(?((fiscal )?(year )?(19|20)\d\d|{_MONTH}\.? \d{{1,2}},?( (19|20)\d\d)?|(19|20)\d\d\s?\(?\d\)?)\)?$",
    re.I,
)
_UNITS = re.compile(r"\b(in (millions|billions|thousands)|dollars in|per share data)\b", re.I)


def _is_header_row(row: list[_Cell], label_row: bool) -> bool:
    values = [c.text for c in row if _is_value(c.text) and not _PERIOD.match(c.text)]
    if values:
        return False
    if label_row:  # only the label column is filled: units/period captions count
        t = row[0].text
        return bool(_UNITS.search(t) or re.search(r"\b(ended|as of)\b", t, re.I))
    return True


def _is_period_row(row: list[_Cell]) -> bool:
    """A labelled row that still reads as a header: units label or all periods."""
    if _UNITS.search(row[0].text) or re.search(r"\b(ended|as of)\b", row[0].text, re.I):
        return True
    return all(_PERIOD.match(c.text) or _UNITS.search(c.text) for c in row[1:])


def _render_table(rows: list[list[_Cell]]) -> tuple[str, int]:
    first_col = min(r[0].start for r in rows)

    def is_label(c: _Cell) -> bool:
        return c.start == first_col and not _PERIOD.match(c.text) and not _is_value(c.text)

    # Header = leading rows up to the last period/unit row. A lone title row
    # only counts when such a row follows it.
    # Once a row with a filled label column has been taken as the column header,
    # later rows must look like periods or units, or text tables become all header.
    n_head, labelled = 0, False
    for i, r in enumerate(rows[:8]):
        label_only = len(r) == 1 and r[0].start == first_col
        has_label = r[0].start == first_col
        if _is_header_row(r, label_only) and (label_only or not (labelled and has_label) or _is_period_row(r)):
            n_head = i + 1
            labelled = labelled or (has_label and not label_only)
        elif not label_only:
            break
    if n_head == len(rows):
        n_head = 0

    # Logical columns = clusters of overlapping value cells in the body rows.
    spans = sorted(
        (c.start, c.end) for r in rows[n_head:] for c in r if not is_label(c)
    )
    widths = defaultdict(int)
    for s, e in spans:
        widths[(s, e)] += 1
    # Narrow spans define clusters first so one wide cell cannot fuse two columns.
    clusters: list[list[int]] = []
    for s, e in sorted(widths, key=lambda se: (se[1] - se[0], se[0])):
        hits = [c for c in clusters if s < c[1] and c[0] < e]
        if not hits:
            clusters.append([s, e])
        elif len(hits) == 1:
            hits[0][0], hits[0][1] = min(hits[0][0], s), max(hits[0][1], e)
    clusters.sort()

    def place(c: _Cell) -> int | None:
        best, best_overlap = None, 0
        for i, (s, e) in enumerate(clusters):
            overlap = min(c.end, e) - max(c.start, s)
            if overlap > best_overlap:
                best, best_overlap = i, overlap
        return best

    lines = []
    for row in rows:
        if len(row) == 1:
            lines.append(row[0].text)
            continue
        label = [c.text for c in row if is_label(c)]
        slots = [""] * len(clusters)
        extra = []
        for c in row:
            if is_label(c):
                continue
            i = place(c)
            if i is None:
                extra.append(c.text)
            else:
                slots[i] = f"{slots[i]} {c.text}".strip()
        parts = [" ".join(label)] + slots + extra
        while parts and not parts[-1]:
            parts.pop()
        lines.append(" | ".join(parts).strip())
    return "\n".join(lines), n_head


# ----------------------------------------------------------------- post-processing

_PAGE_NUM = re.compile(r"^(page\s*)?(\d{1,3}|[ivx]{1,5}|F-\d{1,3})$", re.I)
_ITEM_HEAD = re.compile(
    r"^(?:part\s+[iv]+\s*[\.,:\-–—|]?\s*)?items?\s*(\d{1,2}[A-C]?)(?![\w])"
    r"(?:\s*(?:and|&|,)\s*\d{1,2}[A-C]?(?![\w]))*\s*[\.\:\-–—|]*\s*(.*)$",
    re.I,
)
_XREF = re.compile(
    r"^(of|in|above|below|and|or|to|for|under|is|are|was|which|within|through|included|contains?)\b"
    r"|\b(of|in) (this|the) (annual )?(report|form 10-k)\b|\bof part\b|[\"”]\s*(of|in|for|above|below)\b",
    re.I,
)


def _furniture(raw: list[_Raw], breaks: list[int]) -> set[int]:
    """Indices of page numbers and repeated running headers/footers."""
    drop: set[int] = set()
    edge: set[int] = set()
    for b in breaks:
        edge.update(range(b - 3, b + 3))
    for i, r in enumerate(raw):
        if r.kind == "text" and _PAGE_NUM.match(r.text):
            drop.add(i)
            edge.update(range(i - 2, i + 3))
    groups: dict[str, list[int]] = defaultdict(list)
    for i, r in enumerate(raw):
        # A "footer | page" layout table counts as furniture too.
        # Short stock answers recur legitimately and are never furniture.
        if len(r.text) <= 120 and "\n" not in r.text and r.text.rstrip(".").lower() not in ("none", "not applicable"):
            # Item numbers distinguish headings; other digits are page counters.
            key = r.text.lower()
            groups[key if _ITEM_HEAD.match(key) else re.sub(r"\d+", "#", key)].append(i)
    for key, idx in groups.items():
        near = [i for i in idx if i in edge]
        always = key == "table of contents" or re.search(r"(form #-k|annual report)\s*\|\s*#$", key)
        if len(idx) >= 4 and (always or (len(near) >= 4 and len(near) >= 0.6 * len(idx))):
            # Keep the first occurrence: it is often the real heading.
            drop.update(idx if always else near[1:] if near[0] == idx[0] else near)
    return drop


def _looks_heading(r: _Raw) -> bool:
    t = r.text
    if r.kind != "text" or len(t) > 160 or not re.search(r"[A-Za-z]{3}", t):
        return False
    if t.endswith((",", ";")) or t.startswith(("•", "●", "(")):
        return False
    if _ITEM_HEAD.match(t):
        return True
    if r.bold:
        return not (t.endswith(".") and len(t) > 100)
    letters = [c for c in t if c.isalpha()]
    return len(t) <= 100 and not t.endswith(".") and all(c.isupper() for c in letters)


def _item_candidates(raw: list[_Raw], toc_targets: dict[str, str]) -> list[tuple[int, str, int]]:
    """(block index, item, title score) for every plausible Item heading."""
    out = []
    for i, r in enumerate(raw):
        if r.kind != "text" or r.linked:
            continue
        m = _ITEM_HEAD.match(r.text)
        if not m:
            continue
        item, rest = m.group(1).upper(), m.group(2).strip()
        if item not in ITEM_TITLES:
            continue
        titled = bool(re.match(_TITLE_KEYS[item], rest, re.I))
        if len(r.text) > 300 and not titled:
            continue
        if rest and (_XREF.search(rest[:120]) or (rest[0].islower())):
            continue
        if titled:
            score = 4
        elif not rest:
            nxt = raw[i + 1].text if i + 1 < len(raw) else ""
            score = 4 if re.match(_TITLE_KEYS[item], nxt, re.I) else 1
        else:
            score = 2
        out.append((i, item, score))
    # Table-of-contents anchors point at the real start even without a heading.
    have = {item for _, item, score in out if score >= 2}
    for i, r in enumerate(raw):
        if r.linked:
            continue
        for anchor in r.ids:
            item = toc_targets.get(anchor)
            if item and item not in have:
                out.append((i, item, 3))
                have.add(item)
    return sorted(out)


def _best_chain(cands: list[tuple[int, str, int]], offsets: list[int]) -> list[tuple[int, str]]:
    """Highest-weight subsequence with strictly increasing Item order."""
    if not cands:
        return []
    weights = []
    for n, (i, item, score) in enumerate(cands):
        end = next((j for j, other, _ in cands[n + 1:] if other != item), len(offsets) - 1)
        length = offsets[end] - offsets[i]
        weights.append(score * 3 + min(math.log10(length + 1), 4) + 0.5 * i / len(offsets))
    best = list(weights)
    back = [-1] * len(cands)
    for n, (i, item, _) in enumerate(cands):
        for p in range(n):
            j, other, _ = cands[p]
            if j < i and _ORDER[other] < _ORDER[item] and best[p] + weights[n] > best[n]:
                best[n], back[n] = best[p] + weights[n], p
    n = max(range(len(cands)), key=best.__getitem__)
    chain = []
    while n >= 0:
        chain.append((cands[n][0], cands[n][1]))
        n = back[n]
    return chain[::-1]


_REGIONS = [
    ("7", re.compile(r"^management[’'`]?s discussion and analysis( of (the )?(consolidated )?(financial condition|results).*)?[:.]?$", re.I)),
    ("8", re.compile(
        r"^(management[’']?s (annual )?report on internal control.*"
        r"|reports? of independent registered public accounting firm"
        r"|(index to )?(the )?consolidated financial statements( and (supplementary data|notes))?"
        r"|consolidated statements? of [a-z’'’ ,()]+"
        r"|consolidated balance sheets?"
        r"|notes to (the )?(consolidated )?financial statements( \(continued\))?)[:.]?$", re.I)),
    ("15", re.compile(r"^(index to exhibits|exhibits? index)$", re.I)),
    # A "Financial Section" opens with summaries that belong to no Item.
    ("", re.compile(r"^(signatures|financial section|glossary of terms.*)$", re.I)),
]
_STUB_CHARS = 4000


def _relocate(raw: list[_Raw], items: list[str]) -> None:
    """Assign MD&A / financial statements that physically sit after Item 15."""
    size: dict[str, int] = defaultdict(int)
    for r, item in zip(raw, items):
        size[item] += len(r.text)
    stubs = {k for k in ("7", "8") if size[k] < _STUB_CHARS}
    if not stubs:
        return
    start = next((i for i, it in enumerate(items) if it in ("15", "16")), None)
    if start is None:
        return
    current = None
    for i in range(start, len(raw)):
        r = raw[i]
        if r.kind == "text" and len(r.text) <= 160 and not r.linked:
            for item, pattern in _REGIONS:
                if pattern.match(r.text):
                    # MD&A never restarts once the statements have begun.
                    if not (item == "7" and (current == "8" or "7" not in stubs)):
                        if not (item == "8" and "8" not in stubs):
                            current = item
                    break
        if current is not None:
            items[i] = current


def _captions(raw: list[_Raw]) -> list[_Raw]:
    """Fold a unit/caption line into the table that immediately follows it."""
    out: list[_Raw] = []
    for r in raw:
        if r.kind == "table" and out and out[-1].kind == "text":
            prev = out[-1]
            t = prev.text
            if (
                len(t) <= 400
                and not _ITEM_HEAD.match(t)
                and (_UNITS.search(t) or t.endswith(":") or re.search(r"following table", t, re.I))
            ):
                out.pop()
                r.text = f"{t}\n{r.text}"
                r.header_lines += 1
                r.ids = prev.ids + r.ids
        out.append(r)
    return out


def _toc_targets(soup: BeautifulSoup) -> dict[str, str]:
    targets: dict[str, str] = {}
    for a in soup.find_all("a", href=re.compile("^#")):
        row = a.find_parent("tr") or a.parent
        m = _ITEM_HEAD.match(_norm(row.get_text(" ")))
        if m and m.group(1).upper() in ITEM_TITLES:
            targets.setdefault(a["href"][1:], m.group(1).upper())
    return targets


def parse_filing(html: str) -> ParsedFiling:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "title"]):
        tag.decompose()
    for tag in soup.find_all(lambda t: t.name in ("ix:hidden", "ix:header")):
        tag.decompose()
    for tag in soup.find_all(style=_HIDDEN_STYLE):
        if not tag.decomposed:
            tag.decompose()
    targets = _toc_targets(soup)

    walker = _Walker()
    walker.walk(soup.body or soup)
    walker.flush()
    drop = _furniture(walker.out, walker.breaks)
    raw = [r for i, r in enumerate(walker.out) if i not in drop]

    offsets = [0]
    for r in raw:
        offsets.append(offsets[-1] + len(r.text))
    chain = _best_chain(_item_candidates(raw, targets), offsets)

    items = [""] * len(raw)
    starts = dict(chain)
    current = ""
    for i, r in enumerate(raw):
        current = starts.get(i, current)
        if i not in starts and r.kind == "text" and re.match(r"^signatures$", r.text, re.I):
            if current and _ORDER[current] >= _ORDER["8"]:
                current = ""
        items[i] = current
    _relocate(raw, items)

    # Captions are folded per item run so a caption never drags across Items.
    parsed = ParsedFiling()
    subsection, last_item, i = "", None, 0
    while i < len(raw):
        j = i
        while j < len(raw) and items[j] == items[i]:
            j += 1
        item = items[i]
        if item != last_item:
            subsection, last_item = "", item
        first = len(parsed.blocks)
        for r in _captions(raw[i:j]):
            kind = r.kind
            if kind == "text" and _looks_heading(r):
                kind = "heading"
                if not _ITEM_HEAD.match(r.text) and not re.match(r"^part\s+[iv]+$", r.text, re.I):
                    subsection = r.text
            parsed.blocks.append(
                Block(kind, r.text, item, subsection, len(parsed.blocks), r.header_lines)
            )
        run = parsed.blocks[first:]
        parsed.sections.append(
            Section(item, section_label(item), first, len(parsed.blocks) - 1,
                    sum(len(b.text) for b in run))
        )
        i = j
    return parsed
