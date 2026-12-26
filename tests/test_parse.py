"""Structured parser: table rendering, Item detection, furniture and relocation."""

import json
from pathlib import Path

import pytest

from secrag.ingest import extract_text
from secrag.parse import ITEM_TITLES, parse_filing

FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())


def _html(meta):
    return (FIXTURES / f"{meta['accession']}.htm").read_text()


def _alnum(text):
    return sum(c.isalnum() for c in text)


@pytest.fixture(scope="module", params=MANIFEST, ids=lambda m: m["filing_id"])
def parsed(request):
    return request.param, parse_filing(_html(request.param))


def test_items_found_in_order_with_text(parsed):
    _, filing = parsed
    assert [s.item for s in filing.sections] == ["", "1", "1A", "7", "8", ""]
    assert all(s.n_chars > 1500 for s in filing.sections if s.item)
    for section in filing.sections[1:-1]:
        assert section.label == f"Item {section.item} - {ITEM_TITLES[section.item]}"


def test_cross_references_do_not_start_sections(parsed):
    _, filing = parsed
    business = [b for b in filing.blocks if b.item == "1"]
    assert any("Item 1A" in b.text for b in business) or any("Item 7" in b.text for b in business)
    assert all(b.order == i for i, b in enumerate(filing.blocks))


def test_hidden_xbrl_and_page_furniture_removed(parsed):
    meta, filing = parsed
    text = "\n".join(b.text for b in filing.blocks)
    assert "c-1" not in text and meta["cik"] not in text
    assert text.count("Table of Contents") <= 1
    assert text.count("Form 10-K | ") <= 1


def test_retains_content(parsed):
    meta, filing = parsed
    ratio = _alnum("".join(b.text for b in filing.blocks)) / _alnum(extract_text(_html(meta)))
    # The only intended losses are the repeated headers and footers.
    assert 0.97 <= ratio <= 1.0


def test_split_cells_are_merged_under_their_years():
    filing = parse_filing(_html(MANIFEST[1]))
    tables = [b for b in filing.blocks if b.kind == "table" and b.item == "7"]
    opex = next(t for t in tables if "Research and development" in t.text)
    lines = opex.text.split("\n")
    assert lines[: opex.header_lines] == [
        "Operating expenses were as follows (dollars in millions):",
        "| 2024 | Change | 2023",
    ]
    assert "Research and development | $51 | 16% | $44" in lines


def _table(rows):
    body = "".join(
        "<tr>" + "".join(f"<td colspan='{w}'>{t}</td>" for t, w in row) + "</tr>" for row in rows
    )
    return f"<html><body><table>{body}</table></body></html>"


def test_negative_values_and_blank_cells_stay_aligned():
    html = _table([
        [("", 3), ("2024", 3), ("2023", 3)],
        [("Interest", 3), ("", 1), ("(1,049", 1), (")", 1), ("$", 1), ("34,550", 2)],
        [("Gain", 3), ("", 3), ("$", 1), ("7", 2)],
        [("Change", 3), ("(4", 2), (")%", 1), ("10", 2), ("%", 1)],
    ])
    lines = parse_filing(html).blocks[0].text.split("\n")
    assert lines == [
        "| 2024 | 2023",
        "Interest | (1,049) | $34,550",
        "Gain |  | $7",
        "Change | (4)% | 10%",
    ]


def test_heading_references_and_toc_links_are_rejected():
    body = "<p>word </p>" * 40
    html = (
        "<div><a href='#a'>Item 1A. Risk Factors</a></div>"
        "<div><b>Item 1. Business</b></div>" + body
        + "<div>Item 7 of this Form 10-K describes results.</div>"
        "<div>Item 8, above</div>"
        "<div id='a'><b>Item 1A. Risk Factors</b></div>" + body
    )
    assert [s.item for s in parse_filing(html).sections] == ["", "1", "1A"]


def test_statements_after_item_15_are_relocated():
    body = "<p>Revenue and cash flow discussion. </p>" * 60
    html = (
        "<div><b>Item 1. Business</b></div>" + body
        + "<div><b>Item 7. Management's Discussion and Analysis</b></div><p>See page 40.</p>"
        "<div><b>Item 8. Financial Statements</b></div><p>See page 90.</p>"
        "<div><b>Item 15. Exhibits</b></div><p>Exhibit list.</p>"
        "<div><b>Management's discussion and analysis</b></div>" + body
        + "<div><b>Notes to consolidated financial statements</b></div>" + body
        + "<div><b>Signatures</b></div><p>Signed.</p>"
    )
    filing = parse_filing(html)
    assert [s.item for s in filing.sections] == ["1", "7", "8", "15", "7", "8", ""]


def test_financial_section_preamble_is_not_given_to_item_16():
    body = "<p>Earnings and cash flow discussion. </p>" * 60
    html = (
        "<div><b>Item 1. Business</b></div>" + body
        + "<div><b>Item 7. Management's Discussion and Analysis</b></div><p>See below.</p>"
        "<div><b>Item 16. Form 10-K Summary</b></div><p>None.</p>"
        "<div><b>FINANCIAL SECTION</b></div><p>Business profile.</p>"
        "<div><b>Management's Discussion and Analysis</b></div>" + body
    )
    filing = parse_filing(html)
    assert [s.item for s in filing.sections] == ["1", "7", "16", "", "7"]


def test_footer_tables_are_dropped():
    pages = "".join(
        f"<p>Page {name} discusses liquidity and capital resources.</p>"
        f"<table><tr><td>2025 Annual Report</td><td>{n}</td></tr></table><hr/>"
        for n, name in enumerate(("one", "two", "three", "four", "five"), 10)
    )
    filing = parse_filing(pages)
    assert [b.kind for b in filing.blocks] == ["text"] * 5


def test_unknown_layout_is_unlabeled():
    filing = parse_filing("<p>Some annual report prose without any headings.</p>")
    assert [(s.item, s.label) for s in filing.sections] == [("", "Unlabeled")]
