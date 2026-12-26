"""Seeded sample of filing passages from which prose questions are written by hand.

    python eval/bench/prose_sample.py [--out candidates.jsonl]

Candidates are ``text`` blocks of 300-1400 characters in the narrative Items,
balanced over companies, fiscal years and Items. Companies in ``TEST_ONLY``
go to test. For the rest the split is a seeded hash of (ticker, Item), so a
paragraph repeated across a company's years cannot land in both splits.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from secrag.parse import parse_filing  # noqa: E402

SEED = 20261226
TOTAL = 150
ITEMS = ("1", "1A", "1C", "2", "3", "5", "7", "7A", "8", "9A")
# Items with more askable content are drawn more often.
WEIGHT = {"1": 4, "1A": 4, "1C": 2, "2": 1, "3": 2, "5": 1, "7": 4, "7A": 1, "8": 3, "9A": 1}
TEST_ONLY = {"KO", "CAT", "DIS", "UNH", "VZ"}
DEV_SHARE = 0.45
MAX_COMPANY_SHARE = 0.12
MIN_CHARS, MAX_CHARS = 300, 1400
BOILERPLATE = re.compile(
    r"forward-looking statements|incorporated (herein )?by reference|"
    r"private securities litigation reform act|see accompanying notes", re.I)


def manifest() -> list[dict]:
    return json.loads((ROOT / "corpus" / "manifest.json").read_text(encoding="utf-8"))["filings"]


def html_of(accession: str) -> str:
    path = ROOT / "data" / "raw" / f"{accession}.htm.gz"
    return gzip.decompress(path.read_bytes()).decode("utf-8", "replace")


def split_of(ticker: str, item: str) -> str:
    if ticker in TEST_ONLY:
        return "test"
    digest = hashlib.sha256(f"{SEED}:{ticker}:{item}".encode()).digest()
    return "dev" if int.from_bytes(digest[:8], "big") / 2**64 < DEV_SHARE else "test"


def candidates() -> list[dict]:
    out = []
    for filing in manifest():
        for block in parse_filing(html_of(filing["accession"])).blocks:
            if block.kind != "text" or block.item not in ITEMS:
                continue
            if not MIN_CHARS <= len(block.text) <= MAX_CHARS or BOILERPLATE.search(block.text):
                continue
            out.append({"split": split_of(filing["ticker"], block.item), "ticker": filing["ticker"],
                        "fiscal_year": filing["fiscal_year"], "period_end": filing["period_end"],
                        "filing_id": filing["filing_id"], "accession": filing["accession"],
                        "item": block.item, "order": block.order,
                        "subsection": block.subsection, "text": block.text})
    return out


def sample(pool: list[dict], total: int = TOTAL) -> list[dict]:
    rng = random.Random(SEED)
    pool = list(pool)
    rng.shuffle(pool)
    splits = Counter(c["split"] for c in pool)
    # Dev is about a third of the benchmark's prose rows.
    wanted = {"dev": round(total * 0.36), "test": total - round(total * 0.36)}
    chosen: list[dict] = []
    for split in ("dev", "test"):
        left = [c for c in pool if c["split"] == split]
        cap = max(1, int(MAX_COMPANY_SHARE * min(wanted[split], splits[split])))
        company, year, item, cell = Counter(), Counter(), Counter(), Counter()
        picked: list[dict] = []
        while left and len(picked) < wanted[split]:
            open_ = [c for c in left if company[c["ticker"]] < cap]
            if not open_:
                break
            best = min(open_, key=lambda c: (
                item[c["item"]] / WEIGHT[c["item"]], company[c["ticker"]],
                cell[c["ticker"], c["item"]], year[c["fiscal_year"]]))
            left.remove(best)
            picked.append(best)
            company[best["ticker"]] += 1
            year[best["fiscal_year"]] += 1
            item[best["item"]] += 1
            cell[best["ticker"], best["item"]] += 1
        chosen += picked
    for n, c in enumerate(chosen, 1):
        c["n"] = n
    return chosen


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="write the sampled passages as JSON lines")
    args = parser.parse_args()
    pool = candidates()
    chosen = sample(pool)
    print("eligible", len(pool), "sampled", len(chosen))
    for name in ("split", "ticker", "fiscal_year", "item"):
        print(name, dict(sorted(Counter(c[name] for c in chosen).items())))
    if args.out:
        args.out.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chosen),
                            encoding="utf-8")


if __name__ == "__main__":
    main()
