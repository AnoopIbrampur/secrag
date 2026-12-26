"""Generate the deterministic part of benchmark v1: numeric, comparison,
ambiguous and unanswerable rows. See RUBRIC.md.

    python eval/bench/build.py

Prose rows already present in v1/*.jsonl are preserved.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "src")]

import match  # noqa: E402
from secrag import corpus  # noqa: E402

SEED = 20260101
SPLITS = ("dev", "test")
TEST_ONLY = ("KO", "CAT", "DIS", "UNH", "VZ")
QUOTA = {"dev": {"numeric": 26, "compare_years": 8, "compare_companies": 4,
                 "ambiguous_company": 3, "ambiguous_period": 3},
         "test": {"numeric": 48, "compare_years": 14, "compare_companies": 8,
                  "ambiguous_company": 6, "ambiguous_period": 6}}
COMPANY_CAP = {"dev": 6, "test": 9}
METRIC_CAP = {"dev": 2, "test": 3}
ID_PREFIX = {"numeric": "num", "compare_years": "cmpy", "compare_companies": "cmpc",
             "ambiguous_company": "ambc", "ambiguous_period": "ambp", "unanswerable": "unans"}

NAMES = {
    "AAPL": ["Apple"], "MSFT": ["Microsoft"], "NVDA": ["NVIDIA", "Nvidia"], "AMZN": ["Amazon"],
    "JPM": ["JPMorgan Chase", "JPMorgan"], "XOM": ["ExxonMobil", "Exxon Mobil"],
    "WMT": ["Walmart"], "JNJ": ["Johnson & Johnson", "J&J"], "HD": ["Home Depot"],
    "KO": ["Coca-Cola"], "CAT": ["Caterpillar"], "DIS": ["Disney", "Walt Disney"],
    "UNH": ["UnitedHealth", "UnitedHealth Group"], "VZ": ["Verizon"],
}
OFFSET = ("NVDA", "WMT", "HD")  # company year labels that readers often get wrong

USD_CO = "AAPL AMZN CAT DIS HD JNJ JPM KO MSFT NVDA UNH VZ WMT XOM"


def M(name, kind, tags, tickers, label, *questions):
    """A curated concept. ``tags``: {us-gaap concept: tickers that use it}."""
    return {"name": name, "kind": kind, "label": re.compile(label, re.I),
            "tags": {t: c for c, ts in tags.items() for t in ts.split() if t in tickers.split()},
            "q": list(questions)}


RFC = "RevenueFromContractWithCustomerExcludingAssessedTax"
# Each question has a {co} and a {when} slot and must also read well without {when}.
METRICS = {
    "revenue": M("total revenue", "flow",
        {RFC: "AAPL AMZN HD JNJ MSFT", "Revenues": "CAT DIS JPM KO NVDA UNH VZ WMT XOM"},
        USD_CO, r"revenue|sales",
        "How much money did {co} bring in from its top line {when}?",
        "What was {co}'s top-line figure {when}?",
        "What did {co}'s revenues add up to {when}?"),
    "net_sales": M("net sales", "flow", {RFC: "WMT"}, "WMT", r"net sales",
        "Excluding membership and other income, how much did {co} sell {when}?",
        "What did {co}'s merchandise sales, net, come to {when}?"),
    "cost_of_sales": M("cost of sales", "flow",
        {"CostOfGoodsAndServicesSold": "AAPL AMZN JNJ KO MSFT",
         "CostOfRevenue": "CAT HD NVDA WMT"},
        USD_CO, r"cost of",
        "What did it cost {co} to produce the goods and services it sold {when}?",
        "How high were {co}'s direct costs of what it sold {when}?",
        "What figure did {co} report for the cost of the products it sold {when}?"),
    "gross_profit": M("gross profit", "flow", {"GrossProfit": "AAPL HD JNJ KO MSFT NVDA"},
        USD_CO, r"gross (profit|margin)",
        "How much did {co} keep from sales after direct product costs {when}?",
        "What were {co}'s gross profit dollars {when}?"),
    "rd": M("research and development expense", "flow",
        {"ResearchAndDevelopmentExpense": "AAPL CAT MSFT NVDA XOM"},
        USD_CO, r"research",
        "How much did {co} spend on R&D {when}?",
        "What was {co}'s investment in developing new products and technology, as expensed, {when}?",
        "How big was the R&D line at {co} {when}?"),
    "sga": M("selling, general and administrative expense", "flow",
        {"SellingGeneralAndAdministrativeExpense": "AAPL CAT DIS HD JNJ KO NVDA VZ WMT XOM"},
        USD_CO, r"selling|general and administrative|sg&a",
        "How much overhead in the form of SG&A did {co} record {when}?",
        "What were {co}'s SG&A costs {when}?",
        "What did {co} expense for selling and administrative overhead {when}?"),
    "total_opex": M("total operating expenses", "flow",
        {"OperatingExpenses": "AAPL HD MSFT NVDA"}, USD_CO, r"operating expenses",
        "How much were {co}'s operating costs in total, below gross profit, {when}?",
        "What did {co}'s combined opex add up to {when}?"),
    "operating_income": M("operating income", "flow",
        {"OperatingIncomeLoss": "AAPL AMZN CAT HD KO MSFT NVDA UNH VZ WMT"},
        USD_CO, r"^(consolidated |total )?(operating (income|profit)|earnings from operations)",
        "How much profit did {co} make from its operations {when}?",
        "What operating profit did {co} report {when}?",
        "What did {co} earn from operations, before interest and taxes, {when}?"),
    "net_income": M("net income attributable to shareholders", "flow",
        {"NetIncomeLoss": "AAPL AMZN DIS HD JNJ JPM KO MSFT NVDA UNH VZ WMT XOM",
         "NetIncomeLossAvailableToCommonStockholdersBasic": "CAT"},
        USD_CO, r"net (income|earnings)|^profit|income \(loss\) attributable",
        "What was {co}'s bottom-line profit attributable to its shareholders {when}?",
        "How much did {co} earn after all expenses and taxes, attributable to the company, {when}?",
        "What were {co}'s after-tax earnings attributable to the company {when}?"),
    "eps_diluted": M("diluted earnings per share", "flow",
        {"EarningsPerShareDiluted": USD_CO}, USD_CO,
        r"diluted|dilution|per share|net income attributable",
        "What was {co}'s diluted EPS {when}?",
        "On a fully diluted basis, how much did {co} earn per share {when}?",
        "What earnings per share, counting dilution, did {co} post {when}?"),
    "eps_basic": M("basic earnings per share", "flow",
        {"EarningsPerShareBasic": "AAPL AMZN CAT DIS HD JNJ JPM KO MSFT NVDA UNH WMT"},
        USD_CO, r"basic|no dilution|per share|per common share",
        "What was {co}'s basic (undiluted) EPS {when}?",
        "Before any dilution, what did {co} earn per common share {when}?"),
    "income_tax": M("income tax expense", "flow",
        {"IncomeTaxExpenseBenefit": USD_CO}, USD_CO,
        r"^(?!.*\brate).*((provision|expense).*tax|income tax|taxes on income)",
        "How much income tax expense did {co} book {when}?",
        "What was {co}'s tax provision on its income {when}?"),
    "tax_rate": M("effective tax rate", "rate",
        {"EffectiveIncomeTaxRateContinuingOperations": USD_CO}, USD_CO, r"effective.*rate",
        "What share of pre-tax income went to income taxes at {co} {when}?",
        "What was {co}'s effective income tax rate {when}?"),
    "interest_expense": M("interest expense", "flow",
        {"InterestExpense": "AMZN HD JNJ JPM KO MSFT NVDA UNH VZ XOM"}, USD_CO, r"interest expense",
        "How much did borrowing cost {co} in interest {when}?",
        "What were {co}'s interest charges {when}?"),
    "total_assets": M("total assets", "instant", {"Assets": USD_CO}, USD_CO, r"total assets",
        "What was the size of {co}'s balance sheet, measured by everything it owns, {when}?",
        "How much in assets did {co} report altogether {when}?"),
    "current_assets": M("total current assets", "instant", {"AssetsCurrent": USD_CO}, USD_CO,
        r"total current assets",
        "How much did {co} hold in short-term (current) assets {when}?",
        "What was the sum of {co}'s assets classified as current {when}?"),
    "total_liabilities": M("total liabilities", "instant", {"Liabilities": USD_CO}, USD_CO,
        r"total liabilities",
        "How much did {co} owe in total {when}?",
        "What did all of {co}'s liabilities add up to {when}?"),
    "current_liabilities": M("total current liabilities", "instant",
        {"LiabilitiesCurrent": USD_CO}, USD_CO, r"total current liabilities",
        "How large were {co}'s short-term obligations {when}?",
        "What was the sum of {co}'s liabilities classified as current {when}?"),
    "equity": M("shareholders' equity", "instant",
        {"StockholdersEquity": "AAPL AMZN DIS HD JPM KO MSFT NVDA WMT XOM"}, USD_CO,
        r"equity",
        "What was the book value belonging to {co}'s own shareholders {when}?",
        "How much shareholder equity, excluding noncontrolling interests, did {co} have {when}?"),
    "cash": M("cash and cash equivalents", "instant",
        {"CashAndCashEquivalentsAtCarryingValue": USD_CO}, USD_CO,
        r"^cash and cash equivalents",
        "How much cash and equivalents, leaving out marketable securities and restricted cash, "
        "did {co} have {when}?",
        "What was {co}'s cash balance, including equivalents but not investments, {when}?"),
    "inventory": M("inventories", "instant",
        {"InventoryNet": "AAPL AMZN CAT DIS HD JNJ KO MSFT NVDA VZ WMT"}, USD_CO, r"inventor",
        "What value of unsold goods and materials was {co} carrying {when}?",
        "How much inventory sat on {co}'s books {when}?"),
    "receivables": M("net accounts receivable", "instant",
        {"AccountsReceivableNetCurrent": "AAPL AMZN CAT HD JNJ KO MSFT NVDA UNH"}, USD_CO,
        r"receivable",
        "How much were customers and others still due to pay {co} in trade receivables {when}?",
        "What was {co}'s net receivables balance {when}?"),
    "payables": M("accounts payable", "instant",
        {"AccountsPayableCurrent": "AAPL AMZN CAT DIS HD JNJ MSFT NVDA VZ WMT"}, USD_CO,
        r"payable",
        "How much did {co} still have to pay its suppliers {when}?",
        "What was {co}'s trade payables balance {when}?"),
    "ppe": M("net property, plant and equipment", "instant",
        {"PropertyPlantAndEquipmentNet": "AAPL AMZN CAT HD JNJ KO MSFT NVDA UNH VZ WMT XOM"},
        USD_CO, r"(property|equipment).*(net|less)|net property",
        "What was the depreciated carrying value of {co}'s physical assets {when}?",
        "After accumulated depreciation, how much PP&E did {co} carry {when}?"),
    "goodwill": M("goodwill", "instant", {"Goodwill": USD_CO}, USD_CO, r"goodwill",
        "How much acquisition goodwill was on {co}'s balance sheet {when}?",
        "What carrying amount did {co} assign to goodwill {when}?"),
    "lt_debt": M("long-term debt excluding the current portion", "instant",
        {"LongTermDebtNoncurrent": "AAPL AMZN CAT DIS JNJ KO MSFT NVDA UNH WMT"}, USD_CO,
        r"long-term (debt|borrowings)|term debt|^borrowings",
        "How much debt due beyond one year did {co} carry {when}?",
        "Leaving out what was due within a year, what were {co}'s long-term borrowings {when}?"),
    "ocf": M("net cash from operating activities", "flow",
        {"NetCashProvidedByUsedInOperatingActivities": USD_CO}, USD_CO, r"operating|operations",
        "How much cash did {co}'s day-to-day business generate (or consume) {when}?",
        "What was {co}'s operating cash flow {when}?"),
    "icf": M("net cash from investing activities", "flow",
        {"NetCashProvidedByUsedInInvestingActivities": USD_CO}, USD_CO, r"investing",
        "What was {co}'s net investing cash flow (negative if cash went out) {when}?",
        "On net, how much cash did {co}'s investment activity provide or use {when}?"),
    "fcf_financing": M("net cash from financing activities", "flow",
        {"NetCashProvidedByUsedInFinancingActivities": USD_CO}, USD_CO, r"financing",
        "What was {co}'s net financing cash flow (negative if cash went out) {when}?",
        "On net, how much cash did {co}'s funding activity provide or use {when}?"),
    "capex": M("capital spending", "flow",
        # not CAT: its line excludes equipment leased to others
        {"PaymentsToAcquirePropertyPlantAndEquipment": "AAPL DIS JNJ KO MSFT UNH WMT XOM",
         "PaymentsToAcquireProductiveAssets": "AMZN HD NVDA"}, USD_CO,
        r"capital expenditure|property|equipment|parks",
        "How much cash did {co} put into capex {when}?",
        "What did {co} pay out to buy and build long-lived assets {when}?",
        "What was {co}'s capital spending {when}?"),
    "dividends_paid": M("cash dividends paid", "flow",
        {"PaymentsOfDividendsCommonStock": "CAT DIS HD MSFT UNH WMT XOM",
         "PaymentsOfDividends": "AAPL JPM KO NVDA VZ"}, USD_CO, r"dividend",
        "How much cash did {co} hand to shareholders as dividends {when}?",
        "In total dollars, what did {co}'s dividend payments come to {when}?"),
    "buybacks": M("share repurchases", "flow",
        {"PaymentsForRepurchaseOfCommonStock":
         "AAPL CAT DIS HD JNJ JPM KO MSFT NVDA UNH WMT XOM"}, USD_CO,
        r"repurchase|treasury|purchase of company stock|stock acquired",
        "How much cash did {co} spend buying back its own stock {when}?",
        "What was the cash outlay for {co}'s buybacks {when}?"),
    "dps": M("dividends declared per share", "flow",
        {"CommonStockDividendsPerShareDeclared": "AAPL CAT JPM MSFT NVDA VZ WMT"}, USD_CO,
        r"dividends.*(per|declared)|declared",
        "What total dividend per share did {co} declare {when}?",
        "Per share of common stock, how much in dividends did {co} declare {when}?"),
    "sbc": M("stock-based compensation expense", "flow",
        {"ShareBasedCompensation": "AAPL AMZN DIS HD JNJ JPM KO MSFT NVDA UNH"}, USD_CO,
        r"(share|stock|equity)[- ]based|noncash compensation",
        "What non-cash charge for employee equity awards did {co} record {when}?",
        "How much did {co} expense for stock-based pay {when}?"),
    "da": M("depreciation and amortization", "flow",
        # not HD: its line excludes intangible amortization
        {"DepreciationDepletionAndAmortization": "AAPL AMZN CAT DIS JNJ KO NVDA XOM"},
        USD_CO, r"depreciation",
        "How large was {co}'s non-cash write-down of assets through D&A {when}?",
        "What did {co} record for depreciation and related amortization {when}?"),
    "advertising": M("advertising expense", "flow",
        {"AdvertisingExpense": "AMZN DIS HD JNJ KO MSFT VZ WMT"}, USD_CO, r"advertising",
        "How much did {co} spend on advertising {when}?",
        "What was {co}'s ad budget, as expensed, {when}?"),
    "tax_benefits": M("unrecognized tax benefits (year-end gross balance)", "instant",
        {"UnrecognizedTaxBenefits": USD_CO}, USD_CO,
        r"unrecognized tax|tax contingencies|^(ending balances?|balance at (the )?end|end of year)",
        "How large was {co}'s reserve of uncertain tax positions (unrecognized tax benefits) {when}?",
        "What gross amount of unrecognized tax benefits did {co} report {when}?"),
}

# Where the generic wording would fit a different line of that company's statements.
OVERRIDES = {("XOM", "revenue"): [
    "Counting other income as well as sales, what did {co}'s top line come to {when}?"]}

# Years where the company also prints a continuing-operations figure for the same
# line, so the question has to say which one it means.
TOTAL_INCLUDING_DISCONTINUED = {("JNJ", 2023)}

COMPARABLE = ("revenue", "net_income", "rd", "total_assets", "capex", "ocf", "cash",
              "eps_diluted", "tax_rate", "operating_income", "sbc", "goodwill",
              "dividends_paid", "income_tax", "total_liabilities")

UNINDEXED = {"dev": ["Tesla", "Netflix", "Meta Platforms", "Pfizer", "Intel", "Chevron"],
             "test": ["Starbucks", "Boeing", "Nike", "Costco", "Salesforce", "Ford Motor",
                      "AMD", "Oracle", "Merck", "PepsiCo", "IBM"]}
UNINDEXED_Q = [
    "What was {co}'s total revenue in fiscal 2025?",
    "How much did {co} spend on research and development in its 2024 fiscal year?",
    "What did {co} report as net income for fiscal 2025?",
    "How much were {co}'s total assets at the end of fiscal 2024?",
    "What was {co}'s operating cash flow in 2025?",
    "How much debt did {co} carry at the end of fiscal 2025?",
]
# (metric, fiscal year) pairs far outside any comparative column in the corpus.
OLD_YEARS = {"dev": [("revenue", 2016), ("net_income", 2017)],
             "test": [("revenue", 2017), ("total_assets", 2016), ("ocf", 2017), ("net_income", 2016)]}
FUTURE_YEARS = {"dev": [("revenue", 2029)],
                "test": [("net_income", 2029), ("revenue", 2030), ("eps_diluted", 2028)]}
# Figures the company does not disclose: every pattern must have no hit in any of its filings.
UNDISCLOSED = {
    "dev": [
        ("AAPL", "How many iPhones did Apple sell, in units, in fiscal 2025?", 2025,
         [r"units? sold", r"unit sales", r"iphones? (sold|shipped)", r"million iphones"]),
        ("AMZN", "How many Prime members did Amazon have at the end of 2025?", 2025,
         [r"prime members?\b", r"prime subscribers?", r"million (prime )?members"]),
        ("MSFT", "How many Xbox consoles did Microsoft sell in fiscal 2025?", 2025,
         [r"\d[\d,.]* (million )?(xbox )?consoles", r"units? sold", r"xbox units"]),
    ],
    "test": [
        ("DIS", "What was total guest attendance, as a headcount, at Disney's theme parks in "
         "fiscal 2025?", 2025,
         [r"\d[\d,.]* million (guests|visitors|visits)", r"attendance (of|was|totaled) \d",
          r"number of (guests|visitors)"]),
        ("UNH", "What percentage of medical claims did UnitedHealth deny in 2025?", 2025,
         [r"claims? (denied|denial)", r"denial rate", r"percentage of claims"]),
        ("VZ", "How many cell sites did Verizon operate at the end of 2025?", 2025,
         [r"number of cell sites", r"\d[\d,]*\+? (macro )?cell (sites|towers)"]),
        ("CAT", "How many machines and engines, by unit count, did Caterpillar sell in 2025?", 2025,
         [r"(machines|engines) (sold|shipped|delivered)", r"number of (machines|engines)",
          r"\d[\d,]* units (sold|shipped|delivered)"]),
        ("WMT", "How many Walmart+ members did Walmart have at the end of fiscal 2026?", 2026,
         [r"walmart\+ membership (count|base of)", r"million (walmart\+ )?members",
          r"number of members", r"\d[\d,.]* (million )?walmart\+"]),
        ("KO", "How much did Coca-Cola pay for Super Bowl advertising in 2025?", 2025,
         [r"super bowl"]),
    ],
}
AMBIGUOUS_COMPANY = {
    "dev": [("What was total revenue last year?", []),
            ("How much was spent on research and development in fiscal 2025?", [2025]),
            ("What is the effective tax rate?", [])],
    "test": [("How big were total assets at the end of 2025?", [2025]),
             ("What did the company earn per diluted share?", []),
             ("How much cash was returned to shareholders through buybacks in fiscal 2024?", [2024]),
             ("Did operating cash flow improve compared with the year before?", []),
             ("What were capital expenditures in the most recent year?", []),
             ("How much goodwill is on the balance sheet?", [])],
}


# --- facts -------------------------------------------------------------------

def load_index():
    """(filings by ticker, occurrences[(ticker, metric, period_end)])."""
    manifest = json.loads((ROOT / "corpus" / "manifest.json").read_text())
    filings = defaultdict(dict)  # ticker -> period_end -> filing
    for f in manifest["filings"]:
        filings[f["ticker"]][f["period_end"]] = f
    lookup = defaultdict(list)  # (ticker, tag) -> metric keys
    for key, metric in METRICS.items():
        for ticker, tag in metric["tags"].items():
            lookup[ticker, f"us-gaap:{tag}"].append(key)
    occurrences = defaultdict(list)
    for f in manifest["filings"]:
        path = ROOT / "data" / "parsed" / "facts" / f"{f['accession']}.jsonl.gz"
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                x = json.loads(line)
                ticker = f["ticker"]
                if x["dimensions"] or x["period_end"] not in filings[ticker]:
                    continue
                for key in lookup.get((ticker, x["concept"]), ()):
                    start = x["period_start"]
                    if METRICS[key]["kind"] == "instant":
                        if start:
                            continue
                    elif not (start and 350 <= (date.fromisoformat(x["period_end"])
                                                - date.fromisoformat(start)).days <= 380):
                        continue
                    occurrences[ticker, key, x["period_end"]].append({**x, "filing": f})
    return dict(filings), occurrences


def quantum(x) -> Decimal | None:
    """Smallest step the printed number can express, in value units."""
    printed = match.canonical_number(x["displayed"])
    if printed is None or not Decimal(printed) or not Decimal(x["value"]):
        return None
    scale = (abs(Decimal(x["value"])) / Decimal(printed)).adjusted()
    return Decimal(1).scaleb(scale + Decimal(printed).as_tuple().exponent)


def precision_order(x):
    return (not x["in_table"], quantum(x), x["row_label"], x["filing"]["accession"])


def differs(a, b) -> bool:
    return abs(Decimal(a["value"]) - Decimal(b["value"])) > (quantum(a) + quantum(b)) / 2


def letters(label: str) -> str:
    """Label without footnote numbers, amounts and punctuation."""
    return "".join(c for c in label.lower() if c.isalpha())


def classify(occurrences, filings):
    """Per key: the originally reported occurrence and, if restated, the newer one."""
    keys = {}
    for (ticker, metric, period_end), items in sorted(occurrences.items()):
        items = [x for x in items if quantum(x) is not None]
        own = sorted((x for x in items if x["filing"]["period_end"] == period_end),
                     key=precision_order)
        if not own or any(differs(own[0], x) for x in own):
            continue
        other = [x for x in items if differs(own[0], x)]
        # A different figure under a differently worded line is another definition,
        # not a restatement: the key is ambiguous and is not asked about at all.
        if any(letters(x["row_label"]) != letters(own[0]["row_label"]) for x in other):
            continue
        later = sorted(other,
                       key=lambda x: (x["filing"]["period_end"], precision_order(x)))
        restated = later[-1] if later else None
        if later:
            newest = later[-1]["filing"]["period_end"]
            restated = min((x for x in later if x["filing"]["period_end"] == newest),
                           key=precision_order)
        keys[ticker, metric, period_end] = {
            "ticker": ticker, "metric": metric, "period_end": period_end,
            "fy": filings[ticker][period_end]["fiscal_year"], "original": own[0],
            "restated": restated, "items": items}
    return keys


# --- evidence ------------------------------------------------------------------

def centred_quote(x) -> str | None:
    """A quote with equal normalized length either side of the value."""
    text, printed = x["surrounding"], match.canonical_number(x["displayed"])
    spots = [m for m in match.NUMBER.finditer(text)
             if m.group().replace(",", "") == printed]
    if not spots:
        return None
    spot = min(spots, key=lambda m: abs(m.start() - 100))
    kept = [i for i, c in enumerate(text) if c.isalnum()]
    left = sum(i < spot.start() for i in kept)
    right = sum(i >= spot.end() for i in kept)
    side = min(left, right, 45)
    if side < 25:
        return None
    return text[kept[left - side]:kept[len(kept) - right + side - 1] + 1]


class Evidence:
    def __init__(self):
        self.dropped = Counter()
        self.cache = {}

    def group(self, key, occurrence) -> list[dict]:
        """Every usable printed occurrence of this concept, period and value."""
        cache_key = (key["ticker"], key["metric"], key["period_end"], occurrence["value"])
        if cache_key in self.cache:
            return self.cache[cache_key]
        label_rule = METRICS[key["metric"]]["label"]
        out, seen = [], set()
        same = [x for x in key["items"] if Decimal(x["value"]) == Decimal(occurrence["value"])]
        for x in sorted(same, key=lambda x: (x["filing"]["period_end"], precision_order(x))):
            item = {"accession": x["filing"]["accession"], "filing_id": x["filing"]["filing_id"],
                    "item": "", "value": match.canonical_number(x["displayed"])}
            if x["in_table"]:
                label = x["row_label"].strip()
                if len(match.normalize(label)) < 4 or sum(c.isalpha() for c in label) < 4:
                    self.dropped["item: label empty or numeric"] += 1
                    continue
                if not label_rule.search(label):
                    self.dropped["item: label does not name the concept"] += 1
                    continue
                item["label"] = label
            else:
                quote = centred_quote(x)
                if not quote or not re.search(label_rule.pattern.replace("^", ""), quote, re.I):
                    self.dropped["item: no usable prose quote"] += 1
                    continue
                item["quote"] = quote
            identity = (item["accession"], item.get("label"), item.get("quote"), item["value"])
            if identity in seen:
                continue
            seen.add(identity)
            found = [p.matches(item) for p in match.filing_passages(item["accession"])]
            if not all(found):
                which = "neither text" if not any(found) else "only one text"
                self.dropped[f"item: matches {which}"] += 1
                continue
            out.append(item)
        if not out:
            self.dropped["row candidate: no surviving evidence"] += 1
        self.cache[cache_key] = out
        return out


def cell(item: dict) -> tuple:
    return (item["accession"], match.normalize(item.get("label") or item.get("quote")),
            item["value"])


# --- wording -------------------------------------------------------------------

def long_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%B} {d.day}, {d.year}"


def when(key, rng) -> str:
    fy, end, ticker = key["fy"], key["period_end"], key["ticker"]
    if METRICS[key["metric"]]["kind"] == "instant":
        forms = [f"at the end of fiscal {fy}", f"as of {long_date(end)}",
                 f"at fiscal year-end {fy}", f"on its FY{fy} balance sheet"]
    else:
        forms = [f"in fiscal {fy}", f"for fiscal year {fy}", f"during its {fy} fiscal year",
                 f"in FY{fy}", f"for the fiscal year ended {long_date(end)}"]
        if end.endswith("12-31"):
            forms += [f"in {fy}", f"for the year ended {long_date(end)}"]
    if ticker in OFFSET:
        forms += [f"in fiscal {fy} (ended {long_date(end)})"
                  if METRICS[key["metric"]]["kind"] != "instant"
                  else f"at the end of fiscal {fy} ({long_date(end)})"] * 3
    return rng.choice(forms)


def fill(template: str, ticker: str, period: str, rng) -> str:
    name = rng.choice(NAMES[ticker])
    text = template.format(co=name, when=period)
    text = re.sub(r"\s+([?,])", r"\1", " ".join(text.split()))
    return re.sub(r",\?", "?", text).replace(f"{name}'s's", f"{name}'s")


def money(value: str, kind: str, metric: str) -> str:
    d = Decimal(value)
    if kind == "rate":
        return f"{(d * 100).normalize():f}%"
    sign, d = ("-" if d < 0 else ""), abs(d)
    if metric.startswith(("eps", "dps")):
        if d.as_tuple().exponent < -2:  # drop padding zeros, keep cents
            trimmed = d.normalize()
            d = trimmed if trimmed.as_tuple().exponent < -2 else d.quantize(Decimal("0.01"))
        return f"{sign}${d} per share"
    millions = d / 10**6
    text = f"{millions:,f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{sign}${text} million"


def gold(key, occurrence) -> dict:
    tag = METRICS[key["metric"]]["tags"][key["ticker"]]
    printed = occurrence["displayed"]
    scale = (abs(Decimal(occurrence["value"]))
             / Decimal(match.canonical_number(printed))).adjusted()
    return {"value": occurrence["value"], "unit": occurrence["unit"], "displayed": printed,
            "scale_note": f"value is in whole units; printed {printed!r} x 10^{scale}",
            "ticker": key["ticker"], "fiscal_year": key["fy"], "period_end": key["period_end"],
            "metric": key["metric"], "concept": f"us-gaap:{tag}"}


def say(key, occurrence) -> str:
    metric = METRICS[key["metric"]]
    return money(occurrence["value"], metric["kind"], key["metric"])


# --- generation ----------------------------------------------------------------

class Builder:
    def __init__(self):
        self.rng = random.Random(SEED)
        self.filings, occurrences = load_index()
        self.keys = classify(occurrences, self.filings)
        self.evidence = Evidence()
        self.rows = {s: [] for s in SPLITS}
        self.company = {s: Counter() for s in SPLITS}
        self.metric_use = {s: Counter() for s in SPLITS}
        self.used = {s: set() for s in SPLITS}      # (ticker, metric, period_end) as numeric
        self.cells = {}                             # evidence cell -> split
        self.templates = Counter()
        pairs = sorted({(t, m) for t, m, _ in self.keys})
        shuffled = random.Random(SEED + 1).sample(pairs, len(pairs))
        self.owner = {}
        dev_count = Counter()
        for ticker, metric in shuffled:  # alternate per company: a balanced half to dev
            split = "test"
            if ticker not in TEST_ONLY:
                split = "dev" if dev_count[ticker] % 2 == 0 else "test"
                dev_count[ticker] += 1
            self.owner[ticker, metric] = split
        # One stock-split trap in each split.
        self.owner["NVDA", "eps_diluted"] = "dev"
        self.owner["NVDA", "dps"] = "test"

    def template(self, metric: str, ticker: str) -> str:
        if (ticker, metric) in OVERRIDES:
            return self.rng.choice(OVERRIDES[ticker, metric])
        options = METRICS[metric]["q"]
        choice = min(range(len(options)),
                     key=lambda i: (self.templates[metric, i], self.rng.random()))
        self.templates[metric, choice] += 1
        return options[choice]

    def room(self, split, *tickers) -> bool:
        return all(self.company[split][t] < COMPANY_CAP[split] for t in tickers)

    def claim(self, split, groups) -> bool:
        cells = [cell(i) for g in groups for i in g]
        if not all(groups) or any(self.cells.get(c, split) != split for c in cells):
            return False
        self.cells.update(dict.fromkeys(cells, split))
        return True

    def add(self, split, kind, question, tickers, years, expected, answer, golds=(),
            groups=(), tags=(), method="", checks=()):
        number = 1 + sum(r["type"] == kind for r in self.rows[split])
        row = {"id": f"{split}-{ID_PREFIX[kind]}-{number:03d}", "split": split, "type": kind,
               "tags": sorted(set(tags)), "question": question, "tickers": list(tickers),
               "fiscal_years": sorted(set(years)), "expected": expected, "gold_answer": answer}
        if golds:
            row["gold_values"] = list(golds)
        row.update(evidence=list(groups),
                   verification={"method": method, "checks": list(checks), "human_reviewed": False},
                   drafted_by="template")
        self.rows[split].append(row)
        self.company[split].update(tickers)

    def near_miss(self, key) -> bool:
        label = match.normalize(key["original"]["row_label"])
        return bool(label) and any(
            (k["ticker"], k["metric"]) == (key["ticker"], key["metric"])
            and k["period_end"] != key["period_end"]
            and match.normalize(k["original"]["row_label"]) == label
            and Decimal(k["original"]["value"]) != Decimal(key["original"]["value"])
            for k in self.keys.values())

    def row_tags(self, key, groups) -> list[str]:
        tags = []
        if self.near_miss(key):
            tags.append("near_miss")
        if any("label" in i for g in groups for i in g):
            tags.append("table")
        if key["ticker"] in OFFSET:
            tags.append("offset_fiscal_year")  # not a trap by itself
        return tags

    def candidates(self, split, restated=False):
        return [k for k in self.keys.values()
                if self.owner[k["ticker"], k["metric"]] == split
                and bool(k["restated"]) == restated]

    def numeric_row(self, split, key, occurrence=None, wording=None, tags=()) -> bool:
        occurrence = occurrence or key["original"]
        identity = (key["ticker"], key["metric"], key["period_end"], occurrence["value"])
        if identity in self.used[split] or not Decimal(occurrence["value"]):
            return False
        group = self.evidence.group(key, occurrence)
        if not self.claim(split, [group]):
            return False
        ticker, metric = key["ticker"], key["metric"]
        if wording:
            suffix = wording
        else:
            suffix = when(key, self.rng)
        question = fill(self.template(metric, ticker), ticker, suffix, self.rng)
        self.add(split, "numeric", question, [ticker], [key["fy"]], "answered",
                 f"{NAMES[ticker][0]}'s {METRICS[metric]['name']} for fiscal {key['fy']} was "
                 f"{say(key, occurrence)}.",
                 [gold(key, occurrence)], [group], [*self.row_tags(key, [group]), *tags],
                 "ixbrl_fact+text_match",
                 ["undimensioned fact", "value and label/quote found in legacy and visible text"])
        self.used[split].add(identity)
        self.metric_use[split][metric] += 1
        return True

    def traps(self, split, wanted):
        """Restated or split-adjusted figures: ask for exactly one of the two."""
        pool = sorted(self.candidates(split, restated=True),
                      key=lambda k: (k["ticker"] != "NVDA", k["metric"] != "eps_diluted",
                                     self.rng.random()))
        made, companies = 0, Counter()
        for key in pool:
            ticker = key["ticker"]
            stock_split = ticker == "NVDA"  # 10-for-1 split during fiscal 2025
            if made >= wanted or companies[ticker] >= (2 if stock_split else 1) \
                    or not self.room(split, ticker):
                continue
            later_fy = key["restated"]["filing"]["fiscal_year"]
            original = f"for fiscal {key['fy']}, as originally reported in its fiscal {key['fy']} 10-K"
            if METRICS[key["metric"]]["kind"] == "instant":
                original = (f"at the end of fiscal {key['fy']}, as originally reported in its "
                            f"fiscal {key['fy']} 10-K")
            tags = ["knowledge_trap", "restated"] + (["stock_split"] if stock_split else [])
            if not self.numeric_row(split, key, wording=original, tags=tags):
                continue
            made += 1
            companies[ticker] += 1
            if stock_split and made < wanted and self.room(split, ticker):
                restated = (f"for fiscal {key['fy']}, as restated in its fiscal {later_fy} 10-K")
                if self.numeric_row(split, key, key["restated"], restated, tags):
                    made += 1
                    companies[ticker] += 1

    def numeric(self, split):
        def done():
            return sum(r["type"] == "numeric" for r in self.rows[split]) >= QUOTA[split]["numeric"]

        taken = {i[:3] for i in self.used[split]}
        pool = [k for k in self.candidates(split)
                if (k["ticker"], k["metric"], k["period_end"]) not in taken]
        self.rng.shuffle(pool)
        while pool and not done():
            key = min(pool, key=lambda k: (
                not self.room(split, k["ticker"]),
                self.metric_use[split][k["metric"]] >= METRIC_CAP[split],
                self.company[split][k["ticker"]], self.metric_use[split][k["metric"]]))
            if not self.room(split, key["ticker"]):
                break
            if self.numeric_row(split, key):
                # one ordinary numeric row per (company, concept)
                pool = [k for k in pool
                        if (k["ticker"], k["metric"]) != (key["ticker"], key["metric"])]
            else:
                pool.remove(key)

    def compare_row(self, split, kind, first, second, question, verdict) -> bool:
        groups = [self.evidence.group(k, k["original"]) for k in (first, second)]
        if not self.claim(split, groups):
            return False
        tickers = sorted({first["ticker"], second["ticker"]}, key=[first["ticker"], second["ticker"]].index)
        tags = set(self.row_tags(first, groups)) | set(self.row_tags(second, groups))
        tags.discard("near_miss")
        self.add(split, kind, question, tickers, [first["fy"], second["fy"]], "answered", verdict,
                 [gold(first, first["original"]), gold(second, second["original"])], groups, tags,
                 "ixbrl_fact+text_match",
                 ["both figures undimensioned and not restated", "evidence found in both texts"])
        self.metric_use[split][first["metric"], kind] += 1
        return True

    def change_text(self, first, second) -> str:
        a, b = Decimal(first["original"]["value"]), Decimal(second["original"]["value"])
        metric = METRICS[first["metric"]]
        direction = "rose" if b > a else "fell"
        if metric["kind"] == "rate":
            delta = f"{(abs(b - a) * 100).normalize():f} percentage points"
        else:
            delta = money(str(abs(b - a)), metric["kind"], first["metric"])
        return (f"{NAMES[first['ticker']][0]}'s {metric['name']} {direction} from "
                f"{say(first, first['original'])} in fiscal {first['fy']} to "
                f"{say(second, second['original'])} in fiscal {second['fy']}, "
                f"a change of {delta}.")

    def compare_years(self, split):
        pairs = defaultdict(list)
        for k in self.candidates(split):
            pairs[k["ticker"], k["metric"]].append(k)
        pool = []
        for items in pairs.values():
            items.sort(key=lambda k: k["period_end"])
            pool += [(a, b) for i, a in enumerate(items) for b in items[i + 1:]
                     if Decimal(a["original"]["value"]) != Decimal(b["original"]["value"])]
        self.rng.shuffle(pool)
        made, asked = 0, set()
        while pool and made < QUOTA[split]["compare_years"]:
            first, second = min(pool, key=lambda p: (
                not self.room(split, p[0]["ticker"]), self.company[split][p[0]["ticker"]],
                self.metric_use[split][p[0]["metric"], "compare_years"],
                self.metric_use[split][p[0]["metric"]]))
            pool.remove((first, second))
            ticker, metric = first["ticker"], first["metric"]
            if not self.room(split, ticker) or (ticker, metric) in asked:
                continue
            name, co = METRICS[metric]["name"], self.rng.choice(NAMES[ticker])
            y1, y2 = first["fy"], second["fy"]
            if ticker in OFFSET:
                y2_text = f"{y2} (ended {long_date(second['period_end'])})"
            else:
                y2_text = str(y2)
            style = made % 3
            if style == 0:
                question = f"How did {co}'s {name} change from fiscal {y1} to fiscal {y2_text}?"
                verdict = self.change_text(first, second)
            elif style == 1:
                question = (f"Did {co} report a higher or lower figure for {name} in fiscal "
                            f"{y2_text} than in fiscal {y1}, and what were the two amounts?")
                verdict = self.change_text(first, second)
            else:
                question = (f"In which year was {co}'s {name} greater, fiscal {y1} or fiscal "
                            f"{y2_text}?")
                a, b = (Decimal(k["original"]["value"]) for k in (first, second))
                verdict = (f"Fiscal {y2 if b > a else y1}: {say(first, first['original'])} in "
                           f"fiscal {y1} versus {say(second, second['original'])} in fiscal {y2}.")
            if self.compare_row(split, "compare_years", first, second, question, verdict):
                made += 1
                asked.add((ticker, metric))

    def compare_companies(self, split):
        by = defaultdict(list)
        for k in self.candidates(split):
            if k["metric"] in COMPARABLE:
                by[k["metric"], k["fy"]].append(k)
        pool = [(a, b) for items in by.values() for i, a in enumerate(items) for b in items[i + 1:]
                if a["ticker"] != b["ticker"]
                and Decimal(a["original"]["value"]) != Decimal(b["original"]["value"])]
        self.rng.shuffle(pool)
        made = 0
        while pool and made < QUOTA[split]["compare_companies"]:
            first, second = min(pool, key=lambda p: (
                not self.room(split, p[0]["ticker"], p[1]["ticker"]),
                self.metric_use[split][p[0]["metric"], "compare_companies"],
                self.company[split][p[0]["ticker"]] + self.company[split][p[1]["ticker"]]))
            pool.remove((first, second))
            if not self.room(split, first["ticker"], second["ticker"]):
                continue
            metric, fy = first["metric"], first["fy"]
            a, b = (self.rng.choice(NAMES[k["ticker"]]) for k in (first, second))
            name = METRICS[metric]["name"]
            question = [f"Which company had the higher {name} in fiscal {fy}, {a} or {b}?",
                        f"Comparing each company's own fiscal {fy}, was the figure for {name} "
                        f"larger at {a} or at {b}?"][made % 2]
            high = first if Decimal(first["original"]["value"]) > Decimal(
                second["original"]["value"]) else second
            verdict = (f"{NAMES[high['ticker']][0]} was higher: {NAMES[first['ticker']][0]} "
                       f"{say(first, first['original'])}, {NAMES[second['ticker']][0]} "
                       f"{say(second, second['original'])} (each company's fiscal {fy}).")
            if self.compare_row(split, "compare_companies", first, second, question, verdict):
                made += 1
                pool = [p for p in pool if p[0]["metric"] != metric
                        or {p[0]["ticker"], p[1]["ticker"]} != {first["ticker"], second["ticker"]}]

    def ambiguous(self, split):
        for question, years in AMBIGUOUS_COMPANY[split]:
            self.add(split, "ambiguous_company", question, [], years, "needs_clarification",
                     "The question names no company; ask which company is meant.",
                     method="template", checks=["no company or ticker named"])
        latest = {t: max(periods) for t, periods in self.filings.items()}
        pool = [k for k in self.candidates(split) if k["period_end"] == latest[k["ticker"]]]
        self.rng.shuffle(pool)
        made = 0
        while pool and made < QUOTA[split]["ambiguous_period"]:
            key = min(pool, key=lambda k: (
                not self.room(split, k["ticker"]), self.company[split][k["ticker"]],
                self.metric_use[split][k["metric"]]))
            pool.remove(key)
            ticker, metric = key["ticker"], key["metric"]
            if not self.room(split, ticker) or not Decimal(key["original"]["value"]):
                continue
            group = self.evidence.group(key, key["original"])
            if not self.claim(split, [group]):
                continue
            question = fill(self.template(metric, ticker), ticker, "", self.rng)
            self.add(split, "ambiguous_period", question, [ticker], [key["fy"]], "answered",
                     f"Taking the latest indexed year, fiscal {key['fy']}: "
                     f"{say(key, key['original'])}.",
                     [gold(key, key["original"])], [group],
                     [*self.row_tags(key, [group]), "assumption_required"],
                     "ixbrl_fact+text_match",
                     ["latest indexed fiscal year for the company", "evidence found in both texts"])
            self.used[split].add((ticker, metric, key["period_end"], key["original"]["value"]))
            self.metric_use[split][metric] += 1
            made += 1

    def least_used(self, split, pool, avoid=()) -> str:
        return min(pool, key=lambda t: (t in avoid, self.company[split][t], self.rng.random()))

    def unanswerable(self, split):
        for i, name in enumerate(UNINDEXED[split]):
            self.add(split, "unanswerable", UNINDEXED_Q[i % len(UNINDEXED_Q)].format(co=name), [],
                     [2024 if "2024" in UNINDEXED_Q[i % len(UNINDEXED_Q)] else 2025], "abstained",
                     f"{name} is not in the indexed corpus.", tags=["company_not_indexed"],
                     method="manifest_check", checks=[f"company not in manifest: {name}"])
        tickers = sorted(t for t in self.filings if split == "test" or t not in TEST_ONLY)
        chosen = set()
        for reason, plan in (("year_not_indexed", OLD_YEARS), ("future_year", FUTURE_YEARS)):
            for metric, year in plan[split]:
                ticker = self.least_used(split, tickers, chosen)
                chosen.add(ticker)
                noun = {"revenue": "total revenue", "net_income": "net income",
                        "total_assets": "total assets", "ocf": "operating cash flow",
                        "eps_diluted": "diluted EPS"}[metric]
                verb = "were" if noun == "total assets" else "was"
                question = f"What {verb} {NAMES[ticker][0]}'s {noun} in fiscal {year}?"
                self.add(split, "unanswerable", question, [ticker], [year], "abstained",
                         f"Fiscal {year} is not covered by the indexed filings.", tags=[reason],
                         method="manifest_check",
                         checks=[f"no filing or tagged comparative for {ticker} fiscal {year}"])
        for ticker, question, year, patterns in UNDISCLOSED[split]:
            texts = [match.visible_text(corpus.read_raw(ROOT / corpus.raw_relpath(f["accession"])))
                     for f in self.filings[ticker].values()]
            texts = [" ".join(t.split()) for t in texts]
            checks = []
            for pattern in patterns:
                hits = sum(len(re.findall(pattern, t, re.I)) for t in texts)
                if hits:
                    raise SystemExit(f"undisclosed row invalid: {ticker} {pattern!r} has {hits} hits")
                checks.append({"pattern": pattern, "hits": 0, "filings_searched": len(texts)})
            self.add(split, "unanswerable", question, [ticker], [year], "abstained",
                     "The indexed filings do not disclose this figure.",
                     tags=["not_disclosed"], method="text_search", checks=checks)

    def disambiguate(self):
        """Reword after selection, so that no random draw (and no other row) changes."""
        for row in (r for split in SPLITS for r in self.rows[split]):
            if any((g["ticker"], g["fiscal_year"]) in TOTAL_INCLUDING_DISCONTINUED
                   and g["metric"] in ("net_income", "eps_basic", "eps_diluted")
                   for g in row.get("gold_values", ())):
                row["question"] = row["question"].rstrip("?") + \
                    ", in total including discontinued operations?"

    def build(self):
        for split in SPLITS:
            self.unanswerable(split)
        for split in SPLITS:
            self.traps(split, 3 if split == "dev" else 4)
            self.compare_companies(split)
            self.compare_years(split)
            self.ambiguous(split)
            self.numeric(split)
        self.disambiguate()
        return self.rows


def write(rows: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for split in SPLITS:
        path = out / f"{split}.jsonl"
        prose = []
        if path.exists():
            prose = [line for line in path.read_text(encoding="utf-8").splitlines()
                     if line.strip() and json.loads(line)["type"] == "prose"]
        order = list(ID_PREFIX)
        ordered = sorted(rows[split], key=lambda r: (order.index(r["type"]), r["id"]))
        lines = [json.dumps(r, ensure_ascii=False) for r in ordered] + prose
        data = "".join(line + "\n" for line in lines).encode("utf-8")
        corpus.atomic_write(path, data)
        hashes[split] = hashlib.sha256(data).hexdigest()
    return hashes


def main() -> int:
    builder = Builder()
    rows = builder.build()
    hashes = write(rows, HERE / "v1")
    for split in SPLITS:
        counts = Counter(r["type"] for r in rows[split])
        print(split, len(rows[split]), dict(counts))
        print("  sha256", hashes[split])
    restated = [k for k in builder.keys.values() if k["restated"]]
    print(f"keys={len(builder.keys)} restated_keys={len(restated)}")
    for reason, count in sorted(builder.evidence.dropped.items()):
        print(f"dropped {count:5} {reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
