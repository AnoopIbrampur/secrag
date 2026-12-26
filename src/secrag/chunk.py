"""Split extracted 10-K text into retrieval chunks with citation metadata.

10-Ks are organized into numbered "Items" (Item 1 Business, Item 1A Risk
Factors, Item 7 MD&A, ...). We detect those headers so every chunk knows which
section it came from, then sliding-window within each section. The section label
plus company/date/URL travel with each chunk — that metadata is what powers
citations and the retrieval-precision metric in the eval harness.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from . import config
from .parse import PARSER_VERSION

# Matches "Item 1.", "Item 1A.", "Item 7A" etc. at the start of a line.
_ITEM_RE = re.compile(r"(?im)^\s*item\s+(\d{1,2}[A-Z]?)\.?\s*([^\n]{0,80})")


@dataclass
class Chunk:
    id: str
    text: str
    metadata: dict = field(default_factory=dict)


def _split_sections(text: str) -> list[tuple[str, str]]:
    """Split text into (section_label, section_text) on 10-K Item headers.

    Falls back to a single "full" section if no Item headers are found.
    """
    matches = list(_ITEM_RE.finditer(text))
    if not matches:
        return [("Document", text)]

    sections: list[tuple[str, str]] = []
    # Preamble before the first Item header (cover page, etc.).
    if matches[0].start() > 0:
        sections.append(("Cover", text[: matches[0].start()]))

    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        item_num = m.group(1).upper()
        title = re.sub(r"\s+", " ", m.group(2)).strip(" .")
        label = f"Item {item_num}" + (f" — {title}" if title else "")
        sections.append((label, text[m.start() : end]))
    return sections


def _window(text: str, size: int, overlap: int) -> list[str]:
    """Sliding character window, preferring to break on whitespace."""
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []

    chunks: list[str] = []
    start = 0
    step = size - overlap
    while start < len(text):
        end = start + size
        piece = text[start:end]
        # Try not to cut mid-word: back up to the last newline/space.
        if end < len(text):
            brk = max(piece.rfind("\n"), piece.rfind(". "))
            if brk > size // 2:
                piece = piece[: brk + 1]
                end = start + brk + 1
        piece = piece.strip()
        if piece:
            chunks.append(piece)
        start = end if end > start else start + step
    return chunks


def chunk_filing(meta: dict, text: str) -> list[Chunk]:
    """Produce chunks for one filing, carrying citation metadata on each."""
    chunks: list[Chunk] = []
    idx = 0
    for label, section_text in _split_sections(text):
        for piece in _window(section_text, config.CHUNK_SIZE, config.CHUNK_OVERLAP):
            chunk_id = f"{meta['ticker']}_{meta['filing_date']}_{idx}"
            chunks.append(
                Chunk(
                    id=chunk_id,
                    text=piece,
                    metadata={
                        "ticker": meta["ticker"],
                        "company": meta["company"],
                        "filing_date": meta["filing_date"],
                        "form": meta["form"],
                        "section": label,
                        "url": meta["url"],
                        "accession": meta["accession"],
                    },
                )
            )
            idx += 1
    return chunks


# --------------------------------------------------------------------------- v2
# Structure-aware chunking over ``parse.ParsedFiling``. The functions above are
# the frozen baseline and must keep their behavior.

# bge-small reads 512 tokens: leave 40 for the context header and 2 specials.
_TOKEN_BUDGET = 512 - 40 - 2
_TINY_TABLE = 200
_TOKEN_RE = re.compile(r"[A-Za-z]+|\d+|[^A-Za-z\d\s]")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"\u201c(\u2022])|(?<=[.!?][\"\u201d])\s+")


def _estimate_tokens(text: str) -> int:
    """Cheap upper-leaning estimate of WordPiece tokens."""
    total = 0
    for run in _TOKEN_RE.findall(text):
        if run[0].isdigit():
            total += (len(run) + 1) // 2
        else:
            # Capitalised words (names, products, places) split more often.
            total += 1 + (len(run) - 1) // (4 if run[0].isupper() else 7)
    return total


def _fits(text: str, size: int) -> bool:
    return len(text) <= size and _estimate_tokens(text) <= _TOKEN_BUDGET


def _split_words(text: str, size: int) -> list[str]:
    pieces, current = [], ""
    for word in text.split():
        # An unbroken run longer than a whole chunk has to be cut.
        for part in (word[i : i + size // 4] for i in range(0, len(word), size // 4)):
            candidate = f"{current} {part}".strip()
            if current and not _fits(candidate, size):
                pieces.append(current)
                candidate = part
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def _split_paragraph(text: str, size: int) -> list[str]:
    """Keep a paragraph whole, or split an over-long one at sentence ends."""
    if _fits(text, size):
        return [text]
    pieces, current = [], ""
    for sentence in _SENTENCE_RE.split(text):
        for part in [sentence] if _fits(sentence, size) else _split_words(sentence, size):
            candidate = f"{current} {part}".strip()
            if current and not _fits(candidate, size):
                pieces.append(current)
                candidate = part
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def _tail_sentences(text: str, overlap: int) -> list[str]:
    """Trailing whole sentences of ``text``, at most ``overlap`` characters."""
    tail: list[str] = []
    last_paragraph = text.rsplit("\n", 1)[-1]
    for sentence in reversed(_SENTENCE_RE.split(last_paragraph)):
        if len(" ".join([sentence, *tail])) > overlap or not sentence.rstrip("\"\u201d)").endswith(
            (".", "!", "?")
        ):
            break
        tail.insert(0, sentence)
    return tail


def _split_table(caption: str, text: str, header_lines: int, size: int) -> list[str]:
    """Whole table if it fits, else row groups that repeat caption and header."""
    lines = text.split("\n")
    head = ([caption] if caption else []) + lines[:header_lines]
    body = lines[header_lines:]
    whole = "\n".join(head + body)
    if _estimate_tokens(whole) <= _TOKEN_BUDGET:
        return [whole]
    # A very tall header would crowd out the rows. Repeat only the caption and
    # the column header; the lines between become ordinary rows, in order.
    while head and _estimate_tokens("\n".join(head)) > _TOKEN_BUDGET // 2:
        body.insert(0, head.pop(-2 if len(head) > 2 else 0))
    prefix = "\n".join(head)
    room = _TOKEN_BUDGET - _estimate_tokens(prefix)
    pieces, rows, used = [], [], 0
    for line in body:
        cost = _estimate_tokens(line)
        parts = [line]
        if cost > room:  # a single over-budget row is split between words
            parts, current = [], ""
            for word in line.split():
                if current and _estimate_tokens(f"{current} {word}") > room:
                    parts.append(current)
                    current = word
                else:
                    current = f"{current} {word}".strip()
            parts.append(current)
        for part in parts:
            cost = _estimate_tokens(part)
            if rows and used + cost > room:
                pieces.append("\n".join(head + rows))
                rows, used = [], 0
            rows.append(part)
            used += cost
    if rows:
        pieces.append("\n".join(head + rows))
    return pieces


def _item_chunks(blocks: list, size: int, overlap: int) -> list[tuple[str, str, str]]:
    """(text, subsection, kind) for the blocks of one contiguous Item run."""
    out: list[tuple[str, str, str]] = []
    pending: list[tuple[str, str, bool]] = []  # (paragraph, subsection, is_heading)
    carry: list[str] = []  # overlap sentences from the previous text chunk

    def assemble(paragraphs: list[str]) -> str:
        """Join paragraphs behind as much of the carried overlap as fits."""
        body = "\n".join(paragraphs)
        for start in range(len(carry)):
            candidate = " ".join(carry[start:]) + "\n" + body
            if _fits(candidate, size):
                return candidate
        return body

    def fits_with(paragraph: str) -> bool:
        """Whether the pending chunk, overlap included, can take ``paragraph``."""
        body = "\n".join([p for p, _, _ in pending] + [paragraph])
        return _fits(f"{' '.join(carry)}\n{body}" if carry else body, size)

    def flush() -> None:
        nonlocal carry
        if not pending:
            return
        text = assemble([p for p, _, _ in pending])
        subsection = next((s for _, s, head in pending if not head), pending[0][1])
        out.append((text, subsection, "text"))
        carry = _tail_sentences(pending[-1][0], overlap)
        pending.clear()

    for block in blocks:
        if block.kind == "table":
            # A short lead-in (usually a heading) travels with the table.
            lead = "\n".join(p for p, _, _ in pending)
            caption = ""
            if pending and len(lead) <= 200 and all(h for _, _, h in pending):
                caption = lead
                pending.clear()
            flush()
            pieces = _split_table(caption, block.text, block.header_lines, size)
            previous = out[-1] if out else None
            if (
                previous
                and previous[2] == "table"
                and len(pieces) == 1
                and len(previous[0]) <= _TINY_TABLE
                and len(pieces[0]) <= _TINY_TABLE
            ):
                out[-1] = (f"{previous[0]}\n\n{pieces[0]}", previous[1], "table")
            else:
                out.extend((piece, block.subsection, "table") for piece in pieces)
            continue
        heading = block.kind == "heading"
        # Splitting leaves room for the overlap carried into the next piece.
        for paragraph in _split_paragraph(block.text, size - overlap):
            if pending and not fits_with(paragraph):
                # Do not strand headings at the end of a chunk.
                moved: list[tuple[str, str, bool]] = []
                while len(pending) > 1 and pending[-1][2]:
                    moved.insert(0, pending.pop())
                flush()
                pending.extend(moved)
            elif pending and heading and not pending[-1][2]:
                if len(assemble([p for p, _, _ in pending])) > size * 0.6:
                    flush()
            if pending and not fits_with(paragraph):
                flush()
            pending.append((paragraph, block.subsection, heading))
    flush()
    return out


def chunk_filing_v2(meta: dict, parsed, size: int = 1400, overlap: int = 200) -> list[Chunk]:
    """Chunk a parsed filing without crossing Item boundaries."""
    blocks = parsed.blocks
    chunks: list[Chunk] = []
    start = 0
    while start < len(blocks):
        item = blocks[start].item
        end = start
        while end < len(blocks) and blocks[end].item == item:
            end += 1
        section = next(s.label for s in parsed.sections if s.start <= start <= s.end)
        for text, subsection, kind in _item_chunks(blocks[start:end], size, overlap):
            metadata = {
                key: meta[key]
                for key in (
                    "filing_id", "ticker", "company", "period_end",
                    "filing_date", "form", "accession", "url",
                )
            }
            metadata.update(
                fiscal_year=int(meta["fiscal_year"]),
                section=section,
                item=item,
                subsection=subsection,
                kind=kind,
                parser_version=PARSER_VERSION,
                content_sha=hashlib.sha256(text.encode("utf-8")).hexdigest()[:12],
            )
            chunks.append(Chunk(f"{meta['accession']}:{len(chunks):04d}", text, metadata))
        start = end
    return chunks


def context_header(metadata: dict) -> str:
    """One-line provenance string, kept apart from ``Chunk.text``."""
    parts = [
        f"{metadata['company']} ({metadata['ticker']}) {metadata['form']} "
        f"fiscal year {metadata['fiscal_year']}"
    ]
    if metadata.get("item"):
        parts.append(metadata["section"])
    subsection = metadata.get("subsection", "")
    if subsection:
        parts.append(subsection[:60].rstrip())
    return ", ".join(parts)


def chunk_all() -> list[Chunk]:
    """Chunk every filing in the filings directory."""
    all_chunks: list[Chunk] = []
    for meta_path in sorted(config.FILINGS_DIR.glob("*.meta.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        text = (config.FILINGS_DIR / f"{meta['ticker']}_{meta['filing_date']}.txt").read_text(
            encoding="utf-8"
        )
        filing_chunks = chunk_filing(meta, text)
        all_chunks.extend(filing_chunks)
        print(f"  {meta['ticker']} {meta['filing_date']}: {len(filing_chunks)} chunks")
    return all_chunks


if __name__ == "__main__":
    chunks = chunk_all()
    print(f"\nTotal: {len(chunks)} chunks from filings in {config.FILINGS_DIR}")
    if chunks:
        sample = chunks[len(chunks) // 2]
        print(f"\nSample chunk [{sample.id}] section={sample.metadata['section']!r}:")
        print(sample.text[:300])
