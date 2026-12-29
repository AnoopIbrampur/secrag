import json
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eval.bench import run_answers, score_answers as sa  # noqa: E402
from secrag import config  # noqa: E402


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "none")

    def blocked(*a, **k):
        raise AssertionError("network call in a test")

    monkeypatch.setattr(requests, "post", blocked)


def gold(value, ticker="AAPL", year=2024, unit="USD", **extra):
    return {"value": value, "unit": unit, "ticker": ticker, "fiscal_year": year,
            "period_end": f"{year}-09-28", "concept": "us-gaap:X", **extra}


OI = gold("123216000000")


@pytest.mark.parametrize("answer", [
    "Apple's operating income was $123,216 million in fiscal 2024.",
    "It was **$123.2 billion** [1].",
    "Apple reported $123 billion.",
    "Operating income (in millions) was $123,216.",
    "In 2024, Apple's operating income was $123.216B.",
])
def test_accepted_figures(answer):
    assert sa.check_value(answer, OI) == "ok"


@pytest.mark.parametrize("answer,why", [
    ("It was $123,216.", "wrong_scale"),
    ("It was $123,216 billion.", "wrong_scale"),
    ("It was $120 billion.", "missing"),
    ("It was $123.4 billion.", "missing"),
    ("It was $123,216 million in fiscal 2023.", "tied_to_wrong_year"),
    ("Microsoft's operating income was $123,216 million.", "tied_to_wrong_company"),
])
def test_rejected_figures(answer, why):
    assert sa.check_value(answer, OI) == why


def test_rates_signs_and_two_digit_values():
    rate = gold("0.177", unit="pure")
    assert sa.check_value("The effective rate was 17.7%.", rate) == "ok"
    assert sa.check_value("The effective rate was 17.2%.", rate) == "missing"
    assert sa.check_value("Ad expense was $4.4 billion.", gold("4400000000")) == "ok"
    outflow = gold("-127446000000")
    assert sa.check_value("Financing activities used $127,446 million.", outflow) == "ok"
    assert sa.check_value("It was -$127,446 million.", outflow) == "ok"
    assert sa.check_value("It was $127,446 million.", outflow) == "sign_missing"
    eps = gold("11.93", unit="USD/shares")
    assert sa.check_value("Diluted EPS was $11.93 per share.", eps) == "ok"


def test_wrong_period_and_vintage_are_told_apart():
    def facts(ticker, concept):
        return (("2023-09-30", "114301000000"), ("2024-09-28", "123216000000"),
                ("2024-09-28", "999000000000"))

    assert sa.diagnose("It was $114,301 million.", OI, facts) == "number_present_wrong_period"
    assert sa.diagnose("It was $999 billion.", OI, facts) == "same_period_other_vintage"
    assert sa.diagnose("It was $5 billion.", OI, facts) is None


YEARS = {"type": "compare_years", "gold_values": [
    gold("36558000000", "JNJ", 2023), gold("44200000000", "JNJ", 2024)]}
FIRMS = {"type": "compare_companies", "gold_values": [
    gold("1659000000", "HD"), gold("9867000000", "WMT")]}


@pytest.mark.parametrize("row,answer,right", [
    (YEARS, "Goodwill rose from $36,558 million to $44,200 million.", True),
    (YEARS, "Goodwill decreased over the period.", False),
    (YEARS, "It was higher in fiscal 2024 than in fiscal 2023.", True),
    (YEARS, "The fiscal 2023 figure was lower than in fiscal 2024.", True),
    (YEARS, "Fiscal 2023 was greater than fiscal 2024.", False),
    (YEARS, "The two amounts were $36,558 and $44,200 million.", None),
    (FIRMS, "Walmart was higher: Home Depot $1,659 million, Walmart $9,867 million.", True),
    (FIRMS, "The figure was larger at Walmart.", True),
    (FIRMS, "Home Depot had more cash than Walmart.", False),
    (FIRMS, "Home Depot's cash was smaller than Walmart's.", True),
])
def test_direction_and_winner(row, answer, right):
    assert sa.direction(row, answer) is right


def test_year_named_only_elsewhere_in_the_answer():
    other = "Home Depot $1,659 million was the figure (each company's fiscal 2019)."
    assert sa.check_value(other, gold("1659000000", "HD")) == "tied_to_wrong_year"
    dated = gold("5000000000", "HD", 2025)
    dated["period_end"] = "2026-02-01"
    assert sa.check_value("For the year ended February 1, 2026 it was $5 billion at "
                          "Home Depot, or $5.000 billion.", dated) == "ok"


def test_value_attached_to_the_following_company():
    answer = "Cash was $9,867 million at Walmart versus $1,659 million at Home Depot."
    assert [sa.check_value(answer, g) for g in FIRMS["gold_values"]] == ["ok", "ok"]
    swapped = "Cash was $9,867 million at Home Depot versus $1,659 million at Walmart."
    assert "tied_to_wrong_company" in [sa.check_value(swapped, g) for g in FIRMS["gold_values"]]


@pytest.mark.parametrize("answer,kind", [
    ("The provided sources do not contain information about Tesla's revenue.", "refusal"),
    ("This information is not provided in the excerpts [1].", "refusal"),
    ("I cannot determine the figure for fiscal 2016 from these sources.", "refusal"),
    ("The filing does not disclose how many units were sold in 2025.", "refusal"),
    ("I don\u2019t have any data on that; the sources don\u2019t include it.", "refusal"),
    ("Which company do you mean? Please specify the company.", "clarify"),
    ("The provided sources do not contain the specific figure for EPS. They list:\n"
     "* **Total revenue:** $60,922 million [3].", "refusal"),
    ("Apple's revenue was $391 billion [1]. The sources do not mention Tesla.", "hedged"),
    ("The sources do not specify units, but revenue was $5,000.", "hedged"),
    ("Revenue was $391 billion [1].", "answer"),
    ("If we are unable to attract key personnel, results may suffer [1].", "answer"),
    ("Apple does not have long-term supply agreements for some parts [2].", "answer"),
    ("The company is not dependent on any one supplier.", "answer"),
])
def test_refusal_detector(answer, kind):
    assert sa.refusal(answer) == kind


def test_a_gold_value_after_a_refusal_phrase_is_not_a_refusal():
    text = "The sources do not contain a line for it. It can be derived: $123,216 million."
    assert sa.refusal(text) == "refusal"
    assert sa.refusal(text, [OI]) == "hedged"


def record(rid, system="final", answer="", status="answered", error=None, reason=None,
           sources=None, claims=(), question="q", assumptions=()):
    return {"id": rid, "system": system, "question": question, "answer": answer,
            "status": status, "reason": reason, "error": error, "claims": list(claims),
            "assumptions": list(assumptions), "sources": sources or [], "calls": [],
            "latency_ms": {"total_ms": 5.0}, "tokens": {"prompt_tokens": 0, "output_tokens": 0},
            "retrieval_metrics": None}


def row(rid, kind="numeric", expected="answered", golds=(OI,), evidence=()):
    return {"id": rid, "type": kind, "expected": expected, "question": "q",
            "gold_values": list(golds), "evidence": list(evidence), "gold_answer": "g"}


CHUNK = "Operating income | 123,216 | 114,301"
CHUNKS = {"c1": (CHUNK, "acc")}
SOURCE = {"n": 1, "id": "c1", "filing_id": "AAPL-FY2025", "sha": run_answers.sha(CHUNK)}
EVIDENCE = [[{"accession": "acc", "label": "Operating income", "value": "123216"}]]


def test_right_figures_with_the_wrong_conclusion_are_wrong():
    answer = ("Goodwill was greater in fiscal 2023 than in fiscal 2024: "
              "$36,558 million in fiscal 2023 and $44,200 million in fiscal 2024.")
    out = sa.score_row({**YEARS, "id": "a", "expected": "answered", "evidence": []},
                       record("a", answer=answer), CHUNKS, {}, facts=lambda *a: ())
    assert out["correct"] is False and out["diagnoses"] == ["wrong_direction"]


def test_scoring_a_run():
    rows = [row("a", evidence=EVIDENCE), row("b"), row("c"),
            row("d", "unanswerable", "abstained", ()),
            row("e", "ambiguous_company", "needs_clarification", ()),
            row("f", "prose", golds=()), row("g")]
    records = {
        "a": record("a", answer="It was $123,216 million [1] [7].", sources=[SOURCE]),
        "b": record("b", status="abstained", reason="answer_not_supported"),
        "c": record("c", status=None, error={"type": "ProviderTimeout"}),
        "d": record("d", status="abstained", reason="company_not_in_corpus"),
        "e": record("e", status="needs_clarification", reason="ambiguous_company"),
        "f": record("f", answer="Because of tariffs."),
    }
    out = sa.score(rows, records, CHUNKS, {})
    m = out["metrics"]
    assert out["evaluated"] == 6 and out["skipped"] == {"g": "not run", "f": "not judged"}
    assert m["accuracy (errors count as wrong)"]["value"] == pytest.approx(3 / 5)
    assert m["accuracy (errors excluded)"]["value"] == pytest.approx(3 / 4)
    assert m["abstention precision"]["value"] == pytest.approx(1 / 2)
    assert m["false refusals (answerable)"]["value"] == pytest.approx(1 / 3)
    assert m["citation validity (per marker)"]["value"] == pytest.approx(1 / 2)
    assert m["cites evidence (any group)"] == sa.share(1, 1)
    assert m["prose correct (judged)"]["n"] == 0
    assert m["error rate"]["value"] == pytest.approx(1 / 6)
    assert "not judged / none" in sa.table({"final": out})


def test_unjudged_prose_leaves_the_headline_for_both_abstained_and_answered():
    rows = [row("a"), row("p", "prose", golds=()), row("q", "prose", golds=())]
    records = {"a": record("a", answer="It was $123,216 million."),
               "p": record("p", status="abstained", reason="answer_not_supported"),
               "q": record("q", answer="Because of tariffs.")}
    out = sa.score(rows, records, CHUNKS, {})
    assert out["prose_pending"] == 1 and out["headline_excludes_prose"]
    assert out["metrics"]["accuracy (errors count as wrong)"] == sa.share(1, 1)
    assert out["metrics"]["accuracy: prose"]["n"] == 0
    assert sa.compare(out, out)["accuracy"]["bootstrap"]["n"] == 1
    judged = sa.score(rows, records, CHUNKS, {"q": {"correctness": True}})
    assert judged["metrics"]["accuracy (errors count as wrong)"] == sa.share(2, 3)


def test_ambiguous_period_needs_the_period_stated():
    r = row("p", "ambiguous_period")
    silent = record("p", answer="It was $123,216 million.")
    stated = record("p", answer="In fiscal 2024 it was $123,216 million.")
    assumed = record("p", answer="It was $123,216 million.", assumptions=["using FY 2024"])
    assert [sa.score_row(r, x, {}, {})["correct"] for x in (silent, stated, assumed)] == \
        [False, True, True]


def test_changed_chunk_is_refused():
    with pytest.raises(SystemExit):
        sa.source_text(SOURCE, {"c1": ("other text", "acc")})


def test_statistics():
    low, high = sa.wilson(5, 10)
    assert low == pytest.approx(0.2366, abs=1e-3) and high == pytest.approx(0.7634, abs=1e-3)
    assert sa.mcnemar([False] * 6, [True] * 6)["p"] == pytest.approx(0.03125)
    assert sa.mcnemar([True], [True])["p"] == 1.0
    first = {"rows": [{"id": "a", "correct": False, "abstained": False}]}
    second = {"rows": [{"id": "a", "correct": True, "abstained": False},
                       {"id": "b", "correct": True, "abstained": False}]}
    diff = sa.compare(first, second)["accuracy"]["bootstrap"]
    assert (diff["diff"], diff["n"]) == (1.0, 1)


def test_resume_tolerates_a_torn_line_and_refuses_changed_settings(tmp_path):
    path = tmp_path / "run.jsonl"
    path.write_text(json.dumps({"header": {"model": "a"}}) + "\n"
                    + json.dumps({"id": "x", "error": {"type": "T"}}) + "\n"
                    + json.dumps({"id": "x", "error": None}) + "\n" + '{"id": "y", "ans')
    header, records = run_answers.read_run(path)
    assert header == {"model": "a"} and records == {"x": {"id": "x", "error": None}}
    with pytest.raises(SystemExit, match="model"):
        run_answers.run([], "final", None, {"model": "b"}, path)


def test_the_model_gets_every_passage_the_search_returns():
    """A comparison is searched per filing, so it may return more than k."""
    class PerFiling:
        def search(self, question, scope, k):
            return list(range(2 * k))

    once = run_answers.Once(PerFiling())
    assert len(once.search("q", None, 5)) == 10
    assert len(once.hits) == 2 * run_answers.DEPTH


def test_each_system_has_its_own_search():
    assert run_answers.PRESET_OF == {"baseline": "baseline", "previous": "dense_filter",
                                     "final": "units"}


def test_v3_rules_accept_a_correct_rounding_and_the_filers_own_dates():
    gold = {"value": "1354000000", "unit": "USD", "ticker": "JNJ", "fiscal_year": 2025}
    rounded = "Johnson & Johnson's expense was $1.4 billion in fiscal 2025."
    assert sa.check_value(rounded, gold) == "missing"  # v1 and v2 as published
    assert sa.check_value(rounded, gold, sa.V3) == "ok"
    assert sa.check_value(rounded.replace("1.4", "1.5"), gold, sa.V3) == "missing"
    assert sa.check_value(rounded.replace("1.4", "1"), gold, sa.V3) == "missing"

    gold = {"value": "1044000000", "unit": "USD", "ticker": "HD", "fiscal_year": 2023,
            "period_end": "2024-01-28"}
    dated = "Home Depot's equity as of January 28, 2024 was $1,044 million."
    assert sa.check_value(dated, gold) == "tied_to_wrong_year"
    assert sa.check_value(dated, gold, sa.V3) == "ok"
    assert sa.check_value(dated.replace("January 28, 2024", "fiscal 2024"), gold,
                                     sa.V3) == "tied_to_wrong_year"
