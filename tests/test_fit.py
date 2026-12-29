import pytest

from secrag import fit
from secrag.scope import Scope

MONEY, SHARE, COUNT = {"money"}, {"per_share"}, {"shares"}


@pytest.mark.parametrize("question, kinds", [
    ("What was Pfizer's revenue in 2025?", MONEY),
    ("How much did Intel spend on research last year?", MONEY),
    ("Whose operating profit was larger in 2024, Ford's or GM's?", MONEY),
    ("Tell me Boeing's total debt for fiscal 2023", MONEY),
    ("Boeing total debt 2023", MONEY),
    ("What did Boeing pay in dividends in 2024?", MONEY),
    ("How did Ford and GM compare on inventories in 2024?", MONEY),
    ("What were Oracle's earnings per diluted share?", SHARE),
    ("How much did Oracle pay out per share in dividends?", SHARE),
    ("What was Oracle's EPS on its basic share count?", SHARE),
    ("Was net income larger at Ford or at GM in 2024?", MONEY),
    ("How many shares did Oracle buy back in 2024?", COUNT),
    ("How many shares of common stock were outstanding?", COUNT),
])
def test_the_kind_of_amount_a_question_asks_for(question, kinds):
    assert fit.asked_kinds(question) == kinds


@pytest.mark.parametrize("question", [
    "What was Oracle's effective tax rate in 2025?",
    "How much of Oracle's revenue came from outside the US?",
    "What share of Oracle's sales came from cloud services?",
    "How did Oracle's revenue change in 2025?",
    "By how much did Oracle's net income grow in 2025?",
    "What was Oracle's gross margin?",
])
def test_an_amount_or_a_percentage_can_answer(question):
    assert {"money", "percent"} <= fit.asked_kinds(question)


@pytest.mark.parametrize("question", [
    "What does Oracle say about its tax disputes?",
    "Why did Oracle's operating income fall in 2025?",
    "What drove the increase in Oracle's cost of sales?",
    "How does Oracle recognize revenue from subscriptions?",
    "What are Oracle's main sources of cash?",
    "What are the main risks to Oracle's revenue?",
    "Describe Oracle's debt covenants.",
    "Which segment contributed most to Oracle's revenue growth?",
    "What factors affect Oracle's income tax expense?",
    "How is goodwill tested for impairment at Oracle?",
    "Does Oracle hedge its foreign currency sales?",
    "Who audits Oracle's financial statements?",
    "What is Oracle's policy on dividends?",
    "What restrictions apply to Oracle's borrowings?",
    "When does Oracle's largest debt issue mature?",
    "What did Oracle say about future capital expenditures?",
    "How many employees does Oracle have?",
    "Summarize how Oracle's investments are valued.",
    "What reason did Oracle give for lower sales?",
    "Is Oracle's revenue seasonal?",
])
def test_questions_for_an_explanation_need_no_amount(question):
    assert fit.asked_kinds(question) is None


@pytest.mark.parametrize("question, years, needed", [
    ("How did sales move from fiscal 2021 to fiscal 2024?", [2021, 2022, 2023, 2024], [2021, 2024]),
    ("What were sales in 2021, 2022 and 2024?", [2021, 2022, 2024], [2021, 2022, 2024]),
    ("What were sales in FY21, FY22 and FY23?", [2021, 2022, 2023], [2021, 2022, 2023]),
    ("What were sales each year from 2021 to 2024?", [2021, 2022, 2023, 2024], [2021, 2022, 2023, 2024]),
    ("What were 2023 sales, as restated in the 2024 10-K?", [2023, 2024], [2023]),
    ("How did 2024 sales compare with the prior year?", [2023, 2024], [2023, 2024]),
])
def test_only_the_years_asked_about_need_a_figure(question, years, needed):
    assert fit.asked_years(question, years) == needed


def figure(kind="money", year=None, tickers=("AAA",), labels=(), context=(), calculated=False):
    return fit.Figure(0, kind, year, set(tickers), set(labels), set(context), calculated)


ONE = Scope(tickers=["AAA"], years=[2024])
TWO = Scope(tickers=["AAA", "BBB"], years=[2024], comparison=True)
YEARS = Scope(tickers=["AAA"], years=[2023, 2024], comparison=True)


def failed(question, scope, figures, claims=("AAA had it.",)):
    problem = fit.check(question, scope, list(claims), figures)
    return problem and problem[0]


def test_an_amount_question_needs_an_amount():
    q = "What was AAA's equity in 2024?"
    assert failed(q, ONE, [figure("shares")]) == "wrong_kind"
    assert failed(q, ONE, [figure("percent")]) == "wrong_kind"
    assert failed(q, ONE, []) == "wrong_kind"
    assert failed(q, ONE, [figure("shares"), figure()]) is None
    assert failed("Why did AAA's equity fall?", ONE, []) is None


def test_every_company_and_year_needs_a_figure_of_that_kind():
    q = "Whose revenue was larger in 2024, AAA's or BBB's?"
    assert failed(q, TWO, [figure()]) == "incomplete"
    assert failed(q, TWO, [figure(), figure("shares", tickers=["BBB"])]) == "incomplete"
    assert failed(q, TWO, [figure(), figure(tickers=["BBB"])]) is None
    q = "What was AAA's revenue in 2023 and in 2024?"
    assert failed(q, YEARS, [figure(year=2024), figure(year=2022)]) == "incomplete"
    assert failed(q, YEARS, [figure(year=2024), figure(year=2023)]) is None
    assert failed(q, YEARS, [figure(year=2024), figure()]) is None  # an undated figure may be the other year


def test_two_years_must_be_the_same_item():
    q = "What was AAA's capital spending in 2023 and in 2024?"
    pair = [figure(year=2023, labels=["Net cash used in investing"]),
            figure(year=2024, labels=["Purchases of property and equipment"])]
    assert failed(q, YEARS, pair) == "incomplete"
    pair[0].labels = {"Purchase of property"}
    assert failed(q, YEARS, pair) is None
    pair[0].labels = set()  # prose has no row label to compare
    assert failed(q, YEARS, pair) is None


def test_a_calculated_or_percentage_change_answers_how_much_it_moved():
    q = "By how much did AAA's revenue move from 2023 to 2024?"
    assert failed(q, YEARS, [figure(calculated=True)]) is None
    assert failed("How did AAA's revenue change from 2023 to 2024?", YEARS, [figure("percent", 2024)]) is None
    assert failed("What was AAA's revenue in 2023 and in 2024?", YEARS, [figure(calculated=True)]) == "wrong_kind"
    # asking for both amounts is not answered by a percentage
    assert failed("Did AAA's costs go up or down from 2023 to 2024, and from what to what?", YEARS,
                  [figure("percent", 2024)]) == "wrong_kind"


def test_part_of_the_company_or_year_is_not_the_whole():
    q = "What was AAA's gross profit in 2024?"
    assert failed(q, ONE, [figure(context=["quarter"])]) == "wrong_context"
    assert failed(q, ONE, [figure(context=["quarter"]), figure()]) is None
    assert failed("What was AAA's gross profit in the third quarter?", ONE, [figure(context=["quarter"])]) is None


@pytest.mark.parametrize("text, missing", [
    ("BBB's operating income is not provided in the sources.", True),
    ("The sources do not contain a figure for 2026.", True),
    ("The specific amount is not explicitly listed in the provided sources.", True),
    ("AAA does not include leases in its total debt of $5 million.", False),
    ("Revenue was not affected by the acquisition.", False),
    ("Net sales, not including returns, were $5 million.", False),
    ("No dividends were declared in 2024.", False),
])
def test_an_admission_that_the_figure_is_missing(text, missing):
    assert fit.admits_missing(text) is missing


def test_contexts_come_from_labels_headings_and_section_titles():
    assert fit.contexts("Gross profit", "| First Quarter | Second Quarter", "", {}) == {"quarter"}
    assert fit.contexts("Sales", "", "", {"subsection": "21. Spin-off and discontinued operations"}) == {"discontinued"}
    assert fit.contexts("Sales, excluding discontinued operations", "", "", {}) == set()
    assert fit.contexts("Investing", "", "", {"item": "15", "subsection": "Condensed Statements of Cash Flows"}) \
        == {"parent_only"}
    assert fit.contexts("Investing", "", "", {"item": "15", "subsection": "Consolidated Statements of Cash Flows"}) \
        == set()


def test_checks_can_be_turned_off_one_by_one():
    assert fit.check("What was AAA's equity?", ONE, ["x"], [figure("shares")], ("incomplete",)) is None


def test_the_message_names_the_company():
    problem = fit.check("Whose revenue was larger in 2024, AAA's or BBB's?", TWO, ["x"], [figure()],
                        names={"BBB": "Bee Corp"})
    assert problem == ("incomplete", "No matching figure was found for Bee Corp.")
