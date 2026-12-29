"""Generate benchmark v2: a second locked set, built after v1's test split was used.

    python eval/bench/build_v2.py              # everything except prose
    python eval/bench/build_v2.py --prose      # add prose, drafted by the local model

v2 has one split, ``test``. It reuses v1's fact extraction and evidence rules, on
the same 42 filings, but asks only about (company, line item) pairs that v1 never
asked about, in new wording. Counts are printed; questions are not, so that the
person tuning search does not see them. See RUBRIC.md, "Version 2".
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "src"), str(ROOT)]

import build  # noqa: E402
import match  # noqa: E402
from secrag import corpus  # noqa: E402

SEED = 20261229
OUT = HERE / "v2"
QUOTA = {"numeric": 60, "compare_years": 24, "compare_companies": 30, "ambiguous_period": 6}
COMPANY_CAP = 16
METRIC_CAP = 3
PROSE = 30
PREFIX = {"numeric": "num", "compare_years": "cmpy", "compare_companies": "cmpc",
          "ambiguous_period": "ambp", "unanswerable": "unans", "prose": "prose"}

# New wording for v1's line items. {co} and {when} slots; must also read well without {when}.
WORDING = {
    "revenue": ["What was {co}'s total revenue {when}?", "How much did {co} take in overall {when}?"],
    "net_sales": ["What were {co}'s net sales {when}?"],
    "cost_of_sales": ["What was {co}'s cost of sales {when}?",
                      "How much of {co}'s revenue was used up by the cost of what it sold {when}?"],
    "gross_profit": ["What was {co}'s gross profit {when}?",
                     "After the cost of goods, how much gross profit was left for {co} {when}?"],
    "rd": ["What were {co}'s research and development costs {when}?",
           "How much money went into research at {co} {when}?"],
    "sga": ["What were selling, general and administrative expenses at {co} {when}?",
            "How much did {co} spend on running its sales force and head office (SG&A) {when}?"],
    "total_opex": ["What were {co}'s total operating expenses {when}?",
                   "How much did {co} spend in total on operating expenses {when}?"],
    "operating_income": ["What was {co}'s operating income {when}?",
                         "How much did {co}'s core operations earn {when}?"],
    "net_income": ["What was {co}'s net income {when}?", "How much profit did {co} end up with {when}?"],
    "eps_diluted": ["What were {co}'s diluted earnings per share {when}?",
                    "How much was earned for each diluted share of {co} {when}?"],
    "eps_basic": ["What were {co}'s basic earnings per share {when}?",
                  "What was EPS at {co} on a basic share count {when}?"],
    "income_tax": ["What was {co}'s provision for income taxes {when}?",
                   "How much income tax did {co} charge against its earnings {when}?"],
    "tax_rate": ["What effective tax rate did {co} report {when}?",
                 "At what overall rate were {co}'s profits taxed {when}?"],
    "interest_expense": ["What was {co}'s interest expense {when}?",
                         "How much interest did {co} incur {when}?"],
    "total_assets": ["What were {co}'s total assets {when}?",
                     "What did everything on the asset side of {co}'s balance sheet total {when}?"],
    "current_assets": ["What were {co}'s total current assets {when}?",
                       "How much of what {co} owned counted as current assets {when}?"],
    "total_liabilities": ["What were {co}'s total liabilities {when}?",
                          "What did {co}'s obligations of every kind total {when}?"],
    "current_liabilities": ["What were {co}'s total current liabilities {when}?",
                            "How much did {co} have coming due within a year {when}?"],
    "equity": ["What was total shareholders' equity at {co}, before noncontrolling interests, {when}?",
               "How much equity did {co}'s own stockholders have {when}?"],
    "cash": ["What were {co}'s cash and cash equivalents {when}?",
             "How much cash was {co} sitting on, not counting securities, {when}?"],
    "inventory": ["What were {co}'s inventories {when}?", "How much stock was {co} holding {when}?"],
    "receivables": ["What were {co}'s accounts receivable, net, {when}?",
                    "How much was {co} owed by its customers {when}?"],
    "payables": ["What were {co}'s accounts payable {when}?", "How much did {co} owe its vendors {when}?"],
    "ppe": ["What was {co}'s net property, plant and equipment {when}?",
            "What were {co}'s buildings, land and equipment worth on the books, net of depreciation, {when}?"],
    "goodwill": ["What was {co}'s goodwill balance {when}?",
                 "How much goodwill from past deals was {co} carrying {when}?"],
    "lt_debt": ["What was {co}'s long-term debt, not counting the current portion, {when}?",
                "How much long-dated debt was on {co}'s books, beyond the next twelve months, {when}?"],
    "ocf": ["What was {co}'s net cash from operating activities {when}?",
            "How much cash came out of {co}'s operations {when}?"],
    "icf": ["What was {co}'s net cash from investing activities {when}?",
            "What was the net cash effect of {co}'s investing {when}?"],
    "fcf_financing": ["What was {co}'s net cash from financing activities {when}?",
                      "What was the net cash effect of {co}'s financing {when}?"],
    "capex": ["What were {co}'s capital expenditures {when}?",
              "How much did {co} invest in property and equipment {when}?"],
    "dividends_paid": ["What were {co}'s total cash dividends paid {when}?",
                       "How much did {co} pay out in dividends {when}?"],
    "buybacks": ["How much did {co} spend on share repurchases {when}?",
                 "How much of its own stock, in dollars, did {co} repurchase {when}?"],
    "dps": ["What were {co}'s dividends declared per share {when}?",
            "How much did {co} declare in dividends for each share {when}?"],
    "sbc": ["What was {co}'s share-based compensation expense {when}?",
            "How much did paying staff in stock cost {co} {when}?"],
    "da": ["What was {co}'s depreciation and amortization {when}?",
           "How much depreciation and amortization ran through {co}'s cash flow statement {when}?"],
    "advertising": ["What were {co}'s advertising costs {when}?", "How much did {co} put into ads {when}?"],
    "tax_benefits": ["What was {co}'s balance of unrecognized tax benefits {when}?",
                     "How much had {co} set aside in total for unrecognized tax benefits {when}?"],
}
# Lines whose tag means something slightly different at that company.
SKIP = {("XOM", "revenue")}
EARNINGS = ("net_income", "eps_basic", "eps_diluted")
COMPARABLE = (*build.COMPARABLE, "sga", "equity", "current_assets", "current_liabilities",
              "interest_expense", "inventory", "receivables", "ppe", "buybacks", "gross_profit",
              "lt_debt", "fcf_financing", "icf")

UNINDEXED = ["Target", "Goldman Sachs", "Eli Lilly", "Cisco"]
UNDISCLOSED = [
    ("AAPL", "How many Apple Watches did Apple ship in fiscal 2025?", 2025,
     [r"units? (sold|shipped)", r"unit sales", r"million (watches|units)"]),
    ("MSFT", "How many paid Copilot seats had Microsoft sold by the end of fiscal 2025?", 2025,
     [r"number of (paid )?(copilot )?seats", r"\d[\d,.]* (million )?(paid )?(microsoft 365 )?(copilot )?seats"]),
    ("NVDA", "How many data center GPUs did Nvidia ship in fiscal 2025?", 2025,
     [r"units? shipped", r"\d[\d,.]* (million )?gpus? (shipped|sold)", r"gpus (shipped|sold)"]),
    ("AMZN", "How many packages did Amazon deliver in 2024?", 2024,
     [r"packages delivered", r"(million|billion) packages", r"number of packages"]),
    ("HD", "How many self-checkout registers did Home Depot operate in fiscal 2024?", 2024,
     [r"self[- ]?checkout (registers|terminals|lanes)", r"\d[\d,]* self[- ]?checkout"]),
    ("WMT", "What share of Walmart's transactions went through self-checkout in fiscal 2025?", 2025,
     [r"self[- ]?checkout"]),
    ("KO", "How many bottles of Coke Zero Sugar did Coca-Cola sell in 2024?", 2024,
     [r"(million|billion) bottles", r"bottles (sold|of)", r"number of bottles"]),
    ("DIS", "What was the average price of a Disney World day ticket in fiscal 2025?", 2025,
     [r"average (ticket )?price of", r"day ticket", r"ticket prices? of \$"]),
    ("UNH", "How many prior authorization requests did UnitedHealth receive in 2024?", 2024,
     [r"prior authorization requests", r"number of (prior )?authorizations?"]),
    ("VZ", "What average 5G download speed did Verizon's customers get in 2024?", 2024,
     [r"mbps", r"megabits per second", r"average (download )?speeds? of"]),
    ("XOM", "How many electric vehicle chargers did Exxon Mobil run at its stations in 2024?", 2024,
     [r"vehicle chargers?", r"charging (stations|points)"]),
    ("JPM", "What was the average wait time on JPMorgan's customer phone lines in 2024?", 2024,
     [r"wait times?", r"call cent(er|re) (volume|calls)"]),
]


def rows_of(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def v1_rows() -> list[dict]:
    return [r for s in ("dev", "test") for r in rows_of(HERE / "v1" / f"{s}.jsonl")]


class Builder:
    def __init__(self):
        self.rng = random.Random(SEED)
        self.base = build.Builder()  # v1's keys, evidence rules and tags; its rows are not used
        old = v1_rows()
        self.asked = {(g["ticker"], g["metric"]) for r in old for g in r.get("gold_values", [])}
        self.cells = {build.cell(i) for r in old for g in r["evidence"] for i in g if "value" in i}
        self.keys = [k for k in self.base.keys.values() if self.usable(k)]
        self.rows: list[dict] = []
        self.company, self.metric, self.used = Counter(), Counter(), set()
        self.wordings = Counter()

    def usable(self, key) -> bool:
        pair = key["ticker"], key["metric"]
        discontinued = (key["ticker"], key["fy"]) in build.TOTAL_INCLUDING_DISCONTINUED
        return not (key["restated"] or pair in self.asked or pair in SKIP
                    or not Decimal(key["original"]["value"])
                    or (discontinued and key["metric"] in EARNINGS))

    def add(self, kind, question, tickers, years, expected, answer, keys=(), groups=(), tags=(),
            method="ixbrl_fact+text_match", checks=()):
        number = 1 + sum(r["type"] == kind for r in self.rows)
        row = {"id": f"test-v2-{PREFIX[kind]}-{number:03d}", "split": "test", "type": kind,
               "tags": sorted(set(tags)), "question": question, "tickers": list(tickers),
               "fiscal_years": sorted(set(years)), "expected": expected, "gold_answer": answer}
        if keys:
            row["gold_values"] = [build.gold(k, k["original"]) for k in keys]
        row.update(evidence=list(groups), drafted_by="template",
                   verification={"method": method, "checks": list(checks), "human_reviewed": False})
        self.rows.append(row)
        self.company.update(tickers)
        for k in keys:
            self.used.add((k["ticker"], k["metric"]))
            self.metric[kind, k["metric"]] += 1

    def groups(self, *keys):
        found = [self.base.evidence.group(k, k["original"]) for k in keys]
        clash = any(build.cell(i) in self.cells for g in found for i in g)
        return None if clash or not all(found) else found

    def tags(self, keys, groups):
        return {t for k in keys for t in self.base.row_tags(k, groups)}

    def free(self, *keys) -> bool:
        return all((k["ticker"], k["metric"]) not in self.used
                   and self.company[k["ticker"]] < COMPANY_CAP for k in keys)

    def fill(self, key, period) -> str:
        options = WORDING[key["metric"]]
        pick = min(range(len(options)),
                   key=lambda i: (self.wordings[key["metric"], i], self.rng.random()))
        self.wordings[key["metric"], pick] += 1
        return build.fill(options[pick], key["ticker"], period, self.rng)

    def draw(self, kind, pool, make):
        """Take the candidate that keeps companies and line items balanced, until the quota."""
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

    def label(self, key) -> str:
        """The fiscal year, with its end date where readers often get it wrong."""
        end = f" (ended {build.long_date(key['period_end'])})" if key["ticker"] in build.OFFSET else ""
        return f"{key['fy']}{end}"

    def compare_companies(self):
        by = defaultdict(list)
        for k in self.keys:
            if k["metric"] in COMPARABLE:
                by[k["metric"], k["fy"]].append(k)
        pool = [(a, b) for ks in by.values() for i, a in enumerate(ks) for b in ks[i + 1:]
                if Decimal(a["original"]["value"]) != Decimal(b["original"]["value"])]

        def make(keys, groups):
            keys = self.rng.sample(keys, 2)
            groups = self.groups(*keys)  # in the order the question names them
            a, b = (self.rng.choice(build.NAMES[k["ticker"]]) for k in keys)
            name, fy = build.METRICS[keys[0]["metric"]]["name"], keys[0]["fy"]
            n = sum(r["type"] == "compare_companies" for r in self.rows)
            question = [f"In fiscal {fy}, whose {name} was higher, {a}'s or {b}'s?",
                        f"How did {a} and {b} compare on {name} in fiscal {fy}?",
                        f"What was {name} at {a} and at {b} in fiscal {fy}, and which was larger?"][n % 3]
            high = max(keys, key=lambda k: Decimal(k["original"]["value"]))
            self.add("compare_companies", question, [k["ticker"] for k in keys], [fy], "answered",
                     f"{build.NAMES[high['ticker']][0]} was higher: " + ", ".join(
                         f"{build.NAMES[k['ticker']][0]} {build.say(k, k['original'])}" for k in keys)
                     + ".", keys, groups, self.tags(keys, groups) - {"near_miss"})

        self.draw("compare_companies", pool, make)

    def compare_years(self):
        by = defaultdict(list)
        for k in self.keys:
            by[k["ticker"], k["metric"]].append(k)
        pool = []
        for ks in by.values():
            ks.sort(key=lambda k: k["period_end"])
            pool += [(a, b) for i, a in enumerate(ks) for b in ks[i + 1:]
                     if Decimal(a["original"]["value"]) != Decimal(b["original"]["value"])]

        def make(keys, groups):
            first, second = keys
            co, name = self.rng.choice(build.NAMES[first["ticker"]]), build.METRICS[first["metric"]]["name"]
            y1, y2 = first["fy"], self.label(second)
            n = sum(r["type"] == "compare_years" for r in self.rows)
            question = [f"Did {co}'s {name} go up or down between fiscal {y1} and fiscal {y2}, and "
                        "from what to what?",
                        f"What was {co}'s {name} in fiscal {y1} and in fiscal {y2}?",
                        f"By how much did {co}'s {name} move from fiscal {y1} to fiscal {y2}?"][n % 3]
            self.add("compare_years", question, [first["ticker"]], [first["fy"], second["fy"]],
                     "answered", self.base.change_text(first, second), keys, groups,
                     self.tags(keys, groups) - {"near_miss"})

        self.draw("compare_years", pool, make)

    def single(self, kind):
        latest = {t: max(periods) for t, periods in self.base.filings.items()}
        pool = [(k,) for k in self.keys
                if kind == "numeric" or k["period_end"] == latest[k["ticker"]]]

        def make(keys, groups):
            key = keys[0]
            numeric = kind == "numeric"
            question = self.fill(key, build.when(key, self.rng) if numeric else "")
            self.add(kind, question, [key["ticker"]], [key["fy"]], "answered",
                     f"{build.NAMES[key['ticker']][0]}'s {build.METRICS[key['metric']]['name']} for "
                     f"fiscal {key['fy']} was {build.say(key, key['original'])}.", keys, groups,
                     self.tags(keys, groups) | (set() if numeric else {"assumption_required"}))

        self.draw(kind, pool, make)

    def unanswerable(self):
        for i, name in enumerate(UNINDEXED):
            question = build.UNINDEXED_Q[i].format(co=name)
            self.add("unanswerable", question, [], [2024 if "2024" in question else 2025], "abstained",
                     f"{name} is not in the indexed corpus.", tags=["company_not_indexed"],
                     method="manifest_check", checks=[f"company not in manifest: {name}"])
        for ticker, question, year, patterns in UNDISCLOSED:
            texts = [" ".join(match.visible_text(
                corpus.read_raw(ROOT / corpus.raw_relpath(f["accession"]))).split())
                for f in self.base.filings[ticker].values()]
            for pattern in patterns:
                if hits := sum(len(re.findall(pattern, t, re.I)) for t in texts):
                    raise SystemExit(f"undisclosed row invalid: {ticker} {pattern!r} has {hits} hits")
            self.add("unanswerable", question, [ticker], [year], "abstained",
                     "The indexed filings do not disclose this figure.", tags=["not_disclosed"],
                     method="text_search",
                     checks=[{"pattern": p, "hits": 0, "filings_searched": len(texts)} for p in patterns])

    def build(self) -> list[dict]:
        self.compare_companies()
        self.compare_years()
        self.single("ambiguous_period")
        self.single("numeric")
        self.unanswerable()
        return self.rows


# --- prose, drafted by the local model and checked by script ---------------------

DRAFT = """You write one test question about a passage from a company's annual report. The passage's
sentences are numbered. Reply with JSON only: {"question": "...", "sentence": n}.
- The question must have one short factual answer, stated in sentence n alone.
- Ask in plain words of your own. Do not reuse the passage's distinctive phrases.
- Someone who has not seen the passage must understand the question. Never mention the passage,
  the text or a sentence number.
- Do not name the company or the year. Say "the company"."""
CHECK = """The passage's sentences are numbered. Reply with JSON only: {"sentence": n}, where n is the one
sentence that answers the question, or 0 if none does."""


def shared_run(question: str, passage: str, words: int = 5) -> bool:
    """Whether the question copies this many words in a row from the passage."""
    q, p = (re.findall(r"[a-z0-9]+", s.lower()) for s in (question, passage))
    grams = {tuple(p[i:i + words]) for i in range(len(p) - words + 1)}
    return any(tuple(q[i:i + words]) in grams for i in range(len(q) - words + 1))


def draft_prose(wanted: int = PROSE, pool: list | None = None, seed: int = SEED, log=None) -> list[dict]:
    import prose_sample
    from pydantic import BaseModel
    from secrag import config, llm
    from secrag.chunk import _SENTENCE_RE

    class Draft(BaseModel):
        question: str
        sentence: int

    class Check(BaseModel):
        sentence: int

    config.LLM_PROVIDER, config.OLLAMA_NUM_CTX = "ollama", 2048  # passages are short
    old = [i["quote"] for r in v1_rows() for g in r["evidence"] for i in g
           if r["type"] == "prose" and i.get("quote")]
    pool = pool or prose_sample.candidates()
    random.Random(seed).shuffle(pool)
    rows, company, items, why = [], Counter(), Counter(), Counter()

    def ask(system, user, shape):
        try:
            text, _ = llm.generate_with_meta(system, user, max_tokens=120, temperature=0.0, schema=shape)
            return shape.model_validate_json(text)
        except (llm.ProviderError, ValueError):
            return None

    def attempt(c) -> tuple[str, str] | str:
        """(question, quote), or why the passage gave none."""
        if any(match.Passage(c["text"]).has_quote(quote) for quote in old):
            return "passage used in v1"
        sentences = [s.strip() for line in c["text"].split("\n") for s in _SENTENCE_RE.split(line)]
        numbered = "\n".join(f"{i}. {s}" for i, s in enumerate(sentences, 1))
        draft = ask(DRAFT, numbered, Draft)
        if draft is None or not 1 <= draft.sentence <= len(sentences):
            return "no usable draft"
        quote, question = sentences[draft.sentence - 1], draft.question.strip()
        wanted_text = match.normalize(quote)
        if len(wanted_text) < 40 or any(p.text.count(wanted_text) != 1
                                        for p in match.filing_passages(c["accession"])):
            return "sentence too short or not unique in the filing"
        if shared_run(question, c["text"]) or re.search(r"\b(passage|text|sentence|document)\b",
                                                        question, re.I):
            return "wording copied, or it mentions the passage"
        check = ask(CHECK, f"{numbered}\n\nQuestion: {question}", Check)
        if check is None or check.sentence != draft.sentence:
            return "second pass chose another sentence"
        return question, quote

    while pool and len(rows) < wanted:
        c = min(pool, key=lambda c: (company[c["ticker"]], items[c["item"]]))
        pool.remove(c)
        got = attempt(c)
        if isinstance(got, str):
            why[got] += 1
            continue
        question, quote = got
        number = len(rows) + 1
        rows.append({
            "id": f"test-v2-prose-{number:03d}", "split": "test", "type": "prose", "tags": [],
            "question": f"In {build.NAMES[c['ticker']][0]}'s fiscal {c['fiscal_year']} 10-K: {question}",
            "tickers": [c["ticker"]], "fiscal_years": [c["fiscal_year"]],
            "expected": "answered", "gold_answer": quote,
            "evidence": [[{"accession": c["accession"], "filing_id": c["filing_id"],
                           "item": c["item"], "quote": quote}]],
            "verification": {"method": "local_model_draft+second_pass+text_match",
                             "checks": ["sentence occurs once in the filing",
                                        "second pass picked the same sentence",
                                        "question copies no five-word run"],
                             "human_reviewed": False},
            "drafted_by": f"model:{config.OLLAMA_MODEL}"})
        company[c["ticker"]] += 1
        items[c["item"]] += 1
        if log:
            log(rows[-1])
        else:
            print(f"prose {number}/{wanted}", flush=True)
    print("dropped", dict(why))
    return rows


def _passages(accession: str):
    return accession, match.filing_passages(accession)


def read_filings_in_parallel() -> None:
    """Parse every filing up front, in a few processes, instead of one by one on demand."""
    manifest = json.loads((ROOT / "corpus" / "manifest.json").read_text(encoding="utf-8"))
    with Pool(5) as pool:
        ready = dict(pool.map(_passages, [f["accession"] for f in manifest["filings"]], chunksize=1))
    match.filing_passages = ready.__getitem__


# --- checks ----------------------------------------------------------------------

def problems(rows: list[dict]) -> list[str]:
    """v1's checks on the rows, plus no overlap with v1."""
    import validate

    manifest = json.loads((ROOT / "corpus" / "manifest.json").read_text(encoding="utf-8"))
    both = {"dev": [], "test": rows}
    found = [p for p in validate.static_problems(both, manifest)
             if not re.search(r"^(dev|test): \w+ \d+ < quota \d+$|^dev: ", p)]  # v1's quotas
    counts = Counter(r["type"] for r in rows)
    wanted = {**QUOTA, "unanswerable": len(UNINDEXED) + len(UNDISCLOSED), "prose": PROSE}
    found += [f"{kind}: {counts[kind]} rows, not {n}" for kind, n in wanted.items() if counts[kind] != n]
    found += validate.source_problems(both, manifest)
    old = v1_rows()

    def facts(items):
        return {(g["ticker"], g["metric"]) for r in items for g in r.get("gold_values", [])}

    found += [f"asked in v1: {x}" for x in sorted(facts(old) & facts(rows))]
    cells = [{c for r in items for c in validate.evidence_cells(r)} for items in (old, rows)]
    found += [f"evidence also in v1: {c}" for c in sorted(cells[0] & cells[1])]
    questions = {r["question"].lower() for r in old}
    found += [f"{r['id']}: question also in v1" for r in rows if r["question"].lower() in questions]
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prose", action="store_true", help="draft prose rows (needs Ollama)")
    args = parser.parse_args()
    path = OUT / "test.jsonl"
    if (OUT / "MANIFEST.json").exists():
        raise SystemExit("v2 is frozen")
    kept = rows_of(path) if path.exists() else []
    read_filings_in_parallel()
    if args.prose:
        rows = [r for r in kept if r["type"] != "prose"] + draft_prose()
    else:
        rows = Builder().build() + [r for r in kept if r["type"] == "prose"]
    OUT.mkdir(exist_ok=True)
    data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")
    corpus.atomic_write(path, data)
    print(len(rows), dict(Counter(r["type"] for r in rows)))
    print("companies", dict(Counter(t for r in rows for t in r["tickers"])))
    print("line items", len({g["metric"] for r in rows for g in r.get("gold_values", [])}))
    print("sha256", hashlib.sha256(data).hexdigest())
    bad = problems(rows)
    for p in bad[:5]:
        print("FAIL", p)
    print(f"{len(bad)} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
