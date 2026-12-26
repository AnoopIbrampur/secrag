"""Structure-aware chunking: boundaries, overlap, table headers, determinism."""

import json
from pathlib import Path

import pytest

from secrag.chunk import _estimate_tokens, chunk_filing_v2, context_header
from secrag.parse import PARSER_VERSION, Block, ParsedFiling, Section, parse_filing

FIXTURES = Path(__file__).parent / "fixtures"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())


def _parse(meta):
    return parse_filing((FIXTURES / f"{meta['accession']}.htm").read_text())


@pytest.fixture(scope="module", params=MANIFEST, ids=lambda m: m["filing_id"])
def chunked(request):
    parsed = _parse(request.param)
    return request.param, parsed, chunk_filing_v2(request.param, parsed)


def _filing(blocks):
    for i, block in enumerate(blocks):
        block.order = i
    return ParsedFiling(blocks, [Section(blocks[0].item, "label", 0, len(blocks) - 1)])


def test_ids_and_metadata(chunked):
    meta, _, chunks = chunked
    assert [c.id for c in chunks] == [f"{meta['accession']}:{n:04d}" for n in range(len(chunks))]
    md = chunks[-1].metadata
    for key in ("filing_id", "ticker", "company", "period_end", "filing_date", "form",
                "accession", "url", "section", "item", "subsection", "kind"):
        assert key in md
    assert md["fiscal_year"] == meta["fiscal_year"] and isinstance(md["fiscal_year"], int)
    assert md["parser_version"] == PARSER_VERSION
    assert len(md["content_sha"]) == 12


def test_never_crosses_items(chunked):
    _, parsed, chunks = chunked
    by_item = {}
    for block in parsed.blocks:
        by_item.setdefault(block.item, []).append(block.text)
    for chunk in chunks:
        source = "\n".join(by_item[chunk.metadata["item"]])
        assert all(line in source for line in chunk.text.split("\n") if line)


def test_every_block_reaches_a_chunk(chunked):
    _, parsed, chunks = chunked
    everything = "\n".join(c.text for c in chunks)
    for block in parsed.blocks:
        assert all(line in everything for line in block.text.split("\n"))


def test_deterministic(chunked):
    meta, parsed, chunks = chunked
    assert chunk_filing_v2(meta, _parse(meta)) == chunks


def test_table_chunk_keeps_row_with_years():
    meta = MANIFEST[1]
    chunks = chunk_filing_v2(meta, _parse(meta))
    hit = [c for c in chunks if "Research and development | $51 | 16% | $44" in c.text]
    assert len(hit) == 1
    assert "| 2024 | Change | 2023" in hit[0].text
    assert hit[0].metadata["kind"] == "table"


def test_overlap_carries_whole_sentences():
    sentences = [f"Sentence number {i} describes the business." for i in range(80)]
    blocks = [Block("text", " ".join(sentences[i : i + 4]), "1") for i in range(0, 80, 4)]
    chunks = chunk_filing_v2(MANIFEST[0], _filing(blocks), size=600, overlap=120)
    assert len(chunks) > 3
    for previous, current in zip(chunks, chunks[1:]):
        carried = current.text.split("\n")[0]
        assert carried.startswith("Sentence number") and carried.endswith(".")
        assert previous.text.endswith(carried) and len(carried) <= 120
        assert len(current.text) <= 600


def test_large_table_repeats_header_and_stays_in_budget():
    rows = [f"Line item {i} | ${i},123,456 | (1,{i:03d}) | 12.5%" for i in range(200)]
    table = Block("table", "\n".join(["(in millions)", "| 2024 | 2023 | Change", *rows]), "8",
                  header_lines=2)
    chunks = chunk_filing_v2(MANIFEST[0], _filing([table]))
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.text.startswith("(in millions)\n| 2024 | 2023 | Change\nLine item")
        assert _estimate_tokens(chunk.text) <= 470
    body = [line for c in chunks for line in c.text.split("\n")[2:]]
    assert body == rows


def test_text_table_split_keeps_rows_once_and_in_order():
    rows = [f"Product {i} | Treatment of an advanced condition number {i} | Approved"
            for i in range(60)]
    html = "<table>" + "".join(
        "<tr>" + "".join(f"<td>{c}</td>" for c in line.split(" | ")) + "</tr>"
        for line in ["Name | Indication | Status", *rows]
    ) + "</table>"
    parsed = parse_filing(html)
    assert parsed.blocks[0].header_lines == 1
    chunks = chunk_filing_v2(MANIFEST[0], parsed)
    assert len(chunks) > 1
    assert all(c.text.startswith("Name | Indication | Status\n") for c in chunks)
    assert [line for c in chunks for line in c.text.split("\n")[1:]] == rows


def test_tall_header_overflow_keeps_original_order():
    head = ["(in millions)", *[f"spanner line {i} " + "word " * 40 for i in range(6)],
            "| 2024 | 2023"]
    rows = [f"Row {i} | {i} | {i}" for i in range(100)]
    table = Block("table", "\n".join(head + rows), "8", header_lines=len(head))
    chunks = chunk_filing_v2(MANIFEST[0], _filing([table]))
    seen = []
    for chunk in chunks:
        lines = chunk.text.split("\n")
        assert lines[0] == "(in millions)" and "| 2024 | 2023" in lines
        seen += [line for line in lines if line.startswith(("spanner", "Row"))]
    expected = [line for line in head + rows if line.startswith(("spanner", "Row"))]
    assert list(dict.fromkeys(seen)) == expected


def test_over_long_sentence_is_split_without_loss():
    words = " ".join(f"word{i}" for i in range(900))
    chunks = chunk_filing_v2(MANIFEST[0], _filing([Block("text", words, "1")]))
    assert all(len(c.text) <= 1400 and _estimate_tokens(c.text) <= 470 for c in chunks)
    assert " ".join(c.text for c in chunks).split() == words.split()


def test_context_header():
    md = {"company": "Apple Inc.", "ticker": "AAPL", "form": "10-K", "fiscal_year": 2025,
          "item": "7", "section": "Item 7 - Management's Discussion and Analysis",
          "subsection": "Research and Development"}
    assert context_header(md) == (
        "Apple Inc. (AAPL) 10-K fiscal year 2025, "
        "Item 7 - Management's Discussion and Analysis, Research and Development"
    )
    assert context_header({**md, "item": "", "subsection": ""}) == \
        "Apple Inc. (AAPL) 10-K fiscal year 2025"
