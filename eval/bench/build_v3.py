"""Generate benchmark v3: a locked set for the answer-fit checks (docs/test-protocol-v3.md).

    python eval/bench/build_v3.py               # build the questions
    python eval/bench/build_v3.py --rephrase    # then reword each one with the local model

Same filings, fact extraction and evidence rules as v1 and v2. Every figure is for a
(company, line item) pair that neither asked about, and most line items are new. It holds
only questions with a figure for an answer, two thirds of them comparisons, because the checks
can only turn an answer into a refusal.

The rules under test and these templates have the same author, so the local model rewords
every question without seeing the rules. A script keeps a rewording only if the companies, years
and the name of the item survive. Counts are printed; questions are not.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "src"), str(ROOT)]

import build  # noqa: E402
import build_v2  # noqa: E402
from build import M, USD_CO  # noqa: E402
from secrag import corpus, scope  # noqa: E402

SEED = 20270103
OUT = HERE / "v3"
QUOTA = {"compare_companies": 50, "compare_years": 45, "numeric": 45}
COMPANY_CAP = 26
METRIC_CAP = 4
SHARES = ("basic_shares", "diluted_shares")

# Line items no earlier set asked about. The name goes into the question word for word.
NEW = {
    "retained_earnings": M("retained earnings", "instant",
        {"RetainedEarningsAccumulatedDeficit": USD_CO}, USD_CO, r"retained|reinvested|accumulated"),
    "pretax_income": M("income before income taxes", "flow",
        {"IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest":
         USD_CO}, USD_CO, r"before|pre-?tax"),
    "us_pretax_income": M("U.S. income before income taxes", "flow",
        {"IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic": USD_CO}, USD_CO,
        r"U\.?S|united states|domestic"),
    "foreign_pretax_income": M("non-U.S. income before income taxes", "flow",
        {"IncomeLossFromContinuingOperationsBeforeIncomeTaxesForeign": USD_CO}, USD_CO,
        r"foreign|international|non-U"),
    "lease_assets": M("operating lease right-of-use assets", "instant",
        {"OperatingLeaseRightOfUseAsset": USD_CO}, USD_CO, r"lease|right-of-use"),
    "lease_cost": M("operating lease cost", "flow", {"OperatingLeaseCost": USD_CO}, USD_CO, r"lease"),
    "long_lease_liabilities": M("long-term operating lease liabilities", "instant",
        {"OperatingLeaseLiabilityNoncurrent": USD_CO}, USD_CO, r"lease"),
    "accumulated_depreciation": M("accumulated depreciation", "instant",
        {"AccumulatedDepreciationDepletionAndAmortizationPropertyPlantAndEquipment": USD_CO}, USD_CO,
        r"accumulated"),
    "gross_ppe": M("property and equipment before depreciation", "instant",
        {"PropertyPlantAndEquipmentGross": USD_CO}, USD_CO, r"gross|total|property|cost"),
    "interest_paid": M("cash paid for interest", "flow", {"InterestPaidNet": USD_CO}, USD_CO, r"interest"),
    "debt_repaid": M("repayments of long-term debt", "flow", {"RepaymentsOfLongTermDebt": USD_CO}, USD_CO,
        r"repay|payment|reduction|debt"),
    "debt_issued": M("proceeds from issuing long-term debt", "flow",
        {"ProceedsFromIssuanceOfLongTermDebt": USD_CO}, USD_CO, r"proceeds|issu|borrow|debt"),
    "current_debt": M("current portion of long-term debt", "instant", {"LongTermDebtCurrent": USD_CO},
        USD_CO, r"current|within one year|debt"),
    "valuation_allowance": M("deferred tax valuation allowance", "instant",
        {"DeferredTaxAssetsValuationAllowance": USD_CO}, USD_CO, r"valuation|allowance"),
    "cash_with_restricted": M("cash, cash equivalents and restricted cash", "instant",
        {"CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": USD_CO}, USD_CO, r"cash"),
    "diluted_shares": M("weighted-average diluted shares outstanding", "flow",
        {"WeightedAverageNumberOfDilutedSharesOutstanding": USD_CO}, USD_CO, r"dilut"),
    "basic_shares": M("weighted-average basic shares outstanding", "flow",
        {"WeightedAverageNumberOfSharesOutstandingBasic": USD_CO}, USD_CO, r"basic|outstanding|shares"),
}
# Left out: flows that are often negative, where "higher" can be read two ways, and names whose
# figure depends on the reader's definition.
UNCLEAR = {"icf", "fcf_financing", "capex", "equity", "net_income", "tax_benefits", "tax_rate", "buybacks"}
RENAME = {"revenue": "total revenue"}

COMPANIES = ["What was {name} at {a} and at {b} in fiscal {fy}, and which company had the larger figure?",
             "Compare {a} and {b} on {name} for fiscal {fy}, with the figure for each."]
YEARS = ["What was {co}'s {name} in fiscal {y1}, and what was it in fiscal {y2}?",
         "Between fiscal {y1} and fiscal {y2}, did {co}'s {name} rise or fall? Give the figure for both years."]
SINGLE = ["What was {co}'s {name} {when}?", "What figure did {co} report for {name} {when}?"]

REWORD = """Reword the question below the way a different person might ask it. Reply with the reworded
question only.
- Keep these words exactly as they are: {keep}.
- Ask for the same thing, including every figure it asks for. Add nothing and leave nothing out.

Question: {question}"""


def old_rows() -> list[dict]:
    return build_v2.v1_rows() + build_v2.rows_of(HERE / "v2" / "test.jsonl")


class Builder(build_v2.Builder):
    """v2's builder with its own line items, quotas and wording."""

    def __init__(self):
        build.METRICS.update(NEW)
        super().__init__()
        self.rng.seed(SEED)
        old = old_rows()
        self.asked = {(g["ticker"], g["metric"]) for r in old for g in r.get("gold_values", [])}
        self.cells = {build.cell(i) for r in old for g in r["evidence"] for i in g if "value" in i}
        self.keys = [k for k in self.base.keys.values()
                     if self.usable(k) and k["metric"] not in UNCLEAR
                     and Decimal(k["original"]["value"]) > 0]

    def add(self, kind, *args, **more):
        super().add(kind, *args, **more)
        self.rows[-1]["id"] = self.rows[-1]["id"].replace("test-v2-", "test-v3-")

    def free(self, *keys) -> bool:
        return all((k["ticker"], k["metric"]) not in self.used
                   and self.company[k["ticker"]] < COMPANY_CAP for k in keys)

    def draw(self, kind, pool, make):
        pool = list(pool)
        self.rng.shuffle(pool)
        while sum(r["type"] == kind for r in self.rows) < QUOTA[kind]:
            pool = [ks for ks in pool if self.free(*ks)]
            if not pool:
                raise SystemExit(f"{kind}: not enough unused facts for the quota")
            keys = min(pool, key=lambda ks: (
                self.metric[kind, ks[0]["metric"]] >= METRIC_CAP,
                sum(self.company[k["ticker"]] for k in ks), self.metric[kind, ks[0]["metric"]]))
            pool.remove(keys)
            groups = self.groups(*keys)
            if groups:
                make(keys, groups)

    def next(self, kind, templates) -> str:
        return templates[sum(r["type"] == kind for r in self.rows) % len(templates)]

    def name(self, key) -> str:
        return build.METRICS[key["metric"]]["name"]

    def compare_companies(self):
        by: dict = {}
        for k in self.keys:
            by.setdefault((k["metric"], k["fy"]), []).append(k)
        pool = [(a, b) for ks in by.values() for i, a in enumerate(ks) for b in ks[i + 1:]
                if Decimal(a["original"]["value"]) != Decimal(b["original"]["value"])]

        def make(keys, groups):
            keys = self.rng.sample(keys, 2)
            groups = self.groups(*keys)
            a, b = (self.rng.choice(build.NAMES[k["ticker"]]) for k in keys)
            fy, high = keys[0]["fy"], max(keys, key=lambda k: Decimal(k["original"]["value"]))
            question = self.next("compare_companies", COMPANIES).format(name=self.name(keys[0]), a=a, b=b, fy=fy)
            self.add("compare_companies", question, [k["ticker"] for k in keys], [fy], "answered",
                     f"{build.NAMES[high['ticker']][0]} was higher: " + ", ".join(
                         f"{build.NAMES[k['ticker']][0]} {say(k)}" for k in keys) + ".",
                     keys, groups, self.tags(keys, groups) - {"near_miss"})

        self.draw("compare_companies", pool, make)

    def compare_years(self):
        by: dict = {}
        for k in self.keys:
            by.setdefault((k["ticker"], k["metric"]), []).append(k)
        pool = []
        for ks in by.values():
            ks.sort(key=lambda k: k["period_end"])
            pool += [(a, b) for i, a in enumerate(ks) for b in ks[i + 1:]
                     if Decimal(a["original"]["value"]) != Decimal(b["original"]["value"])]

        def make(keys, groups):
            first, second = keys
            co = self.rng.choice(build.NAMES[first["ticker"]])
            question = self.next("compare_years", YEARS).format(
                co=co, name=self.name(first), y1=first["fy"], y2=second["fy"]).replace("s's ", "s' ")
            self.add("compare_years", question, [first["ticker"]], [first["fy"], second["fy"]], "answered",
                     f"{co}: {say(first)} in fiscal {first['fy']}, {say(second)} in fiscal {second['fy']}.",
                     keys, groups, self.tags(keys, groups) - {"near_miss"})

        self.draw("compare_years", pool, make)

    def single(self, kind="numeric"):
        def make(keys, groups):
            key = keys[0]
            question = build.fill(self.next(kind, SINGLE).replace("{name}", self.name(key)), key["ticker"],
                                  build.when(key, self.rng), self.rng)
            self.add(kind, question, [key["ticker"]], [key["fy"]], "answered",
                     f"{build.NAMES[key['ticker']][0]}'s {self.name(key)} for fiscal {key['fy']} was "
                     f"{say(key)}.", keys, groups, self.tags(keys, groups))

        self.draw(kind, [(k,) for k in self.keys], make)

    def build(self) -> list[dict]:
        self.compare_companies()
        self.compare_years()
        self.single()
        return self.rows


def say(key) -> str:
    text = build.say(key, key["original"])
    return text.replace("$", "") + " shares" if key["metric"] in SHARES else text


# --- rewording -------------------------------------------------------------------

def must_keep(row: dict) -> list[str]:
    """The item, the companies as named, and the years, all of which must survive."""
    name = build.METRICS[row["gold_values"][0]["metric"]]["name"]
    found = scope.find_corpus_companies(row["question"], brands=False)
    companies = [row["question"][s:e] for spans in found.values() for s, e in spans]
    dates = re.findall(rf"(?:{'|'.join(MONTHS)}) \d{{1,2}}, \d{{4}}", row["question"])
    years = re.findall(r"\b(?:fiscal year ended|fiscal year|fiscal|FY) ?\d{4}\b|\b\d{4} fiscal year\b", row["question"])
    plain_years = [y for y in re.findall(r"\b20\d\d\b", row["question"])
                   if not any(y in part for part in dates + years)]
    return list(dict.fromkeys([name, *companies, *dates, *years, *plain_years]))


MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")


def acceptable(row: dict, text: str, manifest: dict) -> bool:
    keep = must_keep(row)
    before, after = (scope.resolve(q, manifest) for q in (row["question"], text))
    return text.endswith(("?", ".")) and all(part.lower() in text.lower() for part in keep) \
        and text.lower() != row["question"].lower() and len(text) < 320 and "\n" not in text \
        and (before.decision, before.tickers, before.years) == (after.decision, after.tickers, after.years) \
        and set(re.findall(r"\b20\d\d\b", text)) == set(re.findall(r"\b20\d\d\b", row["question"]))


def rephrase(rows: list[dict], log=print) -> list[dict]:
    from secrag import config, llm

    config.LLM_PROVIDER = "ollama"
    manifest = json.loads(config.MANIFEST_PATH.read_text(encoding="utf-8"))
    kept = 0
    for i, row in enumerate(rows):
        if row["drafted_by"] == "template+model":
            continue
        prompt = REWORD.format(keep="; ".join(f'"{x}"' for x in must_keep(row)), question=row["question"])
        for temperature in (0.7, 0.9, 1.1):
            text, _ = llm.generate_with_meta("You reword questions.", prompt, max_tokens=160,
                                             temperature=temperature)
            text = " ".join(text.strip().strip('"').split())
            if acceptable(row, text, manifest):
                row.update(question=text, drafted_by="template+model")
                kept += 1
                break
        if i % 20 == 19:
            log(f"{i + 1} of {len(rows)}, reworded {kept}", flush=True)
    log(f"reworded {kept} of {len(rows)}; the rest keep the template")
    return rows


# --- checks ----------------------------------------------------------------------

def problems(rows: list[dict]) -> list[str]:
    import validate

    build.METRICS.update(NEW)
    manifest = json.loads((ROOT / "corpus" / "manifest.json").read_text(encoding="utf-8"))
    both = {"dev": [], "test": rows}
    found = [p for p in validate.static_problems(both, manifest)
             if not re.search(r"^(dev|test): \w+ \d+ < quota \d+$|^dev: |paste the row label$", p)]
    counts = Counter(r["type"] for r in rows)
    found += [f"{kind}: {counts[kind]} rows, not {n}" for kind, n in QUOTA.items() if counts[kind] != n]
    found += validate.source_problems(both, manifest)
    old = old_rows()

    def facts(items):
        return {(g["ticker"], g["metric"]) for r in items for g in r.get("gold_values", [])}

    found += [f"asked before: {x}" for x in sorted(facts(old) & facts(rows))]
    pairs = Counter((g["ticker"], g["metric"]) for r in rows for g in {g["ticker"]: g for g in r["gold_values"]}.values())
    found += [f"asked twice: {x}" for x, n in pairs.items() if n > 1]
    cells = [{c for r in items for c in validate.evidence_cells(r)} for items in (old, rows)]
    found += [f"evidence used before: {c}" for c in sorted(cells[0] & cells[1])]
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rephrase", action="store_true", help="reword with the local model (needs Ollama)")
    args = parser.parse_args()
    path = OUT / "test.jsonl"
    if (OUT / "MANIFEST.json").exists():
        raise SystemExit("v3 is frozen")
    if args.rephrase:
        build.METRICS.update(NEW)
        rows = rephrase(build_v2.rows_of(path))
    else:
        build_v2.read_filings_in_parallel()
        rows = Builder().build()
    OUT.mkdir(exist_ok=True)
    data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
    corpus.atomic_write(path, data)
    print(len(rows), dict(Counter(r["type"] for r in rows)))
    print("companies", dict(Counter(t for r in rows for t in r["tickers"])))
    print("line items", dict(Counter(r["gold_values"][0]["metric"] for r in rows)))
    print("sha256", hashlib.sha256(data).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main())
