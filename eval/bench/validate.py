"""Check benchmark v1 against RUBRIC.md. Exits nonzero on any failure.

    python eval/bench/validate.py

Everything is re-derived from the rows, the corpus manifest, the extracted
facts and the raw filings; nothing is taken from build.py.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import match  # noqa: E402

SPLITS = ("dev", "test")
TEST_ONLY = {"KO", "CAT", "DIS", "UNH", "VZ"}
QUOTAS = {
    "dev": {"numeric": 24, "compare": 10, "ambiguous": 6, "unanswerable": 12, "prose": 16},
    "test": {"numeric": 45, "compare": 20, "ambiguous": 12, "unanswerable": 24, "prose": 32},
}
MAX_COMPANY_SHARE = 0.12
MAX_VERBATIM_SHARE = 0.5
ALIASES = {
    "AAPL": ["apple"], "MSFT": ["microsoft"], "NVDA": ["nvidia"], "AMZN": ["amazon"],
    "JPM": ["jpmorgan"], "XOM": ["exxon", "exxonmobil"], "WMT": ["walmart"], "JNJ": ["johnson & johnson", "j&j"],
    "HD": ["home depot"], "KO": ["coca-cola"], "CAT": ["caterpillar"], "DIS": ["disney"],
    "UNH": ["unitedhealth"], "VZ": ["verizon"],
}
TYPES = {"numeric", "prose", "compare_years", "compare_companies", "ambiguous_company",
         "ambiguous_period", "unanswerable"}
REQUIRED = ("id", "split", "type", "tags", "question", "tickers", "fiscal_years", "expected",
            "gold_answer", "evidence", "verification", "drafted_by")
YEAR_CONCEPTS = {
    "total revenue": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"),
    "net income": ("NetIncomeLoss", "ProfitLoss"),
    "total assets": ("Assets",),
    "operating cash flow": ("NetCashProvidedByUsedInOperatingActivities",),
    "diluted EPS": ("EarningsPerShareDiluted",),
}


def family(kind: str) -> str:
    if kind.startswith("compare"):
        return "compare"
    return "ambiguous" if kind.startswith("ambiguous") else kind


def mentions(question: str) -> set[str]:
    q = question.lower()
    return {t for t, names in ALIASES.items()
            if any(re.search(rf"(?<![a-z]){re.escape(n)}(?![a-z])", q) for n in names)}


def evidence_cells(row: dict):
    for group in row["evidence"]:
        for item in group:
            if item.get("quote"):
                yield ("quote", match.normalize(item["quote"]))
            else:
                yield (item["accession"], match.normalize(item["label"]), item["value"])


# --- checks that need only the rows and the manifest ---------------------------

def static_problems(rows: dict[str, list[dict]], manifest: dict) -> list[str]:
    problems: list[str] = []
    accessions = {f["accession"]: f for f in manifest["filings"]}
    latest, years = {}, {}
    for f in manifest["filings"]:
        latest[f["ticker"]] = max(latest.get(f["ticker"], 0), f["fiscal_year"])
        years[f["ticker"], f["fiscal_year"]] = f["period_end"]
    every = [r for split in SPLITS for r in rows[split]]
    for field in ("id", "question"):
        for value, n in Counter(r.get(field) for r in every).items():
            if n > 1:
                problems.append(f"duplicate {field}: {value!r}")

    for split in SPLITS:
        for row in rows[split]:
            rid = row.get("id", "?")

            def bad(message):
                problems.append(f"{rid}: {message}")

            missing = [k for k in REQUIRED if k not in row]
            if missing:
                bad(f"missing fields {missing}")
                continue
            kind, question, tickers = row["type"], row["question"], set(row["tickers"])
            if kind not in TYPES:
                bad(f"unknown type {kind}")
            if row["split"] != split or not rid.startswith(split + "-"):
                bad("split/id mismatch")
            if row["verification"].get("human_reviewed") is not False:
                bad("human_reviewed must be false")
            if split == "dev" and tickers & TEST_ONLY:
                bad("test-only company in dev")
            expected = {"ambiguous_company": "needs_clarification",
                        "unanswerable": "abstained"}.get(kind, "answered")
            if row["expected"] != expected:
                bad(f"expected should be {expected}")
            if mentions(question) != tickers:
                bad(f"companies named {sorted(mentions(question))} != tickers {sorted(tickers)}")
            for group in row["evidence"]:
                if not group:
                    bad("empty evidence group")
                for item in group:
                    filing = accessions.get(item.get("accession"))
                    if not filing or filing["ticker"] not in tickers \
                            or filing["filing_id"] != item.get("filing_id"):
                        bad(f"evidence filing does not belong to the row: {item.get('accession')}")
                    if not (item.get("quote") or (item.get("label") and item.get("value"))):
                        bad("evidence item needs a quote, or a label and value")
            if expected != "answered":
                if row["evidence"] or row.get("gold_values"):
                    bad("non-answerable row must have no evidence or gold values")
                continue
            golds = row.get("gold_values", [])
            wanted = 2 if kind.startswith("compare") else 1
            if kind != "prose":
                if len(row["evidence"]) != wanted or len(golds) != wanted:
                    bad(f"needs exactly {wanted} evidence group(s) and gold value(s)")
                    continue
            for gold, group in zip(golds, row["evidence"]):
                if (gold["ticker"], gold["fiscal_year"]) not in years:
                    bad(f"fiscal year not indexed: {gold['ticker']} {gold['fiscal_year']}")
                    continue
                for item in group:
                    if item.get("quote"):
                        continue
                    ratio = abs(Decimal(gold["value"])) / Decimal(item["value"])
                    if ratio != Decimal(1).scaleb(ratio.adjusted()):
                        bad(f"evidence value {item['value']} is not the gold value rescaled")
                if kind in ("numeric", "compare_years", "compare_companies"):
                    end = date.fromisoformat(years[gold["ticker"], gold["fiscal_year"]])
                    spelled = f"{end:%B} {end.day}, {end.year}"
                    if not (re.search(rf"(fiscal( year(-end)?)?|FY|in|year) ?{gold['fiscal_year']}\b",
                                      question) or spelled in question
                            or re.search(rf"\b{gold['fiscal_year']} fiscal year", question)
                            or re.search(rf"or fiscal {gold['fiscal_year']}\b", question)):
                        bad(f"question does not name fiscal {gold['fiscal_year']}")
            if kind == "prose":
                if len(row["evidence"]) != 1 or not all(i.get("quote") for i in row["evidence"][0]):
                    bad("prose row needs one evidence group of quotes")
                if not all(str(year) in question for year in row["fiscal_years"]):
                    bad("prose question does not name its fiscal year")
                for item in (i for g in row["evidence"] for i in g):
                    filing = accessions.get(item.get("accession"))
                    if filing and filing["fiscal_year"] not in row["fiscal_years"]:
                        bad("prose evidence is from another fiscal year")
            if kind == "ambiguous_period":
                if re.search(r"\b(19|20)\d\d\b|fiscal", question, re.I):
                    bad("ambiguous_period question names a period")
                if golds and golds[0]["fiscal_year"] != latest.get(golds[0]["ticker"]):
                    bad("ambiguous_period gold is not the latest indexed year")
                if "assumption_required" not in row["tags"]:
                    bad("missing assumption_required tag")

        kinds = Counter(family(r["type"]) for r in rows[split])
        for kind, minimum in QUOTAS[split].items():
            # Prose rows are drafted later; their quota applies once any exist.
            if kind == "prose" and not kinds[kind]:
                continue
            if kinds[kind] < minimum:
                problems.append(f"{split}: {kind} {kinds[kind]} < quota {minimum}")
        companies = Counter(t for r in rows[split] for t in r["tickers"])
        for ticker, n in sorted(companies.items()):
            if n > MAX_COMPANY_SHARE * len(rows[split]):
                problems.append(f"{split}: {ticker} is {n}/{len(rows[split])} rows (> 12%)")
        numeric = [r for r in rows[split] if r["type"] == "numeric"]
        if sum("near_miss" in r["tags"] for r in numeric) * 3 < len(numeric):
            problems.append(f"{split}: fewer than a third of numeric rows are near_miss")

    def facts_of(split, field):
        return {(g["ticker"], g[field], g["period_end"])
                for r in rows[split] for g in r.get("gold_values", [])}

    for field in ("metric", "concept"):
        for shared in sorted(facts_of("dev", field) & facts_of("test", field)):
            problems.append(f"fact in both splits: {shared}")
    cells = {s: {c for r in rows[s] for c in evidence_cells(r)} for s in SPLITS}
    for shared in sorted(cells["dev"] & cells["test"]):
        problems.append(f"evidence in both splits: {shared}")
    problems += quote_overlaps(rows)

    labelled = [r for r in every if family(r["type"]) in ("numeric", "compare", "ambiguous")
                and any("label" in i for g in r["evidence"] for i in g)]
    if labelled and verbatim(labelled) > MAX_VERBATIM_SHARE * len(labelled):
        problems.append(f"{verbatim(labelled)}/{len(labelled)} questions paste the row label")
    return problems


def quote_overlaps(rows: dict[str, list[dict]]) -> list[str]:
    """Quotes that share a passage across splits, whichever filing they cite.

    Filings repeat paragraphs from year to year, so text alone is compared,
    with the same 60% contiguous-run rule the matcher uses.
    """
    quotes = {s: [(r["id"], match.normalize(i["quote"]), match.Passage(i["quote"]), i["quote"])
                  for r in rows[s] for g in r.get("evidence", []) for i in g if i.get("quote")]
              for s in SPLITS}
    found = {(a, b) for a, _, pa, qa in quotes["dev"] for b, _, pb, qb in quotes["test"]
             if pa.has_quote(qb) or pb.has_quote(qa)}
    return [f"quoted passage in both splits: {a} and {b}" for a, b in sorted(found)]


def verbatim(rows: list[dict]) -> int:
    return sum(any("label" in i and match.normalize(i["label"]) in match.normalize(r["question"])
                   for g in r["evidence"] for i in g) for r in rows)


# --- checks against the extracted facts and raw filings -------------------------

@lru_cache(maxsize=None)
def facts(accession: str) -> tuple:
    path = ROOT / "data" / "parsed" / "facts" / f"{accession}.jsonl.gz"
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return tuple(json.loads(line) for line in fh)


def annual_or_instant(fact: dict) -> bool:
    if not fact["period_start"]:
        return True
    days = date.fromisoformat(fact["period_end"]) - date.fromisoformat(fact["period_start"])
    return 350 <= days.days <= 380


def printed_step(fact: dict) -> Decimal:
    printed = match.canonical_number(fact["displayed"])
    if not printed or not Decimal(printed) or not Decimal(fact["value"]):
        return Decimal(0)
    scale = (abs(Decimal(fact["value"])) / Decimal(printed)).adjusted()
    return Decimal(1).scaleb(scale + Decimal(printed).as_tuple().exponent)


def negative_controls(item: dict) -> list[str]:
    """The matcher must reject near misses of this very evidence item."""
    accession, failures = item["accession"], []
    if item.get("quote"):
        if not match.satisfies(item, item["quote"], accession):
            failures.append("quote does not match itself")
        if match.satisfies(item, item["quote"], "0000000000-00-000000"):
            failures.append("accepts the wrong accession")
        return failures
    label, value = item["label"], item["value"]
    if not match.satisfies(item, f"{label} $ {value}", accession):
        failures.append("does not match its own row")
    if match.satisfies(item, f"{label} $ {value}", "0000000000-00-000000"):
        failures.append("accepts the wrong accession")
    neighbour = str(Decimal(value) + 1)
    for name, other in (("truncated value", value[:-1]), ("longer digit run", "1" + value + "7"),
                        ("another year's value", neighbour)):
        # The label may itself contain numbers, so use a neutral label here.
        probe = {"accession": accession, "label": "Row label", "value": value}
        if other and match.canonical_number(other) != value \
                and match.satisfies(probe, f"Row label $ {other}", accession):
            failures.append(f"accepts {name}")
    return failures


def source_problems(rows: dict[str, list[dict]], manifest: dict) -> list[str]:
    problems: list[str] = []
    filings = manifest["filings"]
    by_ticker: dict = {}
    for f in filings:
        by_ticker.setdefault(f["ticker"], {})[f["fiscal_year"]] = f
    @lru_cache(maxsize=None)
    def searchable(accession):
        from secrag import corpus

        raw = corpus.read_raw(ROOT / corpus.raw_relpath(accession))
        return " ".join(match.visible_text(raw).split())

    for split in SPLITS:
        for row in rows[split]:
            def bad(message):
                problems.append(f"{row['id']}: {message}")

            for gold in row.get("gold_values", []):
                company = by_ticker[gold["ticker"]]
                end = company[gold["fiscal_year"]]["period_end"]
                if end != gold["period_end"]:
                    bad("gold period_end disagrees with the manifest")
                seen = [(f, x) for f in company.values() for x in facts(f["accession"])
                        if x["concept"] == gold["concept"] and not x["dimensions"]
                        and x["period_end"] == end and annual_or_instant(x)]
                same = [f for f, x in seen if Decimal(x["value"]) == Decimal(gold["value"])]
                if not same:
                    bad(f"gold value {gold['value']} is not a tagged fact")
                    continue
                own = any(f["period_end"] == end for f in same)
                restated_wording = "as restated" in row["question"]
                if own == restated_wording:
                    bad("gold value is not the version (original/restated) the question asks for")
                step = min(printed_step(x) for _, x in seen
                           if Decimal(x["value"]) == Decimal(gold["value"]))
                # Different by more than the rounding of the two printed figures.
                differing = any(
                    printed_step(x) and abs(Decimal(x["value"]) - Decimal(gold["value"]))
                    > (printed_step(x) + step) / 2 for _, x in seen)
                if differing and "restated" not in row["tags"]:
                    bad("figure was restated but the row is not worded as a restatement trap")
            for gold in row.get("gold_values", []):
                if gold["metric"] not in ("net_income", "eps_basic", "eps_diluted"):
                    continue
                split_out = any(
                    "DiscontinuedOperation" in x["concept"] and not x["dimensions"]
                    and x["period_end"] == gold["period_end"] and annual_or_instant(x)
                    and x["period_start"] and Decimal(x["value"])
                    and ("PerDilutedShare" in x["concept"] or "PerBasicShare" in x["concept"]
                         or x["concept"].startswith("us-gaap:IncomeLossFromDiscontinuedOperations"))
                    for f in by_ticker[gold["ticker"]].values() for x in facts(f["accession"]))
                if split_out and "discontinued" not in row["question"]:
                    bad("discontinued operations are reported separately; say which figure is meant")
            for group in row["evidence"]:
                for item in group:
                    legacy, text = match.filing_passages(item["accession"])
                    if not legacy.matches(item):
                        bad(f"evidence not found in legacy text: {item}")
                    if not text.matches(item):
                        bad(f"evidence not found in visible text: {item}")
                    for failure in negative_controls(item):
                        bad(f"matcher {failure}: {item}")
                    if row["type"] == "prose":
                        wanted = match.normalize(item["quote"])
                        for name, passage in (("legacy", legacy), ("visible", text)):
                            count = passage.text.count(wanted)
                            if count != 1:
                                bad(f"prose quote occurs {count} times in {name} text, not once")
            if row["type"] != "unanswerable":
                continue
            tags, years = row["tags"], row["fiscal_years"]
            if "company_not_indexed" in tags:
                if row["tickers"] or mentions(row["question"]):
                    bad("names an indexed company")
            elif "year_not_indexed" in tags:
                ticker, year = row["tickers"][0], years[0]
                noun = next(n for n in YEAR_CONCEPTS if n in row["question"])
                concepts = {f"us-gaap:{c}" for c in YEAR_CONCEPTS[noun]}
                if year >= min(by_ticker[ticker]):
                    bad("year is indexed")
                for f in by_ticker[ticker].values():
                    if any(x["concept"] in concepts and int(x["period_end"][:4]) in (year, year + 1)
                           for x in facts(f["accession"])):
                        bad(f"{noun} for {year} is printed in {f['filing_id']}")
            elif "future_year" in tags:
                if years[0] <= max(by_ticker[row["tickers"][0]]):
                    bad("year is not in the future of the corpus")
            elif "not_disclosed" in tags:
                checks = row["verification"]["checks"]
                if not checks:
                    bad("no search checks recorded")
                for check in checks:
                    for f in by_ticker[row["tickers"][0]].values():
                        if re.search(check["pattern"], searchable(f["accession"]), re.I):
                            bad(f"{check['pattern']!r} is found in {f['filing_id']}")
            else:
                bad("unanswerable row without a reason tag")
    return problems


def load(directory: Path = HERE / "v1") -> dict[str, list[dict]]:
    return {split: [json.loads(line) for line in
                    (directory / f"{split}.jsonl").read_text(encoding="utf-8").splitlines()
                    if line.strip()]
            for split in SPLITS}


def report(rows: dict[str, list[dict]]) -> None:
    def table(title, counter):
        print(f"\n{title:28}" + "".join(f"{s:>7}" for s in SPLITS))
        for key in sorted(set().union(*counter.values())):
            print(f"{key:28}" + "".join(f"{counter[s][key]:>7}" for s in SPLITS))

    table("type", {s: Counter(r["type"] for r in rows[s]) for s in SPLITS})
    table("tag", {s: Counter(t for r in rows[s] for t in r["tags"]) for s in SPLITS})
    table("company (rows naming it)",
          {s: Counter(t for r in rows[s] for t in r["tickers"]) for s in SPLITS})
    labelled = [r for s in SPLITS for r in rows[s]
                if any("label" in i for g in r["evidence"] for i in g)]
    items = [i for s in SPLITS for r in rows[s] for g in r["evidence"] for i in g]
    print("\nrows: " + ", ".join(f"{s}={len(rows[s])}" for s in SPLITS))
    print(f"evidence items: {len(items)} ({sum('quote' in i for i in items)} prose quotes)")
    print(f"questions pasting a row label: {verbatim(labelled)}/{len(labelled)}")


def main() -> int:
    manifest = json.loads((ROOT / "corpus" / "manifest.json").read_text())
    rows = load()
    sys.path.insert(0, str(ROOT / "src"))
    problems = static_problems(rows, manifest) + source_problems(rows, manifest)
    report(rows)
    for split in SPLITS:
        digest = hashlib.sha256((HERE / "v1" / f"{split}.jsonl").read_bytes()).hexdigest()
        print(f"sha256 {split}.jsonl {digest}")
    for problem in problems:
        print("FAIL", problem)
    print(f"\n{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
