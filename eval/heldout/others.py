"""Draw the groups that do not ask for one printed figure: two readings, no answer, and text.

Called by eval.heldout.sample with the same filings and the same printed rows.
"""

from __future__ import annotations

import random
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from secrag import corpus
from secrag.parse import parse_filing
from eval.heldout import rows as printed

SIZES = {"ambiguous": 15, "unanswerable": 25, "text": 25}
SPARE = 3  # briefs per ambiguous question wanted; in the dry run the reader dropped half, for having one natural reading
NOT_COLLECTED = ("Tesla", "Boeing", "Nike", "Pfizer", "Starbucks", "Intel", "General Motors", "FedEx")
# A line, and the word whose absence from every table of a filing shows that the company does not report it
ABSENT = (("inventories", "inventor"), ("research and development expense", "research"), ("goodwill", "goodwill"),
          ("cost of goods sold", "cost of"), ("advertising expense", "advertising"), ("dividends paid", "dividend"),
          ("treasury stock", "treasury"), ("provision for credit losses", "credit loss"), ("premiums earned", "premium"),
          ("deposits from customers", "deposit"))
LINES = ("total assets", "net income", "total revenue", "accounts payable", "operating cash flow", "total liabilities")
_SMALL = frozenset("a an and the of for from in on at to by its their net total other per".split())
# Words that say which kind of a thing a line is, and name nothing on their own
_KINDS = frozenset("current non noncurrent long short term gross basic diluted income share before".split())
_TEXT_ITEMS = ("1", "1A", "7")


def unanswerable(filings: list[dict], names: dict[str, str], table: dict[str, list], rng: random.Random, n: int) -> list[dict]:
    """Five kinds in equal number. The question is written here, since nothing about it needs a writer."""
    out: list[dict] = []
    each = max(1, n // 5)
    by_company = {t: [f for f in filings if f["ticker"] == t] for t in sorted({f["ticker"] for f in filings})}

    def add(kind: str, question: str) -> None:
        out.append({"group": "unanswerable", "kind": kind, "question": question, "gold": []})

    for t in rng.sample(sorted(by_company), min(each, len(by_company))):
        year = min(f["fiscal_year"] for f in by_company[t]) - rng.randint(5, 8)
        add("year not covered", f"What was {names[t]}'s {rng.choice(LINES)} in fiscal {year}?")
    for name in rng.sample(NOT_COLLECTED, min(each, len(NOT_COLLECTED))):
        add("company not covered", f"What was {name}'s {rng.choice(LINES)} in fiscal {max(f['fiscal_year'] for f in filings) - 1}?")
    for t in rng.sample(sorted(by_company), min(each, len(by_company))):
        f = rng.choice(by_company[t])
        add("quarter", f"What was {names[t]}'s {rng.choice(('net income', 'total revenue', 'operating cash flow'))} in the "
                       f"{rng.choice(('first', 'second', 'third'))} quarter of fiscal {f['fiscal_year']}?")
    for t in rng.sample(sorted(by_company), min(each, len(by_company))):
        add("forecast", f"What {rng.choice(('net income', 'total revenue'))} does {names[t]} forecast for fiscal "
                        f"{max(f['fiscal_year'] for f in by_company[t]) + 4}?")
    missing = [(f, line) for f in filings for line, word in ABSENT
               if not any(word in f"{r.label} {r.parents} {r.caption}".lower() for r in table[f["filing_id"]])]
    rng.shuffle(missing)
    seen: set = set()
    for f, line in missing:
        if len(seen) < each and f["ticker"] not in {t for t, _ in seen}:
            seen.add((f["ticker"], line))
            add("line not reported", f"What was {names[f['ticker']]}'s {line} in fiscal {f['fiscal_year']}?")
    return out


def _content(label: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(w for w in re.findall(r"[a-z]+", re.sub(r"\([^)]*\)", " ", label.lower())) if w not in _SMALL))


def ambiguous(filings: list[dict], table: dict[str, list], usable, rng: random.Random, n: int) -> list[dict]:
    """Two lines of one statement that share a name, where neither line is called by the shared words alone."""
    found: dict[tuple, dict] = {}
    for f in filings:
        year = f["fiscal_year"]
        lines = [r for r in table[f["filing_id"]] if r.statement in ("balance", "income") and usable(r, year)
                 and not r.label.lower().startswith("other")]
        for i, a in enumerate(lines):
            for b in lines[i + 1:]:
                x, y = _content(a.label), _content(b.label)
                shared = [w for w in x if w in y]
                cells = dict(a.cells)[year], dict(b.cells)[year]
                if a.statement != b.statement or len(shared) < 2 or not set(shared) - _KINDS or len(x) + len(y) - 2 * len(shared) > 3 \
                        or ("." in cells[0]) != ("." in cells[1]) or abs(printed.number(cells[0])) == abs(printed.number(cells[1])):
                    continue
                if (len(shared) == len(x)) != (len(shared) == len(y)):
                    continue  # one line goes by exactly the shared words, so that is what they mean
                found.setdefault((f["ticker"], " ".join(shared)), {
                    "group": "ambiguous", "words": " ".join(shared), "filing_id": f["filing_id"], "fiscal_year": year, "gold": [
                        {"ticker": f["ticker"], "fiscal_year": year, "filing_id": f["filing_id"], "label": r.label, "caption": r.caption,
                         "parents": r.parents, "displayed": dict(r.cells)[year]} for r in (a, b)]})
    drawn = [found[k] for k in sorted(found)]
    rng.shuffle(drawn)
    return drawn[:n * SPARE]


def paragraphs(path: Path) -> list[tuple[str, str]]:
    parsed = parse_filing(corpus.read_raw(path).decode("utf-8", "replace"))
    return [(b.item, b.text) for b in parsed.blocks if b.kind == "text" and b.item in _TEXT_ITEMS
            and 50 <= len(b.text.split()) <= 170 and sum(c.isdigit() for c in b.text) < 12]


def text(root: Path, filings: list[dict], rng: random.Random, n: int) -> list[dict]:
    """One plain paragraph each, from the business, risk and management discussion sections."""
    order = rng.sample(filings, min(n, len(filings)))
    with ProcessPoolExecutor(max_workers=4) as pool:
        found = list(pool.map(paragraphs, [root / f["raw_path"] for f in order]))
    out: list[dict] = []
    for f, fits in zip(order, found):
        if fits:
            item, passage = rng.choice(fits)
            out.append({"group": "text", "item": item, "passage": passage, "filing_id": f["filing_id"], "ticker": f["ticker"],
                        "fiscal_year": f["fiscal_year"], "gold": []})
    return out
