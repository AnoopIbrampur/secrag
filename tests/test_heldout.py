"""The held-out procedure: gold from print, briefs without values, one scorer for every system."""
import json
import random
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from eval.heldout import build, others, packet, rows, sample, score, tag_lookup, wording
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
    assert rows.statement_of("9. Employee obligations / At year end, obligations recorded on the Consolidated Balance Sheets were:") == ""


def test_a_date_column_is_read_as_the_company_names_the_year():
    january = {**FILING, "period_end": "2024-01-28"}   # fiscal 2023 ends in January 2024
    printed = rows.Row("x", "balance", "Balance Sheets", "", "Goodwill", ((2024, "8,455"), (2023, "7,444")), 6, 1, True)
    assert dict(sample.fiscal(printed, january).cells) == {2023: "8,455", 2022: "7,444"}
    assert sample.fiscal(printed, FILING) is printed
    unsure = rows.Row("x", "balance", "As of January", "", "Goodwill", ((2024, "8,455"), (2023, "7,444")), 6, 1, None)
    assert sample.fiscal(unsure, january) is None


def test_a_total_closes_its_heading():
    assert rows._closes("Total current liabilities", ["Current liabilities:"])
    assert rows._closes("Interest, net", ["Interest:"]) and not rows._closes("Accounts payable", ["Current liabilities:"])


@pytest.mark.parametrize("label, cell, signed, negative", [
    ("Other income (expense), net", "(300)", True, ["expense"]), ("Net income", "(67)", True, []),
    ("Purchases of investments", "(17,732)", False, []), ("Cash dividends paid", "(7,916)", False, [])])
def test_sign_is_kept_only_where_a_line_can_go_either_way(label, cell, signed, negative):
    got = sample.gold(row(label, cell), FILING, 2023, None)
    assert (got["signed"], got["negative"], Decimal(got["value"]) < 0) == (signed, negative, signed)


def test_a_sign_in_words_counts_and_a_wrong_sign_does_not():
    loss = {**key(value="-300E+6", label="Other income (expense), net")}
    loss["gold"][0] |= {"signed": True, "negative": ["expense"]}
    assert score.judge(loss, {"status": "answered", "answer": "Coca-Cola had other expense of $300 million in fiscal 2023."})["outcome"] == "right"
    assert score.judge(loss, {"status": "answered", "answer": "Coca-Cola had other income of $300 million in fiscal 2023."})["outcome"] == "wrong"
    gain = {**key(value="300E+6")}
    gain["gold"][0] |= {"signed": True, "negative": []}
    assert score.judge(gain, {"status": "answered", "answer": "It was -$300 million in fiscal 2023."})["outcome"] == "wrong"


def row(label="Interest expense", cell="(1,527)", scale=6):
    return rows.Row("KO-FY2023", "income", "Consolidated Statements of Income", "", label, ((2023, cell), (2022, "(882)")), scale, 1)


def test_brackets_around_a_cost_are_layout_but_a_cash_flow_keeps_its_sign():
    cost = sample.gold(row(), FILING, 2023, None)
    assert (cost["value"], cost["bracketed"]) == ("1.527E+9", True)
    flow = sample.gold(row("Net cash used in investing activities", "(3,349)"), FILING, 2023, None)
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


def printed_row(label, value, statement="", parents=""):
    return rows.Row("KO-FY2023", statement, "caption", parents, label, ((2023, value),), 6, 0)


def test_a_label_printed_with_two_values_is_not_asked_about():
    table = [printed_row("Other liabilities", "2,541", "balance"), printed_row("Other liabilities", "514", "cash_flow"),
             printed_row("Amortization(5)", "1,567"), printed_row("Amortization(3)", "1,576"), printed_row("Inventories", "4,424", "balance"),
             printed_row("Inventories", "4,424"), printed_row("Net income", "10", "income"), printed_row("Net income", "3", parents="Europe")]
    twice = sample.conflicting(table, 2023)
    assert ("statement", "other liabilities") in twice and ("", "amortization") in twice
    assert ("statement", "inventories") not in twice and ("", "inventories") not in twice
    assert ("statement", "net income") not in twice and ("under Europe", "net income") not in twice


def test_a_small_decimal_that_may_be_per_share_is_not_used():
    assert not sample.usable(printed_row("Net income attributable to the company", "$2.76"), 2023)
    assert sample.usable(printed_row("Net income per share", "$2.76", "income"), 2023)


def test_two_readings_need_two_lines_that_share_a_name():
    table = {"KO-FY2023": [
        printed_row("Current operating lease liabilities", "1,050", "balance"), printed_row("Long-term operating lease liabilities", "7,082", "balance"),
        printed_row("Other current assets", "2,391", "balance"), printed_row("Total current assets", "25,241", "balance"),
        printed_row("Long-term debt", "35,547", "balance"), printed_row("Income taxes", "2,249", "income"),
        printed_row("Income before income taxes", "12,952", "income")]}
    found = others.ambiguous([FILING], table, sample.usable, lambda r, f, year: sample.gold(r, f, year, 6), random.Random(0), 10)
    assert [d["words"] for d in found] == ["operating lease liabilities"]
    assert {int(Decimal(g["value"])) for g in found[0]["gold"]} == {1_050_000_000, 7_082_000_000}


def test_unanswerable_questions_ask_for_what_the_filings_do_not_hold():
    table = {"KO-FY2023": [printed_row("Inventories", "4,424", "balance"), printed_row("Goodwill", "18,358", "balance")]}
    drawn = others.unanswerable([FILING], {"KO": "Coca-Cola"}, table, random.Random(0), 25)
    assert {d["kind"] for d in drawn} == {"year not covered", "company not covered", "quarter", "forecast", "line not reported"}
    absent = [d["question"] for d in drawn if d["kind"] == "line not reported"]
    assert absent and not any("inventories" in q or "goodwill" in q for q in absent)
    assert all(d["gold"] == [] for d in drawn)


def test_reviewers_see_neither_the_system_nor_the_verdict():
    gold = [{"ticker": "KO", "fiscal_year": 2023, "filing_id": "KO-FY2023", "value": "4.424E+9", "displayed": "4,424", "unit": "USD"}]
    keys = [{"id": f"q{i}", "group": "statement", "gold": gold} for i in range(6)]
    systems = {"alpha": {k["id"]: {"status": "answered", "answer": "Inventories were $4,424 million."} for k in keys},
               "beta": {k["id"]: {"status": "answered", "answer": "Inventories were $9 million."} for k in keys}}
    shown, sealed = packet.make(keys, {k["id"]: "What were the inventories?" for k in keys}, systems, 8)
    assert len(shown) == 8 and Counter(v["scorer"] for v in sealed.values()) == {"right": 4, "wrong": 4}
    assert not any(word in json.dumps(shown) for word in ("alpha", "beta", "scorer", "q1"))
    assert all(r["mark"] == "" and "sec.gov" in r["filings"] for r in shown)


def test_agreement_leaves_out_unsure_rows():
    sealed = {"1": {"scorer": "right"}, "2": {"scorer": "wrong"}, "3": {"scorer": "right"}}
    out = packet.compare(sealed, {"a": {"1": "right", "2": "right", "3": "unsure"}, "b": {"1": "right", "2": "wrong", "3": ""}})
    assert out["with the scorer"]["a"] == {"rows": 2, "agree": 1, "differ": ["2"]}
    assert out["between reviewers"]["a and b"] == {"rows": 2, "agree": 1, "differ": ["2"]}


def test_compared_lines_come_from_the_filings_and_not_from_a_list():
    """A line nobody put on a list is drawn as readily as total assets."""
    filings = [{**FILING, "filing_id": f"{t}-FY2023", "ticker": t} for t in ("KO", "PEP")]
    table = {f["filing_id"]: [row("Gizmo refurbishment expense", "1,500"), row("Gizmo refurbishment expense, net", "900")] for f in filings}
    lines = sample.shared_lines(filings, table, {f["filing_id"]: 6 for f in filings}, {f["filing_id"]: set() for f in filings})
    assert len(lines[row().statement, "gizmo refurbishment expense"]) == 2


@pytest.mark.parametrize("label, drawn", [("Interest income", False), ("Equity in the income of investees", False), ("Net income (loss)", True),
                                          ("Net cash from operations", True), ("Interest expense", True)])
def test_a_bracket_that_may_be_layout_is_not_drawn(label, drawn):
    assert sample.usable(row(label, "(546)"), 2023) is drawn


def _reader_case():
    table = [row("Interest expense", "(1,527)"), row("Interest income", "907"), row("Interest expense, net of interest income", "620")]
    gold = [{**sample.gold(table[0], FILING, 2023, None)}]
    key = {"id": "h1-statement-001", "group": "statement", "gold": gold}
    tasks, hidden = wording.reader_tasks({key["id"]: key}, [{"id": key["id"], "question": "What did Coca-Cola pay in interest in fiscal 2023?"}],
                                         [FILING], {FILING["filing_id"]: table})
    return key, tasks, hidden


def test_the_reader_sees_rows_and_no_figures():
    _, tasks, _ = _reader_case()
    assert len(tasks[0]["rows"]) == 3 and not any(x in json.dumps(tasks) for x in ("1,527", "1527", "907", "620"))


@pytest.mark.parametrize("labels, kept", [(["Interest expense"], True), (["Interest income"], False), (["Interest expense", "Interest income"], False), ([], False)])
def test_a_question_stays_only_if_the_reader_picks_the_drawn_row_alone(labels, kept):
    key, tasks, hidden = _reader_case()
    picks = [r["n"] for r in tasks[0]["rows"] if r["row"] in labels]
    assert (wording.verdict(key, {tasks[0]["id"]: {"rows": picks}}, hidden) == "") is kept


def test_every_exclusion_has_a_reason():
    assert sample.excluded(row("Interest expense", "(1,527)"), 2023) == ""
    assert sample.excluded(row("Dilutive effect of common share equivalents", "3"), 2023) == "a number of shares"
    assert "layout" in sample.excluded(row("Interest income", "(546)"), 2023)


@pytest.mark.parametrize("label, first, second, clear", [("Accumulated other comprehensive loss", "(7,172)", "(6,422)", False), ("Interest expense", "(1,527)", "(882)", True),
                                                         ("Cash used in financing activities", "(120)", "(127)", False), ("Total assets", "97", "98", True)])
def test_only_pairs_with_one_order_are_compared(label, first, second, clear):
    a, b = (sample.gold(row(label, cell), FILING, 2023, None) for cell in (first, second))
    assert sample.one_order(a, b) is clear


def test_text_answers_are_read_blind_and_counted(tmp_path):
    keys = [{"id": f"t{i}", "group": "text", "gold": [], "passage": "We compete on price."} for i in range(3)]
    answers = {name: {k["id"]: {"question": "How do they compete?", "status": "answered", "answer": "On price [1]."} for k in keys} for name in ("facts", "passages")}
    answers["passages"]["t2"] = {"question": "How do they compete?", "status": "abstained", "answer": "Not found."}
    tasks, sealed = score.text_tasks(keys, answers)
    assert len(tasks) == 5 and not any(name in json.dumps(tasks) for name in ("facts", "passages", "[1]"))
    (tmp_path / "judge").mkdir()
    (tmp_path / "sealed.json").write_text(json.dumps(sealed))
    (tmp_path / "judge" / "verdicts.jsonl").write_text("\n".join(json.dumps({"task": t["task"], "verdict": "right"}) for t in tasks))
    assert len(score.text_verdicts(tmp_path)) == 5


def test_every_heldout_company_has_names_and_no_old_one_is_among_them():
    folder = Path(build.__file__).parent
    listed = {c["ticker"] for c in json.loads((folder / "companies.json").read_text())["companies"]}
    assert listed == set(json.loads((folder / "aliases.json").read_text()))
    assert not listed & {c["ticker"] for c in json.loads((build.REPO / "corpus" / "companies.json").read_text())["companies"]}


@pytest.mark.parametrize("contact", [None, "", "secrag-research example@example.com", "a name without an address"])
def test_nothing_is_downloaded_without_a_contact_address(monkeypatch, tmp_path, contact):
    monkeypatch.setenv("SEC_USER_AGENT", "someone@their-own-address.org")  # as .env would set it
    monkeypatch.setattr(build.corpus, "update", lambda root: pytest.fail("a download was started"))
    with pytest.raises(SystemExit):
        build.download(tmp_path, contact)


def _pair(group, first, second, **more):
    base = {"unit": "USD", "signed": False, "negative": [], "concept": "", "displayed": "", "label": ""}
    return {"id": "x", "group": group, "gold": [{**base, **first}, {**base, **second}], **more}


def _outcome(key, answer):
    return score.judge(key, {"status": "answered", "answer": answer})["outcome"]


def test_fair_answers_are_not_marked_wrong():
    """All of these came from the released system in the dry run and had been marked wrong."""
    assets = _pair("companies", {"ticker": "DIS", "fiscal_year": 2026, "value": "206138000000"}, {"ticker": "WMT", "fiscal_year": 2026, "value": "284668000000"})
    assert _outcome(assets, "Walmart Inc. had more in total assets in fiscal 2026 with $284,668 million compared to Walt Disney Co's $206,138 million [1].") == "right"
    assert _outcome(assets, "Walt Disney Co. had more in total assets in fiscal 2026 with $206,138 million compared to Walmart's $284,668 million.") == "wrong"
    income = _pair("years", {"ticker": "KO", "fiscal_year": 2023, "value": "10703000000"}, {"ticker": "KO", "fiscal_year": 2024, "value": "10649000000"})
    assert _outcome(income, "Coca-Cola's consolidated net income fell by $54 million from fiscal 2023 to fiscal 2024 [3].") == "right"
    assert _outcome(income, "Coca-Cola's consolidated net income rose by $54 million from fiscal 2023 to fiscal 2024 [3].") == "wrong"
    lease = _pair("ambiguous", {"ticker": "WMT", "fiscal_year": 2024, "value": "1487000000"}, {"ticker": "WMT", "fiscal_year": 2024, "value": "725000000"})
    assert _outcome(lease, "Walmart had $1,487 million in operating lease obligations and $725 million in finance lease obligations.") == "right"
    assert _outcome(lease, "Walmart had $1,487 million in lease obligations.") == "wrong"


def test_a_reversed_comparison_of_new_companies_is_caught(monkeypatch):
    from secrag import scope
    monkeypatch.setattr(scope, "aliases", lambda table=dict(scope.aliases()): table)
    score.know_heldout_names()
    k = _pair("companies", {"ticker": "V", "fiscal_year": 2024, "value": "94511000000"}, {"ticker": "IBM", "fiscal_year": 2024, "value": "137175000000"})
    assert _outcome(k, "Visa's total assets of $94,511 million were higher than IBM's $137,175 million in fiscal 2024.") == "wrong"
    assert _outcome(k, "IBM's total assets of $137,175 million were higher than Visa's $94,511 million in fiscal 2024.") == "right"


def test_an_outflow_can_be_said_in_other_words():
    flow = {"id": "x", "group": "statement", "gold": [sample.gold(row("Net cash provided by (used in) investing activities", "(20,421)"), FILING, 2023, None)]}
    assert _outcome(flow, "Its investing activities consumed $20,421 million in cash in fiscal 2023.") == "right"
    assert _outcome(flow, "Its investing activities generated $20,421 million in cash in fiscal 2023.") == "wrong"


def test_both_parts_without_the_percentage_is_unfinished_and_not_wrong():
    k = _pair("calculation", {"ticker": "HD", "fiscal_year": 2024, "value": "8592000000"}, {"ticker": "HD", "fiscal_year": 2024, "value": "96119000000"}, result="8.9389")
    assert _outcome(k, "Lease assets were $8,592 million out of total assets of $96,119 million in fiscal 2024.") == "unfinished"
    assert _outcome(k, "Lease assets of $8,592 million were 11.2% of total assets of $96,119 million in fiscal 2024.") == "wrong"
    assert _outcome(k, "Lease assets were $7,592 million out of total assets of $96,119 million in fiscal 2024.") == "wrong"


def test_results_are_split_by_wording():
    keys = [{"id": "a", "group": "statement", "style": "everyday"}, {"id": "b", "group": "years", "style": "plain"}, {"id": "c", "group": "text"}]
    out = score.summarize(keys, {"a": {"outcome": "wrong"}, "b": {"outcome": "unfinished"}, "c": {"outcome": "right"}})
    assert out["by_wording"] == {"everyday": {"wrong": 1}, "plain": {"unfinished": 1}}
    assert out["supported"]["coverage"]["value"] == 0.5  # an unfinished answer is not an answer


@pytest.mark.parametrize("answer, outcome", [
    ("Its revenue from services was up in fiscal 2024 compared with fiscal 2023 by $1,917 million.", "right"),
    ("Its services revenue increased by 6% in 2024 compared to 2023.", "right"), ("Its services revenue increased by 9% in 2024 compared to 2023.", "wrong"),
    ("Its revenue from services was down in fiscal 2024 compared with fiscal 2023 by $1,917 million.", "wrong"),
    ("Its revenue rose from $90,000 million in fiscal 2023 to $95,400 million in fiscal 2024, an increase of 6%.", "wrong"),
    ("It reported total revenue of $90,000 million in fiscal 2023 (year ended January 31, 2024). It rose by 6% in 2024 compared to 2023.", "wrong"),
    ("It grew by $1,307 million from 2022 to 2023. It increased by 6% in 2024 compared to 2023.", "right"),
])
def test_the_right_change_answers_how_much_it_changed(answer, outcome):
    k = _pair("years", {"ticker": "UNH", "fiscal_year": 2023, "value": "34123000000"}, {"ticker": "UNH", "fiscal_year": 2024, "value": "36040000000"})
    assert _outcome(k, answer) == outcome
