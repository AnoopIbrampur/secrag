"""Tie each figure in a model's answer to the tagged cell it came from.

`grounding` shows that a figure is printed in a cited passage. That does not say what the figure
measures. The filing does: nearly every figure in it is tagged with a concept, a period and the
part of the company it covers. Here the figures of an answer are matched to those tags, so that two
sides of a comparison can be required to measure the same thing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from . import fit, resolve
from .factstore import Fact, FactStore

_LEGAL = re.compile(r"(?<!^)(?=[A-Z][a-z])")
# Dimensions that split the company itself. Others split a line by loan, asset class or position in a statement.
_SPLITS = {"StatementBusinessSegmentsAxis", "SubsegmentsAxis", "ProductOrServiceAxis", "StatementGeographicalAxis",
           "ConsolidationItemsAxis", "LegalEntityAxis", "MajorCustomersAxis", "ConcentrationRiskByTypeAxis"}
# Members that name no part of the business: the parent's share of a total, for example.
_WHOLE = {"us-gaap:ParentMember", "us-gaap:RetainedEarningsMember", "us-gaap:CommonStockMember",
          "us-gaap:OperatingSegmentsMember", "us-gaap:CommonStockIncludingAdditionalPaidInCapitalMember"}


@dataclass
class Bound:
    """A figure of the answer and the tagged facts it can be."""
    figure: fit.Figure
    facts: list[Fact] = field(default_factory=list)

    @property
    def concepts(self) -> set[str]:
        return {f.concept for f in self.facts}

    @property
    def part(self) -> str:
        """The part of the company covered, or "" when some matching tag covers all of it."""
        if not self.facts or any(not parts(f) for f in self.facts):
            return ""
        return parts(self.facts[0])


def parts(fact: Fact) -> str:
    """"Consumer Segment", or "" for the whole company."""
    members = [m for axis, m in fact.dimensions if axis.split(":")[-1] in _SPLITS and m not in _WHOLE]
    return ", ".join(_LEGAL.sub(" ", m.split(":")[-1].removesuffix("Member")) for m in members)


def _says(figure: fit.Figure, fact: Fact) -> bool:
    """The figure is this value, at the precision the answer gives it."""
    if figure.kind == "percent":
        size = abs(fact.value) * 100 if fact.unit == "pure" else None
    else:
        size = abs(fact.value) if fact.unit != "pure" else None
    if size is None or not figure.unit:
        return False
    return (size / figure.unit).quantize(Decimal(1).scaleb(-figure.places), ROUND_HALF_UP) == figure.value


def bind(store: FactStore, figures: list[fit.Figure]) -> list[Bound]:
    """Tagged cells that print each figure in a cited filing, under the row label that was cited."""
    out = []
    for figure in figures:
        found = []
        if not figure.calculated and figure.value is not None:
            for filing_id in sorted(figure.filings):
                filing = store.filings.get(filing_id)
                for fact in store.by_filing.get(filing_id, ()) if filing else ():
                    if not _says(figure, fact) or figure.labels and fact.label and not _same(fact.label, figure.labels):
                        continue
                    if figure.year is not None and fact.end != store.period_end(filing_id, figure.year) \
                            and fact.span in ("year", "instant") and store.period_end(filing_id, figure.year):
                        continue
                    found.append(fact)
        out.append(Bound(figure, found))
    return out


def _measures(concepts: set[str]) -> set[str]:
    """The concepts, and the catalogue measures they are equivalent names for."""
    return concepts | {m.key for m in resolve.catalogue()["metrics"].values() if concepts & set(m.concepts)}


def _letters(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalpha())


def _same(label: str, labels: set[str]) -> bool:
    return _letters(label) in {_letters(x) for x in labels}


def check(question: str, scope, bound: list[Bound], names: dict[str, str]) -> str | None:
    """Why these figures do not answer an amount question, or None.

    Each side of a comparison needs a figure, and all sides must share a concept. A figure that is
    tagged for one part of the company only answers a question that names that part.
    """
    kinds = fit.asked_kinds(question)
    if kinds is None:
        return None
    usable = [b for b in bound if b.figure.kind in kinds and not b.figure.calculated]
    asked = set(re.findall(r"[a-z]{4,}", question.lower()))
    for b in usable:
        words = set(re.findall(r"[a-z]{4,}", b.part.lower())) - {"segment", "member", "group", "total", "other"}
        if b.part and not words & asked:
            return f"The figure found covers only part of the company ({b.part})."
    if len(scope.tickers) > 1:
        sides = {names.get(t, t): [b for b in usable if t in b.figure.tickers] for t in scope.tickers}
    elif len(scope.years) > 1:
        years = fit.asked_years(question, list(scope.years))
        sides = {f"fiscal {y}": [b for b in usable if b.figure.year == y] for y in years}
    else:
        return None
    shared: set[str] | None = None
    for name, side in sides.items():
        concepts = {c for b in side for c in b.concepts}
        if not concepts:
            return f"No tagged figure could be confirmed for {name}, so the two sides cannot be compared."
        concepts = _measures(concepts)
        shared = concepts if shared is None else shared & concepts
    return None if shared else "The figures found for the two sides measure different things, so they cannot be compared."
