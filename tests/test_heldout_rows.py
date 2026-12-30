"""Where the answer key finds the statements of a filing. The cases are layouts met in the held-out filings, with made-up figures."""

from secrag import parse
from eval.heldout import rows


def _table(order, *lines, item="8", under="", head=1):
    return parse.Block("table", "\n".join(lines), item, under, order, head)


def _text(order, text, item="8", under="", kind="text"):
    return parse.Block(kind, text, item, under, order, 0)


BODY = ("| 2025 | 2024", *(f"Line {n} | {n}00 | {n}50" for n in range(1, 10)))


def test_a_date_line_does_not_hide_the_title_of_a_statement():
    dates = "December 31, 2025 and 2024"
    blocks = [_text(1, "CONSOLIDATED BALANCE SHEETS", kind="heading"), _text(2, dates, kind="heading"), _table(3, *BODY, under=dates)]
    blocks += [_table(n, *BODY, under="Note 1") for n in range(4, 15)]
    found = list(rows.statement_tables(blocks))
    assert rows.statement_of(found[0][1]) == "balance" and {rows.statement_of(c) for _, c in found[1:]} == {""}


def test_statements_outside_item_8_are_read_from_the_first_full_one_on():
    title = "Consolidated Statement of Income"
    blocks = [_table(1, "| 2025 | 2024", "Sales | 5 | 4", item="7", under=title), _text(2, "See page 55."), _text(3, title, item="14"),
              _table(4, *BODY, item="14", under="Audit Matters"), _table(5, *BODY, item="14", under="Note 1")]
    assert [(b.order, rows.statement_of(c)) for b, c in rows.statement_tables(blocks)] == [(4, "income"), (5, "")]


def test_a_filing_without_statements_gives_no_rows():
    assert not list(rows.statement_tables([_table(1, *BODY, under="Schedule II"), _text(2, "Incorporated by reference.")]))
