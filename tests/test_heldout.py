"""The held-out procedure: gold from print, briefs without values, one scorer for every system."""
import json
from decimal import Decimal
from pathlib import Path

import pytest

from eval.heldout import rows, sample, score, tag_lookup
from secrag import factstore
from secrag.factstore import Fact

ROOT = Path(__file__).resolve().parents[1]
FILING = {"filing_id": "KO-FY2023", "ticker": "KO", "company": "Coca-Cola Co", "fiscal_year": 2023, "period_end": "2023-12-31", "url": ""}


@pytest.mark.parametrize("text, value", [("$45,754", "45754"), ("(262)", "-262"), ("$(6,234)", "-6234"), ("19.6%", "19.6"),
                                         ("$2.47", "2.47"), ("—", None), ("Note 4", None), ("2,000 shares", None)])
def test_printed_numbers(text, value):
    assert rows.number(text) == (None if value is None else Decimal(value))


def test_statement_is_read_from_the_caption():
    assert rows.statement_of("CONSOLIDATED STATEMENTS OF INCOME / (In millions)") == "income"
    assert rows.statement_of("Consolidated Balance Sheets") == "balance"
    assert rows.statement_of("Consolidated Statements of Comprehensive Income") == ""
    assert rows.statement_of("Parent company balance sheets") == ""


def row(label="Interest expense", cell="(1,527)", scale=6):
    return rows.Row("KO-FY2023", "income", "Consolidated Statements of Income", "", label, ((2023, cell), (2022, "(882)")), scale, 1)


def test_brackets_around_a_cost_are_layout_but_a_cash_flow_keeps_its_sign():
    cost = sample.gold(row(), FILING, 2023, None, "interest expense")
    assert (cost["value"], cost["bracketed"]) == ("1.527E+9", True)
    flow = sample.gold(row("Net cash used in investing activities", "(3,349)"), FILING, 2023, None, "net cash from investing activities")
    assert Decimal(flow["value"]) == -3349000000


def test_per_share_lines_are_not_scaled():
    got = sample.gold(row("Diluted net income per share", "$2.47"), FILING, 2023, None)
    assert (got["value"], got["unit"]) == ("2.47", "USD/shares")


def test_a_brief_never_holds_the_value():
    drawn = {"id": "x", "group": "statement", "company": ["Coca-Cola Co"], "gold": [sample.gold(row(), FILING, 2023, None)]}
    text = json.dumps(sample.brief(drawn))
    assert "1,527" not in text and "1.527" not in text and "882" not in text


def key(group="statement", **gold):
    base = {"ticker": "KO", "fiscal_year": 2023, "period_end": "2023-12-31", "value": "1.527E+9", "unit": "USD", "displayed": "1,527",
            "label": "Interest expense"}
    return {"id": "x", "group": group, "gold": [{**base, **gold}]}


@pytest.mark.parametrize("record, outcome", [
    ({"status": "answered", "answer": "Coca-Cola's interest expense in fiscal 2023 was $1,527 million."}, "right"),
    ({"status": "answered", "answer": "Coca-Cola's interest expense in fiscal 2023 was $1.53 billion."}, "right"),
    ({"status": "answered", "answer": "Coca-Cola's interest expense in fiscal 2023 was $882 million."}, "wrong"),
    ({"status": "abstained", "answer": "It was $1,527 million."}, "refused"),
    ({"status": "needs_clarification", "answer": "$1,527 million or $1,600 million?"}, "asked"),
    ({"status": None, "answer": "", "error": "ProviderTimeout"}, "error"),
])
def test_every_answer_gets_one_outcome(record, outcome):
    assert score.judge(key(), record)["outcome"] == outcome


def test_answering_the_unanswerable_is_wrong():
    record = {"status": "answered", "answer": "It was $5 million."}
    assert score.judge({"id": "x", "group": "unanswerable", "gold": []}, record)["outcome"] == "wrong"


def test_calculated_result():
    k = {**key("calculation"), "result": "0.2466"}
    assert score.judge(k, {"status": "answered", "answer": "The share was 24.7%."})["outcome"] == "right"
    assert score.judge(k, {"status": "answered", "answer": "The share was 26.1%."})["outcome"] == "wrong"


def test_interval_covers_the_difference_and_zero_when_equal():
    assert score.interval([1, 0, 1, 0] * 20, [1, 0, 1, 0] * 20) == (0, 0)
    low, high = score.interval([0] * 100, [1] * 30 + [0] * 70)
    assert low < -0.3 < high < 0


def test_tag_lookup_picks_by_words_only():
    def fact(n, concept, value, label):
        return Fact("KO-FY2023", f"f-{n}", f"us-gaap:{concept}", Decimal(value), f"{int(value) // 10**6:,}", "USD", "2023-01-01",
                    "2023-12-31", (), label, "-6", 6)

    store = factstore.FactStore([fact(1, "InterestExpense", "1527000000", "Interest expense"),
                                 fact(2, "OperatingIncomeLoss", "11311000000", "Operating Income")], [FILING])
    got = tag_lookup.answer("What was Coca-Cola's operating income in fiscal 2023?", store, {"filings": [FILING]})
    assert got["facts"] == ["KO-FY2023#f-2"] and "$11,311 million" in got["answer"]


def test_no_held_out_company_is_in_the_corpus():
    held = {c["ticker"] for c in json.loads((ROOT / "eval/heldout/companies.json").read_text())["companies"]}
    ours = {c["ticker"] for c in json.loads((ROOT / "corpus/companies.json").read_text())["companies"]}
    assert len(held) == 11 and not held & ours
