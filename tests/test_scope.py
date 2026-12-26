import pytest

from secrag import scope


def filing(ticker, company, year, end):
    return {"filing_id": f"{ticker}-FY{year}", "ticker": ticker, "company": company,
            "fiscal_year": year, "period_end": end}


MANIFEST = {"filings": [
    filing("AAPL", "Apple Inc.", 2024, "2024-09-28"),
    filing("AAPL", "Apple Inc.", 2025, "2025-09-27"),
    filing("MSFT", "MICROSOFT CORP", 2025, "2025-06-30"),
    filing("NVDA", "NVIDIA CORP", 2026, "2026-01-25"),
    filing("HD", "HOME DEPOT, INC.", 2024, "2025-02-02"),
    filing("HD", "HOME DEPOT, INC.", 2025, "2026-02-01"),
    filing("CAT", "CATERPILLAR INC", 2025, "2025-12-31"),
]}


@pytest.fixture(autouse=True)
def known(monkeypatch):
    rows = [{"name": "Tesla", "ticker": "TSLA"}, {"name": "Google", "ticker": "GOOGL"},
            {"name": "Target", "ticker": "TGT", "ordinary": True},
            {"name": "Cheniere", "ticker": "LNG", "ordinary_ticker": True}]
    monkeypatch.setattr(scope, "known_companies", lambda: rows)


def run(q, **kw):
    return scope.resolve(q, MANIFEST, **kw)


@pytest.mark.parametrize("question,tickers", [
    ("What was APPLE'S revenue?", ["AAPL"]),
    ("apple research spending", ["AAPL"]),
    ("Home Depot sales", ["HD"]),
    ("CAT revenue", ["CAT"]),
    ("How many iPhone units?", ["AAPL"]),
    ("Compare Microsoft and Apple revenue", ["MSFT", "AAPL"]),
])
def test_companies(question, tickers):
    assert run(question).tickers == tickers


@pytest.mark.parametrize("question", [
    "How much did the cat cost at home?", "What is the HDMI and disk spend?",
    "What is the revenue target?", "What are the LNG volumes?",
])
def test_ordinary_words_are_not_companies(question):
    s = run(question)
    assert s.decision == "clarify" and s.needs_company and "Apple Inc." in s.message
    assert not s.unknown_companies


@pytest.mark.parametrize("question", [
    "What was Tesla's revenue?", "Compare Apple and Tesla revenue in 2025", "What was TSLA revenue?",
    "How is Target Corporation doing?", "Is Apple bigger than Target's business?",
    "What was Verizon's revenue?",  # known alias, not in this manifest
])
def test_unindexed_company_abstains(question):
    s = run(question)
    assert (s.decision, s.reason) == ("abstain", "company_not_in_corpus")
    assert s.unknown_companies and not s.filing_ids


@pytest.mark.parametrize("question,ticker,other", [
    ("How much did Disney pay Comcast for Hulu?", "DIS", "Comcast"),
    ("What is Amazon's Rivian stake worth?", "AMZN", "Rivian"),
])
def test_counterparty_does_not_block_the_indexed_company(monkeypatch, question, ticker, other):
    monkeypatch.undo()
    manifest = {"filings": [filing("DIS", "Walt Disney Co", 2025, "2025-09-27"),
                            filing("AMZN", "AMAZON COM INC", 2025, "2025-12-31")]}
    s = scope.resolve(question, manifest)
    assert (s.decision, s.tickers) == ("ok", [ticker])
    assert other in s.unknown_companies
    assert any(f"{other}" in a and "not indexed" in a for a in s.assumptions)


def test_latest_year_default():
    s = run("What was Apple's revenue?")
    assert s.decision == "ok" and s.years == [2025] and s.filing_ids == ["AAPL-FY2025"]
    assert any("FY 2025" in a for a in s.assumptions)


@pytest.mark.parametrize("question,years", [
    ("Apple revenue in fiscal 2025", [2025]),
    ("Apple revenue FY25", [2025]),
    ("Apple revenue FY2024", [2024]),
    ("Apple revenue in the year ended September 28, 2024", [2024]),
    ("Apple revenue as of September 2024", [2024]),
    ("Apple revenue from 2024 to 2025", [2024, 2025]),
    ("Apple revenue FY24-FY25", [2024, 2025]),
    ("Apple revenue between 2024 and 2025", [2024, 2025]),
    ("How did Apple revenue change from the prior year?", [2024, 2025]),
    ("Apple revenue last year", [2025]),
    ("Home Depot sales for the year ended February 2, 2025", [2024]),
    ("Home Depot sales for the year ended February 1, 2026", [2025]),
    ("NVIDIA revenue for the year ended January 25, 2026", [2026]),
])
def test_years(question, years):
    s = run(question)
    assert (s.decision, s.years) == ("ok", years), s


@pytest.mark.parametrize("question", [
    "How does the Inflation Reduction Act of 2022 affect Apple?",
    "Describe Apple's 2022 Employee Stock Plan",
    "What are Apple's notes due 2030?",
    "What is Apple's carbon goal by 2030?",
    "Did Apple adopt Topic 2023-07?",
    "What did Apple say about October 2023 export rules?",
    "Did Apple spend $2,025 million?",
])
def test_years_that_are_not_periods(question):
    s = run(question)
    assert (s.decision, s.years) == ("ok", [2025]), s


def test_earlier_years_come_from_the_oldest_filing():
    s = run("Apple revenue in 2022")
    assert (s.decision, s.years, s.source_years) == ("ok", [2022], [2024])
    assert s.filing_ids == ["AAPL-FY2024"] and "FY 2024 filing" in s.assumptions[0]


@pytest.mark.parametrize("question", [
    "Apple revenue in 2021", "Apple revenue in 2030", "NVIDIA revenue in 2027",
    "Compare Apple and Microsoft revenue in 2030",
])
def test_period_not_in_corpus(question):
    s = run(question)
    assert (s.decision, s.reason) == ("abstain", "period_not_in_corpus")


def test_all_companies_question_uses_whoever_has_the_year():
    s = run("Which companies grew revenue in 2026?")
    assert s.decision == "ok" and s.filing_ids == ["NVDA-FY2026"] and s.comparison


def test_history_and_forced_ticker():
    history = [{"role": "user", "content": "Apple revenue?"},
               {"role": "assistant", "content": "Microsoft"}]
    assert run("And in 2024?", history=history).tickers == ["AAPL"]
    assert run("What was revenue?", forced_ticker="MSFT").tickers == ["MSFT"]
    assert run("Apple revenue", forced_ticker="MSFT").decision == "clarify"
    assert run("What was revenue?", forced_ticker="ZZZ").decision == "abstain"


@pytest.mark.parametrize("name", [
    "FedEx", "MetLife", "McKesson", "eBay", "3M", "ConocoPhillips", "AstraZeneca", "Cisco",
    "Dell", "Micron", "Toyota", "Palantir", "T-Mobile", "Tesla", "Google", "Comcast", "PayPal",
])
def test_shipped_list_finds_common_spellings(monkeypatch, name):
    monkeypatch.undo()
    assert scope.find_unknown_companies(f"How does it compare with {name} this year?")


@pytest.mark.parametrize("question", [
    "Waste management costs rose", "What did the visa fees cost?", "Sales of $3m",
    "What are the target capital ratios and best buy signals?",
])
def test_shipped_list_leaves_ordinary_text_alone(monkeypatch, question):
    monkeypatch.undo()
    assert scope.find_unknown_companies(question) == []


def test_shipped_company_files():
    import json

    known_rows = json.loads(scope.KNOWN_PATH.read_text())
    assert len(known_rows) > 700
    assert not {r["ticker"] for r in known_rows} & set(scope.aliases())


def focus(question, *tickers):
    return scope.focus_query(question, scope.Scope(tickers=list(tickers)))


@pytest.mark.parametrize("question,tickers,expected", [
    ("What was Apple's research and development expense in fiscal 2025?", ["AAPL"],
     "What was research and development expense?"),
    ("For FY25, what risks did Apple Inc. describe about tariffs?", ["AAPL"],
     "What risks did describe about tariffs?"),
    ("How much cash did AAPL hold as of September 27, 2025?", ["AAPL"],
     "How much cash did hold?"),
    ("What were Apple's total net sales for the year ended September 27, 2025?", ["AAPL"],
     "What were total net sales?"),
    ("What was Apple's effective tax rate (September 28, 2024)?", ["AAPL"],
     "What was effective tax rate?"),
    ("According to its 10-K, how did Home Depot describe seasonal demand last year?", ["HD"],
     "How did describe seasonal demand?"),
    ("In its fiscal 2024 10-K, what supply risks did NVIDIA list?", ["NVDA"],
     "What supply risks did list?"),
    ("What deferred revenue was reported in Microsoft's annual report on Form 10-K?", ["MSFT"],
     "What deferred revenue was?"),
    ("Compare Apple's and Microsoft's research spending in fiscal 2025.", ["AAPL", "MSFT"],
     "Compare research spending."),
    ("How did the gross margin differ between Apple and Microsoft in FY2025?", ["AAPL", "MSFT"],
     "How did the gross margin differ?"),
    ("How did Apple's net sales change from fiscal 2024 to fiscal 2025?", ["AAPL"],
     "How did net sales change?"),
])
def test_focus_query(question, tickers, expected):
    assert focus(question, *tickers) == expected


@pytest.mark.parametrize("kept", [
    "Inflation Reduction Act of 2022", "notes due 2030", "2022 Employee Stock Plan",
])
def test_focus_query_keeps_years_that_are_not_periods(kept):
    out = focus(f"What did Apple say about the {kept} in fiscal 2025?", "AAPL")
    assert kept in out and "Apple" not in out and "2025" not in out


def test_focus_query_keeps_figures_products_and_other_names():
    out = focus("Did Apple's iPhone sales exceed $2,025 million against Tesla?", "AAPL")
    assert "iPhone" in out and "$2,025" in out and "Tesla" in out
    assert "Amazon Web Services" in focus(
        "What was Amazon Web Services operating income in 2025?", "AMZN")


@pytest.mark.parametrize("question", [
    "What was Apple's revenue in fiscal 2025?",
    "Apple 10-K 2025?",
    "Which risks matter most?",
])
def test_focus_query_falls_back_or_leaves_alone(question):
    assert focus(question, "AAPL") == question


def test_focus_query_uses_supplied_company_names():
    s = scope.Scope(tickers=["NWTL"])
    out = scope.focus_query("What is Northwind Tools' warranty policy?", s,
                            {"NWTL": "Northwind Tools Inc."})
    assert out == "What is warranty policy?"


def test_a_named_filing_is_the_only_one_searched():
    s = run("What was Apple's EPS for fiscal 2024, as restated in its fiscal 2025 10-K?")
    assert s.years == [2024, 2025] and s.source_years == [2025]
    s = run("How did Apple's revenue change from fiscal 2024 to fiscal 2025?")
    assert s.source_years == [2024, 2025]
