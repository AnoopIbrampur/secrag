"""Tagged facts, normalized for answering: which company, concept, period, unit and scope.

    python -m secrag.factstore build [--fixtures]

Every record is a figure the company tagged in its own 10-K (inline XBRL). Nothing here is
estimated, and nothing comes from the benchmark. A fact with no dimensions covers the whole
company; one with dimensions covers a segment, product, owner or other part.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from functools import cached_property
from pathlib import Path

from . import paths

VERSION = 3
FIELDS = ("filing_id", "element", "concept", "value", "displayed", "unit", "start", "end",
          "dimensions", "label", "decimals", "scale", "table", "bracketed")
# A table holding all of these for the whole company is that primary statement (any one of each group).
_NET = {"us-gaap:NetIncomeLoss", "us-gaap:ProfitLoss", "us-gaap:NetIncomeLossAvailableToCommonStockholdersBasic"}
_CASH_FLOW = "us-gaap:NetCashProvidedByUsedIn{}Activities"
STATEMENTS = {
    "balance": ({"us-gaap:Assets"}, {"us-gaap:LiabilitiesAndStockholdersEquity"}),
    "income": (_NET, {"us-gaap:IncomeTaxExpenseBenefit"},
               {"us-gaap:EarningsPerShareDiluted", "us-gaap:EarningsPerShareBasic", "us-gaap:EarningsPerShareBasicAndDiluted"}),
    "cash_flow": tuple({_CASH_FLOW.format(k), _CASH_FLOW.format(k) + "ContinuingOperations"}
                       for k in ("Operating", "Investing", "Financing")),
}


@dataclass(frozen=True)
class Fact:
    """One tagged figure. `value` is signed and in whole units."""
    filing_id: str
    element: str                # id of the tag in the filing
    concept: str                # "us-gaap:Assets", or the company's own prefix
    value: Decimal
    displayed: str
    unit: str                   # USD, USD/shares, shares, pure, ...
    start: str | None           # None for a balance on one day
    end: str
    dimensions: tuple = ()
    label: str = ""
    decimals: str = ""
    scale: int = 0
    table: int = -1
    bracketed: bool | None = None   # printed as a negative; None if unknown

    @property
    def id(self) -> str:
        return f"{self.filing_id}#{self.element}"

    @property
    def standard(self) -> bool:
        return self.concept.startswith("us-gaap:")

    @property
    def consolidated(self) -> bool:
        return not self.dimensions

    @cached_property
    def remark(self) -> bool:
        """The figure stands inside the row's name, such as the 5 in "Deposits (includes $5 at fair value)". The name
        belongs to the row's own figures, not to this one."""
        figure = self.displayed.strip("()$ ")
        return figure in self.label and bool(figure) and re.search(rf"(?<![\d.,]){re.escape(figure)}(?!\d|[.,]\d)", self.label) is not None

    @property
    def span(self) -> str:
        """instant | year | quarter | other"""
        if self.start is None:
            return "instant"
        days = (date.fromisoformat(self.end) - date.fromisoformat(self.start)).days
        return "year" if 350 <= days <= 380 else "quarter" if 80 <= days <= 100 else "other"

    @property
    def step(self) -> Decimal:
        """Smallest amount the tagged precision can express; 0 when exact."""
        try:
            return Decimal(1).scaleb(-int(self.decimals))
        except ValueError:
            return Decimal(0)

    def agrees(self, other: "Fact") -> bool:
        """Equal, allowing for one of the two being printed more coarsely."""
        return abs(self.value - other.value) <= max(self.step, other.step) / 2


@dataclass
class Found:
    """The answer to one lookup, or why there is none."""
    fact: Fact | None = None
    conflict: list[Fact] = field(default_factory=list)   # same context, different values
    restated: Fact | None = None                         # a later filing gives another figure


class FactStore:
    def __init__(self, records: list[Fact], filings: list[dict], meta: dict | None = None):
        self.filings = {f["filing_id"]: f for f in filings if f.get("status", "ok") == "ok"}
        self.meta = meta or {}
        self.by_filing: dict[str, list[Fact]] = {}
        for record in records:
            self.by_filing.setdefault(record.filing_id, []).append(record)

    def covers(self, filing_ids: list[str]) -> bool:
        """Every one of these filings carries tagged facts. Older filings do not."""
        return bool(filing_ids) and all(self.by_filing.get(f) for f in filing_ids)

    @cached_property
    def _whole(self) -> dict[tuple, list[Fact]]:
        """(filing, concept, end date) -> whole-company facts for a year or a day."""
        out: dict[tuple, list[Fact]] = {}
        for filing_id, records in self.by_filing.items():
            for f in records:
                if f.consolidated and f.span in ("instant", "year"):
                    out.setdefault((filing_id, f.concept, f.end), []).append(f)
        return out

    @cached_property
    def _years(self) -> dict[str, dict[int, str]]:
        """filing -> {fiscal year: its last day}, for every year the filing reports."""
        out = {}
        for filing_id, filing in self.filings.items():
            last = date.fromisoformat(filing["period_end"])
            years = {filing["fiscal_year"]: filing["period_end"]}
            ends = {}
            for f in self.by_filing.get(filing_id, ()):
                if f.consolidated and f.span == "year":
                    ends[f.end] = ends.get(f.end, 0) + 1
            for end in sorted(ends, key=lambda e: -ends[e]):
                back = round((last - date.fromisoformat(end)).days / 365.25)
                off = abs((last - date.fromisoformat(end)).days - 365.25 * back)
                if 0 < back <= 10 and off <= 10:
                    years.setdefault(filing["fiscal_year"] - back, end)
            out[filing_id] = years
        return out

    @cached_property
    def _faces(self) -> dict[tuple[str, str], int]:
        """(filing, statement) -> its table. The fullest table wins when several qualify."""
        tables: dict[tuple[str, int], list[Fact]] = {}
        for filing_id, records in self.by_filing.items():
            last = self.filings.get(filing_id, {}).get("period_end")
            for f in records:
                if f.table >= 0 and f.consolidated and f.end == last and f.span in ("instant", "year"):
                    tables.setdefault((filing_id, f.table), []).append(f)
        out: dict[tuple[str, str], int] = {}
        for (filing_id, table), records in tables.items():
            concepts = {f.concept for f in records}
            for name, groups in STATEMENTS.items():
                if all(concepts & group for group in groups):
                    best = out.get((filing_id, name))
                    if best is None or len(records) > len(tables[filing_id, best]):
                        out[filing_id, name] = table
        return out

    def on_face(self, fact: Fact, statement: str, remarks: bool = True) -> bool:
        """The same figure is printed on the face of that primary statement. `remarks`: also when it only stands
        inside a row's name there."""
        table = self._faces.get((fact.filing_id, statement))
        return table is not None and any(
            f.table == table and (remarks or not f.remark) and f.agrees(fact) for f in self._whole.get((fact.filing_id, fact.concept, fact.end), ()))

    def period_end(self, filing_id: str, year: int) -> str | None:
        return self._years.get(filing_id, {}).get(year)

    def filing_for(self, ticker: str, year: int, allowed: list[str] | None = None) -> str | None:
        """The filing to read a year from: the year's own, else the earliest one that reports it."""
        found = [(f["fiscal_year"] != year, f["fiscal_year"], fid) for fid, f in self.filings.items()
                 if f["ticker"] == ticker and (allowed is None or fid in allowed)
                 and self.period_end(fid, year)]
        return min(found)[2] if found else None

    def at(self, filing_id: str, concept: str, end: str, instant: bool) -> Found:
        """One concept on one date. The most precise figure wins; real disagreement is reported."""
        records = [f for f in self._whole.get((filing_id, concept, end), ())
                   if (f.start is None) == instant]
        if not records:
            return Found()
        best = min(records, key=lambda f: (f.step, not f.label, -f.scale))
        clash = [f for f in records if not f.agrees(best)]
        return Found(conflict=[best, *clash]) if clash else Found(best)

    def lookup(self, ticker: str, concept: str, year: int, instant: bool,
               allowed: list[str] | None = None) -> Found:
        filing_id = self.filing_for(ticker, year, allowed)
        if filing_id is None:
            return Found()
        found = self.at(filing_id, concept, self.period_end(filing_id, year), instant)
        if found.fact:
            for later in sorted((f for f in self.filings.values() if f["ticker"] == ticker
                                 and f["fiscal_year"] > self.filings[filing_id]["fiscal_year"]),
                                key=lambda f: f["fiscal_year"]):
                end = self.period_end(later["filing_id"], year)
                other = self.at(later["filing_id"], concept, end, instant).fact if end else None
                if other and not other.agrees(found.fact):
                    found.restated = other
        return found

    def url(self, fact: Fact) -> str:
        """The filing on sec.gov, opened at the tagged cell."""
        base = self.filings[fact.filing_id].get("url") or ""
        return f"{base}#{fact.element}" if base and fact.element else base


# --- build and load ---------------------------------------------------------------

# The imports below stay inside the functions: looking facts up needs none of these packages.

def directory(fixtures: bool = False) -> Path:
    from . import store

    return store.INDEX_DIR / "fixtures" / "facts" if fixtures else store.INDEX_DIR / "facts"


def _raw(filing: dict, fixtures: bool) -> bytes | None:
    from . import store
    from .corpus import read_raw

    if fixtures:
        return (store.FIXTURES_DIR / f"{filing['accession']}.htm").read_bytes()
    return read_raw(paths.ROOT / filing["raw_path"])


def normalize(filing_id: str, extracted: list) -> list[Fact]:
    return [Fact(filing_id, x.element, x.concept, Decimal(x.value), x.displayed, x.unit,
                 x.period_start, x.period_end, tuple(sorted(x.dimensions.items())),
                 x.row_label if any(c.isalpha() for c in x.row_label) else "", x.decimals, x.scale, x.table, x.bracketed)
            for x in extracted]


def build(fixtures: bool = False) -> dict:
    from . import facts, store
    from .corpus import atomic_write

    manifest = store.manifest_path(fixtures)
    lines, counts = [], {}
    for filing in store.read_manifest(manifest):
        html = _raw(filing, fixtures)
        if html is None:
            raise SystemExit(f"{filing['filing_id']}: raw filing missing; run python -m secrag.corpus sync")
        records = normalize(filing["filing_id"], facts.extract_facts(html))
        counts[filing["filing_id"]] = len(records)
        lines += [json.dumps([str(getattr(r, k)) if k == "value" else getattr(r, k) for k in FIELDS],
                             ensure_ascii=False) for r in records]
    data = gzip.compress(("\n".join(lines) + "\n").encode("utf-8"), mtime=0)
    meta = {"version": VERSION, "corpus_manifest_sha": hashlib.sha256(manifest.read_bytes()).hexdigest(),
            "facts": len(lines), "sha256": hashlib.sha256(data).hexdigest(),
            "without_facts": sorted(k for k, n in counts.items() if not n)}
    out = directory(fixtures)
    atomic_write(out / "facts.jsonl.gz", data)
    atomic_write(out / "meta.json", (json.dumps(meta, indent=2) + "\n").encode("utf-8"))
    return meta


def load(fixtures: bool = False) -> FactStore:
    """Raises store.IndexMissing or store.IndexStale, like the search index."""
    from . import store

    folder, manifest = directory(fixtures), store.manifest_path(fixtures)
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        data = (folder / "facts.jsonl.gz").read_bytes()
    except (OSError, ValueError) as error:
        raise store.IndexMissing(f"no fact store in {folder}") from error
    if meta.get("version") != VERSION or hashlib.sha256(data).hexdigest() != meta["sha256"]:
        raise store.IndexStale("the fact store is damaged or from another version")
    if meta["corpus_manifest_sha"] != hashlib.sha256(manifest.read_bytes()).hexdigest():
        raise store.IndexStale("the fact store does not match the corpus manifest")
    records = []
    for line in gzip.decompress(data).decode("utf-8").split("\n"):
        if not line:
            continue
        row = dict(zip(FIELDS, json.loads(line)))
        row["value"] = Decimal(row["value"])
        row["dimensions"] = tuple(tuple(d) for d in row["dimensions"])
        records.append(Fact(**row))
    return FactStore(records, store.read_manifest(manifest), meta)


def as_dict(fact: Fact) -> dict:
    return {**asdict(fact), "value": str(fact.value), "dimensions": dict(fact.dimensions)}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="secrag.factstore")
    parser.add_argument("command", choices=["build"])
    parser.add_argument("--fixtures", action="store_true")
    print(json.dumps(build(parser.parse_args(argv).fixtures), indent=2))


if __name__ == "__main__":
    main()
