"""Rows and sentences used to rank passages."""

from secrag import units

BALANCE = {"kind": "table", "subsection": "CONSOLIDATED BALANCE SHEETS", "section": "Item 8"}
TABLE = """CONSOLIDATED BALANCE SHEETS
| September 28, 2024 | September 30, 2023
Current assets:
Cash and cash equivalents | $29,943 | $29,965
Total current assets | 152,987 | 143,566
Total assets | $364,980 | $352,583"""


def test_rows_keep_their_heading_and_leave_out_values_and_column_headings():
    got = units.split(TABLE, BALANCE)
    assert "CONSOLIDATED BALANCE SHEETS: Current assets: Cash and cash equivalents" in got
    assert "CONSOLIDATED BALANCE SHEETS: Current assets: Total current assets" in got
    # A total closes its group.
    assert "CONSOLIDATED BALANCE SHEETS: Total assets" in got
    assert not any("29,943" in u or "September" in u for u in got)


def test_sentences_carry_their_section_title():
    got = units.split("We lease 40 sites. Most leases end by 2030.\nNo site is material.",
                      {"kind": "text", "subsection": "Properties", "section": "Item 2"})
    assert got == ["Properties: We lease 40 sites.", "Properties: Most leases end by 2030.",
                   "Properties: No site is material."]


def test_units_are_unique_and_never_empty():
    assert units.split("Goodwill | 5\nGoodwill | 7", {"kind": "table"}) == ["Goodwill"]
    assert units.split("12 | 13", {"kind": "table", "section": "Item 8"}) == ["Item 8: 12 | 13"]
