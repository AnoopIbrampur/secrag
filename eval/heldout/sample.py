"""Draw printed rows for the held-out questions.

    python -m eval.heldout.sample --root DIR --out DIR [--seed 20261229] [--each N]
    python -m eval.heldout.sample --root DIR --rules

Writes briefs.jsonl (what the question writer sees: company, caption, row label, year, no value) and
gold.jsonl (the printed cells). Values never appear in a brief.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from secrag import corpus
from secrag.compute import short_name
from eval.heldout import others
from eval.heldout import rows as printed

SEED = 20261229
SIZES = {"statement": 60, "note": 30, "companies": 40, "years": 40, "calculation": 15, "part": 20}
# A label that names both directions, or an amount that is normally positive, keeps its sign when it is negative.
_BOTH_WAYS = re.compile(r"\((?:[\w ]*\b)?(income|loss|losses|gains?|benefit|credit|used|paid|received|expense|provided|repayments?|payments?|proceeds)\b[^)]*\)", re.I)
_USUALLY_POSITIVE = re.compile(r"\b(?:income|earnings|profit|margin|gains?|equity|net cash|cash flows?)\b", re.I)
_COST = re.compile(r"\b(?:expenses?|tax|taxes|payments?|paid|purchases?|loss|losses|costs?|repayments?|acquisitions?|amortization|depreciation)\b", re.I)
# Totals of a statement, where a bracket means a loss or an outflow. On another income line, such as interest income
# deducted from expenses, a bracket may be layout, and the printed table alone does not say which.
_TOTAL = re.compile(r"^(?:total |consolidated )*(?:net (?:income|earnings|loss|cash)|(?:operating|other) income|(?:income|earnings) (?:before|from)|"
                    r"gross|retained|reinvested|accumulated other)", re.I)
_EITHER_WAY = re.compile(r"\beffect of\b|\badjustments?\b|\baccumulated other comprehensive\b|\btranslation\b", re.I)
# A bracket on these cannot be read as a size or as a sign without knowing the company's layout, so they are not drawn.
_CHANGE = re.compile(r"\b(?:increase|decrease|changes?)\b", re.I)
_SKIP = re.compile(r"^(?:consolidated|total|other|other,? net|balance|current|net|less|deferred|federal|foreign|state|domestic|thereafter)\W*$|par value|"
                   r"balance at|beginning|end(?:ing)? of|^\W*\d|authorized", re.I)
_SHARES = re.compile(r"dilutive|share equivalents|\bshares\b(?! repurchased)|stock (?:outstanding|issued)", re.I)
_PARENT = re.compile(r"\bparent\b|registrant", re.I)
_PART = re.compile(r"segment|geograph|by region|by product|product line|disaggregat", re.I)


def clean(label: str) -> str:
    return re.sub(r"\s*(?:\(\w{1,2}\)|\d)$", "", " ".join(label.split())).strip(" :")


def is_per_share(row: printed.Row, cell: str) -> bool:
    text = f"{row.parents} {row.label}"
    return bool(re.search(r"per (?:\w+ )?share|per common", text, re.I)
                or row.statement and "." in cell and re.search(r"\bbasic\b|\bdiluted\b|per (?:\w+ )?share", f"{text} {row.caption}", re.I))


def power(row: printed.Row, cell: str, fallback: int | None) -> int:
    """Power of ten of a cell. Per-share lines are never scaled."""
    if is_per_share(row, cell):
        return 0
    return row.scale if row.scale is not None else fallback or 0


def gold(row: printed.Row, filing: dict, year: int, fallback: int | None) -> dict:
    """The printed cell as a value. Brackets around a cost or a payment are only layout, so such a line is scored on
    its size. A line that can go either way keeps its sign (`signed`), and `negative` lists words that state it."""
    cell = dict(row.cells)[year]
    value = printed.number(cell)
    scale = power(row, cell, fallback)
    percent = "%" in cell
    per_share = is_per_share(row, cell)
    label = clean(row.label)
    both = _BOTH_WAYS.findall(label)
    what = re.sub(r"\bbefore\b.*", "", label, flags=re.I)  # "income before income taxes" is an income
    signed = bool(both) or bool(_EITHER_WAY.search(label)) or bool(_USUALLY_POSITIVE.search(what)) and not _COST.search(what)
    if not signed:
        value = abs(value)
    return {"ticker": filing["ticker"], "fiscal_year": year, "bracketed": cell.strip().startswith(("(", "$(", "-")), "period_end": filing["period_end"] if year == filing["fiscal_year"] else None,
            "value": str(value / 100 if percent else value.scaleb(scale)), "displayed": cell,
            "unit": "pure" if percent else "USD/shares" if per_share else "USD",
            "filing_id": filing["filing_id"], "label": row.label, "caption": row.caption, "parents": row.parents,
            "statement": row.statement, "signed": signed, "negative": sorted({w.lower() for w in both}) if value < 0 else []}


def excluded(row: printed.Row, year: int) -> str:
    """Why a printed row is not drawn, or "". Counted by `--rules` and published in the protocol."""
    cell = dict(row.cells).get(year)
    label = clean(row.label)
    if cell is None or printed.number(cell) in (None, 0):
        return "no figure for the year"
    if not 4 <= len(label) <= 110:
        return "label under 4 or over 110 characters"
    if _SHARES.search(label):
        return "a number of shares"
    if _SKIP.search(label):
        return "a bare or structural label"
    if _PARENT.search(row.caption):
        return "parent-company table"
    bracketed = printed.number(cell) < 0
    if bracketed and (_CHANGE.search(f"{row.parents} {label}") or re.search(r"\btax", label, re.I) and not _BOTH_WAYS.search(label)):
        return "bracket on a change or a tax line"
    if bracketed and _USUALLY_POSITIVE.search(label) and not _COST.search(label) and not _BOTH_WAYS.search(label) \
            and (not _TOTAL.search(label) or re.search("noncontrolling", label, re.I)):
        return "bracket on an income line that may be layout"
    if "." in cell and "%" not in cell and abs(printed.number(cell)) < 100 and not is_per_share(row, cell):
        return "small decimal that may be per share"
    return "" if row.scale is not None or row.statement or "." not in cell else "no scale given"


def usable(row: printed.Row, year: int) -> bool:
    return not excluded(row, year)


def conflicting(rows: list[printed.Row], year: int) -> set[tuple[str, str]]:
    """(where, label) pairs that the filing prints with more than one value for the year. A question naming only the
    label would have two right answers. `where` is "statement", "" for the whole filing, or the heading above a row."""
    values: dict[tuple[str, str], set] = defaultdict(set)
    for r in rows:
        cell = dict(r.cells).get(year)
        if cell is None or (value := printed.number(cell)) is None:
            continue
        label = clean(r.label).lower()
        for where in {"", f"under {r.parents}"} | ({"statement"} if r.statement else set()):
            values[where, label].add(abs(value))
    return {key for key, found in values.items() if len(found) > 1}


def fiscal(row: printed.Row, filing: dict) -> printed.Row | None:
    """Columns as fiscal years. "January 28, 2024" is fiscal 2023 at a company that names years that way. Where only
    the caption hints that columns are dates, nothing is guessed and the row is not used."""
    gap = int(filing["period_end"][:4]) - filing["fiscal_year"]
    if not gap or row.dated is False:
        return row
    return None if row.dated is None else replace(row, cells=tuple((y - gap, cell) for y, cell in row.cells))


def _rows(job: tuple[dict, str]) -> list[printed.Row]:
    filing, path = job
    found = printed.rows(filing["filing_id"], corpus.read_raw(Path(path)).decode("utf-8", "replace"))
    return [r for row in found if (r := fiscal(row, filing))]


def read_tables(root: Path) -> tuple[list[dict], dict[str, list[printed.Row]]]:
    filings = sorted((f for f in corpus.load_manifest(root)["filings"] if f["status"] == "ok"), key=lambda f: f["filing_id"])
    with ProcessPoolExecutor(max_workers=4) as pool:
        return filings, dict(zip([f["filing_id"] for f in filings], pool.map(_rows, [(f, str(root / f["raw_path"])) for f in filings])))


def shared_lines(filings: list[dict], table: dict[str, list[printed.Row]], fallback: dict, twice: dict) -> dict[tuple[str, str], dict[tuple[str, int], dict]]:
    """(statement, printed label) -> (company, year) -> cell, for every line of the statements. No list of known lines
    is used: which lines can be compared depends only on what the filings print."""
    lines: dict[tuple[str, str], dict[tuple[str, int], dict]] = defaultdict(dict)
    for f in filings:
        year = f["fiscal_year"]
        for r in table[f["filing_id"]]:
            label = clean(r.label).lower()
            if r.statement and usable(r, year) and ("statement", label) not in twice[f["filing_id"]]:
                lines[r.statement, label.replace("\u2019", "'")].setdefault((f["ticker"], year), gold(r, f, year, fallback[f["filing_id"]]))
    return lines


def one_order(a: dict, b: dict) -> bool:
    """Whether two printed amounts have one right order. A smaller loss is both a fall and a rise, so of the lines
    printed in brackets only totals that keep their sign and plain costs are compared."""
    label = a["label"]
    clear = (a["signed"] or bool(_COST.search(label))) and not re.search(r"\bloss(?:es)?\b|\bdeficit\b|\bused\b", label, re.I)
    return a["unit"] == b["unit"] and a["value"] != b["value"] and (clear or not (a["bracketed"] or b["bracketed"]))


def pairs(lines: dict, across: str) -> list[tuple]:
    """(line, a, b) for two companies in one year, or two years of one company."""
    same, apart = (1, 0) if across == "companies" else (0, 1)
    return [(line, a, b) for line, at in lines.items() for a in at for b in at if a[apart] < b[apart] and a[same] == b[same]]


def draw(root: Path, seed: int = SEED, each: int | None = None, tables=None) -> list[dict]:
    """Questions about printed figures, then the groups that have no single figure as the answer.
    `each` caps every group, for a small practice run."""
    sizes = {g: min(n, each or n) for g, n in {**SIZES, **others.SIZES}.items()}
    rng = random.Random(seed)
    filings, table = tables or read_tables(root)
    by_id = {f["filing_id"]: f for f in filings}
    fallback: dict[str, int | None] = {}
    for f in filings:
        declared = [r.scale for r in table[f["filing_id"]] if r.scale]
        fallback[f["filing_id"]] = max(set(declared), key=declared.count) if declared else None
    twice = {f["filing_id"]: conflicting(table[f["filing_id"]], f["fiscal_year"]) for f in filings}
    drawn: list[dict] = []

    def add(group: str, golds: list[dict], **more) -> None:
        drawn.append({"id": f"h1-{group}-{sum(d['group'] == group for d in drawn) + 1:03d}", "group": group, "gold": golds, **more})

    def in_turn(group: str) -> str:
        """Half of every group is asked in everyday words, half close to the printed label."""
        return "everyday" if sum(d["group"] == group for d in drawn) % 2 else "plain"

    def spread(group: str, pick, where) -> None:
        """The same number of rows from each filing in turn, so no large filing dominates."""
        want, order, taken = sizes[group], filings[:], set()
        rng.shuffle(order)
        for _ in range(20):
            for f in order:
                if sum(d["group"] == group for d in drawn) >= want:
                    return
                year = f["fiscal_year"]
                rows = [r for r in table[f["filing_id"]] if usable(r, year) and pick(r) and (f["ticker"], clean(r.label).lower()) not in taken
                        and (where(r), clean(r.label).lower()) not in twice[f["filing_id"]]]
                if rows:
                    row = rng.choice(rows)
                    taken.add((f["ticker"], clean(row.label).lower()))
                    add(group, [gold(row, f, year, fallback[f["filing_id"]])],
                        style=in_turn(group))

    spread("statement", lambda r: bool(r.statement), lambda r: "statement")
    on_statement = {(r.filing_id, dict(r.cells).get(by_id[r.filing_id]["fiscal_year"], "").strip("$() ")) for rows in table.values() for r in rows if r.statement}
    spread("note", lambda r: not r.statement and not _PART.search(r.caption + r.parents)
           and (r.filing_id, dict(r.cells)[by_id[r.filing_id]["fiscal_year"]].strip("$() ")) not in on_statement, lambda r: "")
    spread("part", lambda r: not r.statement and bool(_PART.search(r.caption + r.parents)), lambda r: f"under {r.parents}")

    lines = shared_lines(filings, table, fallback, twice)
    # two companies that print the same label: each label once before any is used again
    options = [(line, a, b) for line, a, b in pairs(lines, "companies") if one_order(lines[line][a], lines[line][b])]
    rng.shuffle(options)
    used: dict = defaultdict(list)
    for limit in range(1, 9):
        for line, a, b in options:
            if sum(map(len, used.values())) < sizes["companies"] and len(used[line]) < limit and (a, b) not in used[line]:
                used[line].append((a, b))
                add("companies", [lines[line][a], lines[line][b]], style=in_turn("companies"))
    # two years of one company, then a line against total assets: the companies take turns, and no line is used twice
    tickers = sorted({f["ticker"] for f in filings})
    rng.shuffle(tickers)
    years = {t: [(line, a, b) for line, a, b in pairs(lines, "years") if a[0] == t and one_order(lines[line][a], lines[line][b])] for t in tickers}
    total = lines["balance", "total assets"]
    shares = {t: [(line, k) for line, at in lines.items() for k in at if line[0] == "balance" and line[1] != "total assets" and k[0] == t
                  and k in total and at[k]["unit"] == "USD" and Decimal(at[k]["value"]) > 0] for t in tickers}
    for group, pool in (("years", years), ("calculation", shares)):
        taken: set = set()
        for t in tickers * 20:
            if len(taken) >= sizes[group] or not (left := [o for o in pool[t] if (t, o[0]) not in taken]):
                continue
            line, *at = rng.choice(left)
            taken.add((t, line))
            if group == "years":
                add(group, [lines[line][k] for k in at], style=in_turn(group))
            else:
                x, y = lines[line][at[0]], total[at[0]]
                add(group, [x, y], line=f"{clean(x['label'])} as a percentage of total assets", result=str(Decimal(x["value"]) / Decimal(y["value"])),
                    style=in_turn(group))
    names = {f["ticker"]: short_name(f["ticker"], f["company"]) for f in filings}
    for d in (*others.ambiguous(filings, table, usable, lambda r, f, year: gold(r, f, year, fallback[f["filing_id"]]), rng, sizes["ambiguous"]),
              *others.unanswerable(filings, names, table, rng, sizes["unanswerable"]),
              *others.text(root, filings, rng, sizes["text"])):
        add(d.pop("group"), d.pop("gold"), **d)
    return [{**d, "company": [by_id[g["filing_id"]]["company"] for g in d["gold"]] or
             [by_id[d["filing_id"]]["company"]] if "filing_id" in d or d["gold"] else []} for d in drawn]


def brief(d: dict) -> dict:
    """What the writer sees. No value, and nothing about how any system works."""
    extra = {k: d[k] for k in ("question", "words", "passage", "fiscal_year") if k in d}
    if not d["gold"] and d["company"]:
        extra["company"] = d["company"][0]
    return {"id": d["id"], "group": d["group"], "style": d.get("style"), "line": d.get("line"), **extra,
            "rows": [{"company": c, "fiscal_year": g["fiscal_year"], "caption": g["caption"], "heading": g["parents"], "row": clean(g["label"])}
                     for c, g in zip(d["company"], d["gold"])]}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--each", type=int)
    parser.add_argument("--rules", action="store_true", help="count the rows that each exclusion removes, and draw nothing")
    args = parser.parse_args(argv)
    if args.rules:
        filings, table = read_tables(args.root)
        for where in ("statements", "notes"):
            found = Counter(excluded(r, f["fiscal_year"]) or "can be drawn" for f in filings for r in table[f["filing_id"]] if bool(r.statement) == (where == "statements"))
            print(where, json.dumps(dict(found.most_common()), indent=1))
        twice = {f["filing_id"]: conflicting(table[f["filing_id"]], f["fiscal_year"]) for f in filings}
        lines = shared_lines(filings, table, {f["filing_id"]: 6 for f in filings}, twice)
        for across in ("companies", "years"):
            found = pairs(lines, across)
            print(f"pairs of {across}: {len(found)}, without one clear order: {sum(not one_order(lines[n][a], lines[n][b]) for n, a, b in found)}")
        return
    drawn = draw(args.root, args.seed, args.each)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, make in (("gold", lambda d: d), ("briefs", brief)):
        (args.out / f"{name}.jsonl").write_text("".join(json.dumps(make(d), ensure_ascii=False) + "\n" for d in drawn), encoding="utf-8")
    print({g: sum(d["group"] == g for d in drawn) for g in (*SIZES, *others.SIZES)})


if __name__ == "__main__":
    main()
