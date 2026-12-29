"""Deterministic scoring of the answer runs.

    python -m eval.bench.score_answers --split dev [--dir DIR] [--judge-model NAME]

Numbers, abstention, citations, errors, latency and tokens are scored here. Prose
correctness and faithfulness come from judge.py's cached verdicts and are shown
as "not judged" when there are none. The scorer never calls a model.

Refusals in the baseline's free text are detected by wording, where the wording
is about the sources or the answerer. An answer is a refusal when such a phrase
either opens it (its first sentence asserts no
figure of its own) or is there with no amount, percentage or scaled figure
asserted anywhere else, and in both cases none of the row's gold values is given.
So "not in the sources", followed by other figures the passages happen to hold,
is a refusal, which favours the baseline on unanswerable rows. The rule was
settled after reading the baseline's answers to four dev questions. It does not
read the row's expected outcome, but it does use the row's gold values; check the
printed list.

Headline accuracy leaves out every prose row, for both systems, while any answered
prose row still lacks a verdict.

Known limits: a figure is tied to a year or company only by nearby wording, so an
answer that lists many figures can still be counted correct (`many_values` flags
it); direction and winner are only read from simple comparative wording.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
import sys
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from eval.bench import metrics, run_answers, run_retrieval  # noqa: E402
from secrag import config, grounding, scope as scope_mod, store  # noqa: E402

DEFAULT_JUDGE = "gemini-2.5-flash"
COMPARISONS = ("compare_years", "compare_companies")


@dataclass(frozen=True)
class Rules:
    """How answers are scored. v1 and v2 keep the rules they were published with."""
    min_digits: int = 3          # digits a rounded figure needs: $1.35 billion for $1,354 million
    period_dates: bool = False   # read "as of January 28, 2024" as the filer's fiscal 2023


PUBLISHED = Rules()
V3 = Rules(min_digits=2, period_dates=True)  # fixes mistakes found by re-reading the v2 answers


def plain(text: str) -> str:
    """Without Markdown marks, which would separate a number from its unit."""
    return re.sub(r"\*+|__|`|^#+\s*", "", text or "", flags=re.M)


# --- numbers ---

def amounts(text: str) -> list:
    """Parsed figures, with a unit declared in the text ("in millions") applied."""
    text = plain(text)
    declared = grounding._DECL_RE.search(text)
    nums = grounding.parse_numbers(text)
    if declared:
        scale = grounding._SCALES[declared.group(1).lower().rstrip("s")]
        for n in nums:
            if n.scale is None and not (n.percent or n.bps) and n.places == 0:
                n.scale = scale
    return nums


def _in_gold_terms(n, unit: str) -> tuple[Decimal, Decimal] | None:
    """(value, printed step) of a figure in the gold value's unit, if comparable."""
    step = Decimal(1).scaleb(-n.places)
    if unit == "pure":  # a rate: 17.7% and 0.177 are the same
        if n.percent:
            return n.value / 100, step / 100
        if not (n.money or n.scale or n.bps) and n.value < Decimal("1.5") and n.places:
            return n.value, step
        return None
    if n.percent or n.bps:
        return None
    scale = n.scale or Decimal(1)
    return n.value * scale, step * scale


def _equals(n, value: Decimal, unit: str, min_digits: int = 3) -> bool:
    """At the printed precision, or a correct rounding to `min_digits`+ significant digits."""
    got = _in_gold_terms(n, unit)
    if got is None:
        return False
    number, step = got
    target = abs(value)
    if number == target:
        return True
    digits = len(str(n.value).replace(".", "").lstrip("0"))
    return digits >= min_digits and (target / step).quantize(Decimal(1), ROUND_HALF_UP) * step == number


def _company_of(text: str, n) -> str | None:
    """The company a figure is attached to: "$X at Walmart", else the last named."""
    found = scope_mod.find_corpus_companies(text, brands=False)
    spans = sorted((s, e, t) for t, places in found.items() for s, e in places)
    after = re.match(r"\s*(?:at|for)\s+", text[n.end:])
    if after:
        for start, _, ticker in spans:
            if start == n.end + after.end():
                return ticker
    before = [t for start, _, t in spans if start < n.start]
    return before[-1] if before else None


def check_value(answer: str, gold: dict, rules: Rules = PUBLISHED) -> str:
    """"ok", or why this gold value does not count as given."""
    text = plain(answer)
    if rules.period_dates and gold.get("period_end"):
        filer = SimpleNamespace(meta={"period_end": gold["period_end"], "fiscal_year": gold["fiscal_year"]})
        text = grounding._relabel_dates(text, [filer])
    nums = amounts(text)
    value, unit = Decimal(gold["value"]), gold.get("unit", "USD")
    hits = [n for n in nums if _equals(n, value, unit, rules.min_digits)]
    if not hits:
        shifted = any(_equals(n, value.scaleb(shift), unit)
                      for n in nums for shift in (-9, -6, -3, 3, 6, 9))
        return "wrong_scale" if shifted and unit != "pure" else "missing"
    if value < 0 and not (any(n.negative for n in hits) or re.search(
            r"\b(used|outflows?|negative|spent|paid out)\b", text, re.I)):
        return "sign_missing"
    bound = {n.start: year for n, year in zip(nums, grounding.bound_years(text, nums))}
    hits = [n for n in hits if bound[n.start] in (None, gold["fiscal_year"])]
    if not hits:
        return "tied_to_wrong_year"
    # An answer that names years, none of them this value's, is about another year.
    named = {int(y) for y in re.findall(r"(?<![\d,.$])(?:FY\s?)?(20\d\d)(?!\d|[,.]\d)", text)}
    ends = {int(gold["period_end"][:4])} if gold.get("period_end") else set()
    if named and not named & ({gold["fiscal_year"]} | ends):
        return "tied_to_wrong_year"
    companies = scope_mod.find_corpus_companies(text, brands=False)
    if companies and "respectively" not in text.lower():
        if gold["ticker"] not in companies:
            return "tied_to_wrong_company"
        if len(companies) > 1 and all(_company_of(text, n) not in (None, gold["ticker"])
                                      for n in hits):
            return "tied_to_wrong_company"
    return "ok"


@lru_cache(maxsize=None)
def facts_for(ticker: str, concept: str) -> tuple:
    """(period_end, value) of the undimensioned annual or instant facts."""
    manifest = json.loads(config.MANIFEST_PATH.read_text(encoding="utf-8"))
    out = set()
    for filing in manifest["filings"]:
        path = config.DATA_DIR / "parsed" / "facts" / f"{filing['accession']}.jsonl.gz"
        if filing["ticker"] != ticker or not path.exists():
            continue
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                fact = json.loads(line)
                if fact["concept"] != concept or fact["dimensions"]:
                    continue
                start = fact["period_start"]
                if start and not 350 <= (date.fromisoformat(fact["period_end"])
                                         - date.fromisoformat(start)).days <= 380:
                    continue
                out.add((fact["period_end"], fact["value"]))
    return tuple(sorted(out))


def diagnose(answer: str, gold: dict, facts=facts_for) -> str | None:
    """Did the answer give another period's (or vintage's) value of the same concept?"""
    if not gold.get("concept") or not gold.get("period_end"):
        return None
    nums = amounts(answer)
    value, unit = Decimal(gold["value"]), gold.get("unit", "USD")
    other_vintage = False
    for period_end, fact in facts(gold["ticker"], gold["concept"]):
        fact = Decimal(fact)
        if fact == value or not any(_equals(n, fact, unit) for n in nums):
            continue
        if period_end[:7] != gold["period_end"][:7]:
            return "number_present_wrong_period"
        other_vintage = True
    return "same_period_other_vintage" if other_vintage else None


# --- direction and winner ---

_MORE = re.compile(r"\b(higher|greater|larger|bigger|more)\b", re.I)
_LESS = re.compile(r"\b(lower|smaller|less)\b", re.I)
_ROSE = re.compile(r"\b(increased|increase|rose|grew|climbed)\b", re.I)
_FELL = re.compile(r"\b(decreased|decrease|fell|declined|dropped|shrank)\b", re.I)


def _subject(text: str, mentions) -> tuple[object, bool] | None:
    """(who or which year the first comparative is about, whether it says more)."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
        more, less = _MORE.search(sentence), _LESS.search(sentence)
        word = more or less
        if not word or (more and less):
            continue
        found = mentions(sentence)  # [(position, key)]
        than = sentence.find(" than ", word.end())
        before = [k for at, k in found if at < word.start()]
        between = [k for at, k in found if word.end() <= at < (than if than >= 0 else 10**9)]
        if than >= 0 and between:
            return between[0], bool(more)
        if than >= 0 and before:
            return before[-1], bool(more)
        for group in (before, between):
            if len(set(group)) == 1:
                return group[0], bool(more)
    return None


def direction(row: dict, answer: str) -> bool | None:
    """Whether the answer's direction or winner is right; None when it says neither."""
    golds = row.get("gold_values", [])
    if row["type"] not in COMPARISONS or len(golds) != 2:
        return None
    a, b = golds
    if Decimal(a["value"]) == Decimal(b["value"]):
        return None
    text = re.sub(rf"\b{grounding._MONTH}\s+\d{{1,2}},?\s+\d{{4}}", "", plain(answer))
    if row["type"] == "compare_companies":
        keys = [a["ticker"], b["ticker"]]

        def mentions(s):
            found = scope_mod.find_corpus_companies(s, brands=False)
            return sorted((at, t) for t, spans in found.items() for at, _ in spans if t in keys)
    else:
        keys = [a["fiscal_year"], b["fiscal_year"]]

        def mentions(s):
            return [(m.start(), int(m.group())) for m in re.finditer(r"\b20\d\d\b", s)
                    if int(m.group()) in keys]

    winner = max((a, b), key=lambda g: Decimal(g["value"]))
    truth = winner["ticker"] if row["type"] == "compare_companies" else winner["fiscal_year"]
    if row["type"] == "compare_years" and not (_MORE.search(text) or _LESS.search(text)):
        rose, fell = bool(_ROSE.search(text)), bool(_FELL.search(text))
        if rose == fell:
            return None
        later = max((a, b), key=lambda g: g["fiscal_year"])
        return rose == (later is winner)
    found = _subject(text, mentions)
    if found is None:
        return None
    subject, says_more = found
    claimed = subject if says_more else next(k for k in keys if k != subject)
    return claimed == truth


# --- refusals ---

# A phrase counts only when it is about the sources or the answerer: "unable to" or
# "does not include" alone are ordinary words in a filing.
_WHERE = (r"(sources?|excerpts?|passages?|documents?|context|filings?|10-Ks?"
          r"|(provided|given) (text|information|data))")
_NEGATED = r"(not|n't)\b( \w+ly)?"
_REFUSAL = re.compile("|".join((
    rf"\b{_WHERE}\b[^.!?;]{{0,80}}?\b(do(es)?|did)\s?{_NEGATED} "
    r"(contain|include|provide|disclose|mention|specify|state|report|have|list|give|show)",
    rf"\b(information|data|figures?|details?|answer|this|that|it) (is|are|was|were) {_NEGATED} "
    r"(provided|available|included|disclosed|mentioned|specified|contained|found|stated)",
    rf"{_NEGATED} (provided|included|mentioned|stated|found|contained|specified|disclosed"
    rf"|available) (in|within|by) ((the|these|this) )?((provided|given|retrieved) )?{_WHERE}",
    r"\bI (cannot|can't|could not|couldn't|am unable to|was unable to|do not have|don't have)\b",
    r"\b(cannot|can't) be (determined|answered|found|confirmed)\b",
    r"\bnot possible to (determine|answer|find|confirm)\b",
    r"\bno (information|data|mention|figure)\b[^.!?;]{0,60}?\b(in|within) "
    rf"((the|these) )?((provided|given) )?{_WHERE}",
    r"\binsufficient information\b")), re.I)
_ASKS_COMPANY = re.compile(
    r"(which|what) company|specify (the |a |which )?company|name (the|a|which) company"
    r"|which (one )?(do|did) you mean", re.I)


def refusal(answer: str, golds=()) -> str:
    """"refusal", "hedged" (refuses yet answers), "clarify" or "answer"."""
    text = plain(answer).replace("\u2019", "'").strip()

    def clauses(part):
        return re.split(r"(?<=[.!?;])\s+|\n|\bhowever\b|\bbut\b", part, flags=re.I)

    def asserts(part):
        return any(n.money or n.percent or n.scale
                   for c in clauses(part) if not _REFUSAL.search(c)
                   for n in grounding.parse_numbers(c))

    refuses = bool(_REFUSAL.search(text))
    if _ASKS_COMPANY.search(text) and not asserts(text):
        return "clarify"
    if not refuses:
        return "answer"
    if any(check_value(answer, g) == "ok" for g in golds):
        return "hedged"
    lead = re.split(r"(?<=[.!?])\s+|\n", text)[0]
    opens = bool(_REFUSAL.search(lead)) and not asserts(lead)
    return "refusal" if opens or not asserts(text) else "hedged"


# --- citations ---

_MARKERS = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


def markers(text: str) -> list[int]:
    return [int(n) for group in _MARKERS.findall(text or "") for n in group.split(",")]


def cited_sources(record: dict) -> list[dict]:
    used = set(markers(record["answer"]))
    return [s for s in record["sources"] if s["n"] in used]


def source_text(source: dict, chunks: dict) -> tuple[str, str]:
    """(text, accession) of a recorded source; refuses if the index has changed."""
    found = chunks.get(source["id"])
    if found is None or run_answers.sha(found[0]) != source["sha"]:
        raise SystemExit(f"chunk {source['id']} is missing from the index or has changed")
    return found


def chunk_lookup(variant: str) -> dict:
    index = store.load(variant)
    return {i: (text, meta["accession"])
            for i, text, meta in zip(index.ids, index.texts, index.metadata)}


def citation_counts(record: dict) -> dict:
    valid = {s["n"] for s in record["sources"]}
    used = markers(record["answer"])
    if record["claims"]:
        units = [bool(set(c["citations"]) & valid) for c in record["claims"]]
    else:
        sentences = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z*\-])|\n+", record["answer"])
                     if re.search(r"[A-Za-z]{3}", s)]
        units = [bool(set(markers(s)) & valid) for s in sentences]
    return {"markers": len(used), "valid": sum(n in valid for n in used),
            "units": len(units), "covered": sum(units)}


# --- one row ---

def score_row(row: dict, record: dict, chunks: dict, verdicts: dict, facts=facts_for,
              rules: Rules = PUBLISHED) -> dict:
    """`verdicts` maps kind -> True/False for this answer, when judged."""
    kind, expected = row["type"], row["expected"]
    out: dict = {"id": row["id"], "type": kind, "error": None, "correct": None,
                 "abstained": None, "diagnoses": [], "judged": None, "faithful": None}
    if record["error"]:
        out.update(error=record["error"]["type"], correct=False)
        return out

    answer = record["answer"]
    if record["system"] != "baseline":
        state = {"answered": "answer", "abstained": "refusal",
                 "needs_clarification": "clarify"}[record["status"]]
        asks = record["reason"] == "ambiguous_company"
    else:
        state = refusal(answer, row.get("gold_values", ()))
        asks = state == "clarify"
    out["refusal_class"] = state
    out["abstained"] = state in ("refusal", "clarify")

    if not out["abstained"]:
        out["citations"] = citation_counts(record)
        out["faithful"] = verdicts.get("faithfulness")
        out["uncited"] = not cited_sources(record)
        if row.get("evidence"):
            corpus = metrics.Corpus([], [])
            met = set()
            for source in cited_sources(record):
                text, accession = source_text(source, chunks)
                met |= corpus.groups_met(row["evidence"], text, accession)
            out["support_any"] = bool(met)
            out["support_all"] = len(met) == len(row["evidence"])

    if kind == "unanswerable":
        out["correct"] = out["abstained"]
    elif kind == "ambiguous_company":
        out["correct"] = asks
    elif out["abstained"]:
        out["correct"] = False
    elif kind == "prose":
        out["judged"] = verdicts.get("correctness")
        out["correct"] = out["judged"]
    else:
        golds = row["gold_values"]
        results = [check_value(answer, g, rules) for g in golds]
        out["correct"] = all(r == "ok" for r in results)
        out["diagnoses"] = [r for r in results if r != "ok"]
        if not out["correct"]:
            out["diagnoses"] += [d for g, r in zip(golds, results)
                                 if r != "ok" and (d := diagnose(answer, g, facts))]
        figures = {(n.value, n.scale) for n in amounts(answer) if n.money or n.scale}
        out["many_values"] = len(figures) > len(golds) + 1
        out["direction"] = direction(row, answer)
        if out["direction"] is False:  # right figures, wrong conclusion
            out["correct"] = False
            out["diagnoses"].append("wrong_direction")
        if kind == "ambiguous_period":
            year = rf"\b(FY\s?|fiscal (year )?)?{golds[0]['fiscal_year']}\b"
            out["period_in_answer"] = bool(re.search(year, plain(answer), re.I))
            out["period_in_assumptions"] = any(
                re.search(year, a, re.I) for a in record["assumptions"])
            stated = out["period_in_answer"] or out["period_in_assumptions"]
            out["correct"] = out["correct"] and stated
    return out


# --- aggregation ---

def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p = successes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def share(successes: int, n: int) -> dict:
    if not n:
        return {"value": None, "n": 0, "low": None, "high": None}
    low, high = wilson(successes, n)
    return {"value": successes / n, "n": n, "low": low, "high": high}


def of(values) -> dict:
    values = [v for v in values if v is not None]
    return share(sum(map(bool, values)), len(values))


def mcnemar(a: list, b: list) -> dict:
    """Exact two-sided McNemar on paired yes/no outcomes."""
    only_a = sum(x and not y for x, y in zip(a, b))
    only_b = sum(y and not x for x, y in zip(a, b))
    n = only_a + only_b
    p = min(1.0, 2 * sum(math.comb(n, i) for i in range(min(only_a, only_b) + 1)) / 2**n) \
        if n else 1.0
    return {"only_first": only_a, "only_second": only_b, "p": p}


def _percentiles(values: list) -> dict:
    values = [v for v in values if v is not None]
    if not values:
        return {"n": 0, "p50": None, "p95": None}
    return {"n": len(values), "p50": float(np.percentile(values, 50)),
            "p95": float(np.percentile(values, 95))}


def prose_pending(results: list[dict]) -> int:
    return sum(r.get("type") == "prose" and r["correct"] is None
               for result in results for r in result["rows"])


def summarize(rows: list[dict], scored: dict, records: dict,
              exclude_prose: bool = False) -> dict:
    """`rows` are the benchmark rows that have a record."""
    pairs = [(r, scored[r["id"]]) for r in rows]
    counted = [(r, s) for r, s in pairs if not (exclude_prose and r["type"] == "prose")]
    ok = [(r, s) for r, s in pairs if not s["error"]]
    answered = [(r, s) for r, s in ok if not s["abstained"]]
    refusable = [(r, s) for r, s in ok if r["type"] != "ambiguous_company"]
    positives = [s for r, s in refusable if r["expected"] == "abstained"]
    negatives = [s for r, s in refusable if r["expected"] == "answered"]
    predicted = [(r, s) for r, s in refusable if s["abstained"]]
    cites = [s["citations"] for _, s in answered]

    out = {
        "accuracy (errors count as wrong)": of(s["correct"] for _, s in counted),
        "accuracy (errors excluded)": of(s["correct"] for _, s in counted if not s["error"]),
        "accuracy, non-prose": of(s["correct"] for r, s in pairs if r["type"] != "prose"),
        "abstention precision": of(r["expected"] == "abstained" for r, _ in predicted),
        "abstention recall": of(s["abstained"] for s in positives),
        "false refusals (answerable)": of(s["abstained"] for s in negatives),
        "asks for company (ambiguous)": of(
            s["correct"] for r, s in ok if r["type"] == "ambiguous_company"),
        "direction or winner": of(s.get("direction") for _, s in answered),
        "prose correct (judged)": of(s["judged"] for _, s in answered),
        "faithful (judged)": of(s["faithful"] for _, s in answered),
        "period stated in the answer": of(s.get("period_in_answer") for _, s in answered),
        "period stated only in assumptions": of(
            s["period_in_assumptions"] and not s["period_in_answer"]
            for _, s in answered if "period_in_answer" in s),
        "citation validity (per marker)": share(sum(c["valid"] for c in cites),
                                                sum(c["markers"] for c in cites)),
        "citation coverage (per sentence)": share(sum(c["covered"] for c in cites),
                                                  sum(c["units"] for c in cites)),
        "cites evidence (any group)": of(s.get("support_any") for _, s in answered),
        "cites evidence (all groups)": of(s.get("support_all") for _, s in answered),
        "uncited answers": of(s.get("uncited") for _, s in answered),
        "many values listed": of(s.get("many_values") for _, s in answered),
        "error rate": of(bool(s["error"]) for _, s in pairs),
    }
    for kind in sorted({r["type"] for r in rows}):
        out[f"accuracy: {kind}"] = of(s["correct"] for r, s in counted if r["type"] == kind)
    for name in ("hit@5", "complete@5"):
        values = [records[r["id"]]["retrieval_metrics"] for r, _ in pairs]
        values = [v[name] for v in values if v]
        out[f"retrieval {name}"] = {"value": sum(values) / len(values) if values else None,
                                    "n": len(values), "low": None, "high": None}

    ran = [records[r["id"]] for r, _ in pairs]
    generated = [x for x in ran if x["calls"]]
    latency = {
        f"{group} {stage}": _percentiles([x["latency_ms"].get(stage) for x in chosen])
        for group, chosen in (("all rows", ran), ("generated rows", generated))
        for stage in ("retrieval_ms", "generation_ms", "total_ms")}
    tokens = {
        key: {"total": sum(x["tokens"][key] for x in generated),
              "mean": sum(x["tokens"][key] for x in generated) / len(generated)
              if generated else None, "n": len(generated)}
        for key in ("prompt_tokens", "output_tokens")}
    diagnoses: dict[str, int] = {}
    for _, s in pairs:
        for d in s["diagnoses"]:
            diagnoses[d] = diagnoses.get(d, 0) + 1
    return {"metrics": out, "latency": latency, "tokens": tokens, "diagnoses": diagnoses,
            "hit_output_limit": sum(c["hit_output_limit"] for x in ran for c in x["calls"])}


def score(rows: list[dict], records: dict, chunks: dict, verdicts: dict,
          facts=facts_for, exclude_prose: bool | None = None, rules: Rules = PUBLISHED) -> dict:
    """`verdicts` maps id -> {kind: bool}. `exclude_prose` is decided from this run
    when not given; a comparison must give both runs the same value."""
    scored, skipped, present = {}, {}, []
    for row in rows:
        record = records.get(row["id"])
        if record is None:
            skipped[row["id"]] = "not run"
        elif record["question"] != row["question"]:
            skipped[row["id"]] = "question changed since the run"
        else:
            present.append(row)
            scored[row["id"]] = score_row(row, record, chunks, verdicts.get(row["id"], {}), facts,
                                          rules)
    for row in present:
        if scored[row["id"]]["correct"] is None:
            skipped[row["id"]] = "not judged"
    out_rows = list(scored.values())
    pending = prose_pending([{"rows": out_rows}])
    if exclude_prose is None:
        exclude_prose = bool(pending)
    return {"evaluated": len(present), "skipped": skipped, "prose_pending": pending,
            "headline_excludes_prose": exclude_prose,
            **summarize(present, scored, records, exclude_prose), "rows": out_rows}


def compare(first: dict, second: dict) -> dict:
    """`second` minus `first` on the ids both scored."""
    a = {r["id"]: r for r in first["rows"]}
    b = {r["id"]: r for r in second["rows"]}
    pending = prose_pending([first, second])
    out = {"prose_pending": pending}
    for name, key in (("accuracy", "correct"), ("abstained", "abstained")):
        ids = sorted(i for i in a.keys() & b.keys()
                     if a[i][key] is not None and b[i][key] is not None
                     and not (pending and key == "correct" and a[i].get("type") == "prose"))
        x = [float(a[i][key]) for i in ids]
        y = [float(b[i][key]) for i in ids]
        out[name] = {"bootstrap": metrics.paired_bootstrap(y, x) if ids else None,
                     "mcnemar": mcnemar([bool(v) for v in x], [bool(v) for v in y])}
    return out


def _cell(m: dict | None) -> str:
    if not m or m["value"] is None:
        return "not judged / none (n=0)"
    interval = "" if m["low"] is None else f" [{m['low']:.2f}, {m['high']:.2f}]"
    return f"{m['value']:.3f}{interval} (n={m['n']})"


def table(results: dict[str, dict]) -> str:
    names = list(results)
    lines = ["| metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    keys = list(dict.fromkeys(k for r in results.values() for k in r["metrics"]))
    for key in keys:
        cells = [_cell(results[n]["metrics"].get(key)) for n in names]
        lines.append(f"| {key} | " + " | ".join(cells) + " |")
    for key in results[names[0]]["latency"]:
        cells = []
        for n in names:
            v = results[n]["latency"][key]
            cells.append("-" if v["p50"] is None
                         else f"{v['p50']:.0f} / {v['p95']:.0f} (n={v['n']})")
        lines.append(f"| {key} p50 / p95 | " + " | ".join(cells) + " |")
    for key in ("prompt_tokens", "output_tokens"):
        cells = [f"{results[n]['tokens'][key]['total']} (n={results[n]['tokens'][key]['n']})"
                 for n in names]
        lines.append(f"| {key} total | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    from eval.bench import judge

    parser = argparse.ArgumentParser(prog="score_answers")
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--bench", choices=run_retrieval.BENCHES, default="v1")
    parser.add_argument("--dir", type=Path, help="default: the results folder of --bench")
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE)
    parser.add_argument("--unlock-test", action="store_true")
    args = parser.parse_args(argv)
    bench_dir, results_dir = run_retrieval.places(args.bench)
    args.dir = args.dir or results_dir
    rows, bench_sha = run_retrieval.read_benchmark(
        args.split, args.unlock_test, bench_dir, results_dir, note="score_answers")
    runs = judge.load_runs(args.dir, args.split)
    if not runs:
        raise SystemExit(f"no answers_{args.split}_*.jsonl in {args.dir}")
    lookups = {name: chunk_lookup(header["variant"]) for name, (header, _) in runs.items()}
    items, _ = judge.build_items(rows, runs, lookups, args.judge_model)
    cache = judge.read_cache(args.dir / f"judge_{args.split}.jsonl")
    verdicts = judge.verdicts_by_row(items, cache)

    def scored(name, exclude=None):
        return score(rows, runs[name][1], lookups[name], verdicts[name], exclude_prose=exclude,
                     rules=V3 if args.bench == "v3" else PUBLISHED)

    pending_prose = prose_pending([scored(name) for name in runs])
    results = {}
    for name, (header, records) in runs.items():
        out = scored(name, bool(pending_prose))
        out = {"header": header, "benchmark_sha256": bench_sha, "judge_model": args.judge_model,
               "benchmark_changed_since_run": header["benchmark_sha256"] != bench_sha, **out}
        path = args.dir / f"answers_{args.split}_{name}.score.json"
        path.write_text(json.dumps(out, indent=1), encoding="utf-8")
        results[name] = out

    print(table(results))
    if pending_prose:
        print(f"\nheadline accuracy EXCLUDES all prose rows: {pending_prose} answered prose "
              "rows are not judged yet")
    pending = sum(1 for i in items if i["key"] not in cache)
    print(f"\njudge: {args.judge_model}, {len(items) - pending} of {len(items)} items judged")
    for name, out in results.items():
        print(f"\n{name}: evaluated {out['evaluated']}, skipped {len(out['skipped'])} "
              f"{_counts(out['skipped'].values())}, diagnoses {out['diagnoses']}, "
              f"replies at the output limit {out['hit_output_limit']}")
        if out["benchmark_changed_since_run"]:
            print(f"{name}: WARNING the benchmark file changed after this run")
        if name != "baseline":
            print(f"{name}: marker validity is 100% by construction (invalid ids are removed)")
    if "baseline" in results:
        _, records = runs["baseline"]
        for wanted in ("refusal", "clarify", "hedged"):
            print(f"\nbaseline answers classed as {wanted} (check by hand):")
            for r in results["baseline"]["rows"]:
                if r.get("refusal_class") == wanted and args.split == "dev":
                    print(f"  {r['id']}: {records[r['id']]['answer']!r}")
    earlier = [name for name in results if name != "final"]
    if "final" in results:
        for name in earlier:
            print(f"\nfinal minus {name}:", json.dumps(
                compare(results[name], results["final"]), indent=1))


def _counts(values) -> dict:
    out: dict = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


if __name__ == "__main__":
    main()
