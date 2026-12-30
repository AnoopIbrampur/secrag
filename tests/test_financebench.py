"""The outside test's loader and scorer, on made-up questions. FinanceBench's own text is not in this repository."""

from decimal import Decimal

import pytest

from eval.heldout import financebench as fb


@pytest.mark.parametrize("question, answer, value, kind", [
    ("What was the FY2020 capital expenditure (in USD millions)?", "$1234.00", "1234000000", "money"),
    ("What was net PP&E? Answer in USD billions.", "$8.70", "8700000000", "money"),
    ("What was the margin?", "12.5%", "0.125", "share"),
    ("What was the change in margin?", "-3.7%", "-0.037", "share"),
    ("What is the fixed asset turnover ratio?", "24.26", "24.26", "number"),
    ("What was net income in USD thousands?", "$(1,200)", "-1200000", "money"),
])
def test_published_figures_are_read_with_their_unit(question, answer, value, kind):
    gold = fb.published(question, answer)
    assert (gold["value"], gold["kind"]) == (Decimal(value), kind)


def test_a_sentence_is_not_a_figure():
    assert fb.published("Is it capital intensive?", "No, the company is not capital intensive, based on its metrics.") is None


@pytest.mark.parametrize("given, right", [
    ("Net PP&E was $8,738 million [1].", False), ("Net PP&E was $8,704 million [1].", True), ("Net PP&E was $8.7 billion.", True), ("It was 8.7%.", False)])
def test_a_figure_agrees_within_the_last_digit_printed(given, right):
    assert fb.states(given, {"value": Decimal("8700000000"), "step": Decimal("10000000"), "kind": "money"}) is right


def test_only_original_tagged_10ks_for_the_year_are_candidates():
    page = {"form": ["10-K", "10-K/A", "10-K", "10-K"], "accessionNumber": list("abcd"), "primaryDocument": ["x"] * 4, "filingDate": ["2023-02-01"] * 4,
            "reportDate": ["2022-12-31", "2022-12-31", "2018-12-31", "2023-01-28"], "isInlineXBRL": [1, 1, 0, 1]}
    assert [f["accessionNumber"] for f in fb.candidates(page, 2022)] == ["a", "d"] and not fb.candidates(page, 2018)
    assert not fb.candidates({**page, "filingDate": ["2024-02-01"] * 4}, 2022)


def test_the_filing_is_the_one_whose_own_fiscal_year_is_named():
    a, b = ({}, {"fiscal_year": 2021, "period_end": "2022-01-29"}, b""), ({}, {"fiscal_year": 2022, "period_end": "2023-01-28"}, b"")
    assert fb.pick([a, b], 2022) is b and fb.pick([a], 2022) is a and fb.pick([], 2022) is None


def test_outcomes_do_not_need_a_reader_when_the_answer_is_a_figure():
    q = {"question_type": "metrics-generated", "question": "Capex in USD millions?", "answer": "$50.00"}
    assert fb.outcome(q, {"status": "answered", "answer": "Capital expenditures were $50 million."}) == "right"
    assert fb.outcome(q, {"status": "answered", "answer": "Capital expenditures were $70 million."}) == "wrong"
    assert fb.outcome(q, {"status": "abstained", "answer": "Not found."}) == "refused"
    assert fb.outcome({**q, "question_type": "novel-generated"}, {"status": "answered", "answer": "Yes."}) == "pending"


@pytest.mark.parametrize("printed, answer", [("$1616.00", "It was $1,615.9 million."), ("$382.00", "It was $381.603 million.")])
def test_padding_zeros_count_only_in_the_frozen_rule(printed, answer):
    question = "What is it (in USD millions)?"
    assert not fb.states(answer, fb.published(question, printed))
    assert fb.states(answer, fb.published(question, printed, padded=True))
    assert not fb.states("It was $1,612 million.", fb.published(question, "$1616.00", padded=True))
