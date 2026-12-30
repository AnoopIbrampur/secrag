from eval.heldout import report


def test_figures_leaves_out_citations_dates_and_years():
    answer = "Cisco had $8,910 million at July 26, 2025 in fiscal 2025 [1][3], up 3.5% from $7,508 million [2, 4]."
    assert report.figures(answer) == ["8,910", "3.5", "7,508"]


def test_in_cited_looks_only_at_the_passages_the_answer_cites():
    texts = {"a": "Net income | $13,267 | $10,180", "b": "Comprehensive income | 13,265"}
    sources = [{"n": 1, "id": "a"}, {"n": 2, "id": "b"}]
    assert report.in_cited({"answer": "It was $13,267 million [1].", "sources": sources}, texts) is True
    assert report.in_cited({"answer": "It was $13,265 million [1].", "sources": sources}, texts) is False
    assert report.in_cited({"answer": "It rose [1].", "sources": sources}, texts) is None
    assert report.in_cited({"answer": "It was $13,265 million.", "sources": sources}, texts) is None


def test_a_figure_inside_a_longer_one_does_not_count():
    record = {"answer": "It was $267 million [1].", "sources": [{"n": 1, "id": "a"}]}
    assert report.in_cited(record, {"a": "Net income | $13,267"}) is False
