"""Retrieval metrics against evidence groups (matching rule: match.py, RUBRIC.md).

A question has groups of evidence: any passage in a group satisfies it, and every
group is needed. Relevance is binary and judged on chunk text and filing only,
so it does not depend on how a chunker or parser labelled anything.
"""

from __future__ import annotations

import math
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from eval.bench.match import Passage  # noqa: E402

DEPTH = 10
BUDGET_CHARS = 6000
_ITEM = re.compile(r"\bitem\s+(\d{1,2}[A-C]?)\b", re.I)


def item_number(metadata: dict) -> str:
    """Canonical item of a chunk, read from the label for legacy chunks."""
    if metadata.get("item"):
        return metadata["item"].upper()
    found = _ITEM.search(metadata.get("section", ""))
    return found.group(1).upper() if found else ""


class Corpus:
    """Every chunk of one index, prepared lazily for repeated matching."""

    def __init__(self, texts: list[str], metadata: list[dict]):
        self.texts = texts
        self.by_accession: dict[str, list[int]] = {}
        for row, meta in enumerate(metadata):
            self.by_accession.setdefault(meta["accession"], []).append(row)
        self._passages: dict[str, Passage] = {}

    def passage(self, text: str) -> Passage:
        if text not in self._passages:
            self._passages[text] = Passage(text)
        return self._passages[text]

    def groups_met(self, groups: list, text: str, accession: str) -> set[int]:
        return {
            g for g, group in enumerate(groups)
            if any(e.get("accession") == accession and self.passage(text).matches(e)
                   for e in group)
        }

    def relevant(self, groups: list) -> tuple[int, int]:
        """(relevant chunks in the index, groups no chunk can satisfy)."""
        accessions = {e["accession"] for group in groups for e in group}
        count, met = 0, set()
        for accession in sorted(accessions):
            for row in self.by_accession.get(accession, []):
                here = self.groups_met(groups, self.texts[row], accession)
                count += bool(here)
                met |= here
        return count, len(groups) - len(met)


def names(k: int) -> list[str]:
    return [f"hit@{k}", f"recall@{k}", f"complete@{k}", f"precision@{k}", "mrr@10",
            "ndcg@10", "budget_recall", f"section_recall@{k}", f"wrong_filing@{k}"]


def evaluate(groups: list, hits: list, corpus: Corpus, k: int = 5) -> dict:
    """Metrics for one question. ``hits`` are ranked, with ``text`` and ``metadata``."""
    n = len(groups)
    met = [corpus.groups_met(groups, h.text, h.metadata["accession"]) for h in hits]
    top = met[:k]
    found = set().union(*top) if top else set()
    total_relevant, unsatisfiable = corpus.relevant(groups)

    first = next((i for i, m in enumerate(met[:DEPTH], 1) if m), 0)
    dcg = sum(1 / math.log2(i + 1) for i, m in enumerate(met[:DEPTH], 1) if m)
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(total_relevant, DEPTH) + 1))

    used, within = 0, set()
    for hit, m in zip(hits, met):
        used += len(hit.text)
        if used > BUDGET_CHARS:
            break
        within |= m

    # Section recall only counts groups whose evidence names an item.
    labelled = [g for g in groups if any(e.get("item") for e in g)]
    located = sum(
        any(h.metadata["accession"] == e["accession"] and e.get("item")
            and item_number(h.metadata) == e["item"].upper()
            for h in hits[:k] for e in group)
        for group in labelled
    )
    accessions = {e["accession"] for group in groups for e in group}
    returned = hits[:k]
    wrong = (sum(h.metadata["accession"] not in accessions for h in returned) / len(returned)
             if returned else None)
    values = [
        float(bool(found)), len(found) / n, float(len(found) == n),
        sum(bool(m) for m in top) / k, 1 / first if first else 0.0,
        dcg / ideal if ideal else 0.0, len(within) / n,
        located / len(labelled) if labelled else None, wrong,
    ]
    return {**dict(zip(names(k), values)), "relevant_in_index": total_relevant,
            "unsatisfiable_groups": unsatisfiable}


def sent(groups: list, passages: list, corpus: Corpus) -> dict:
    """Whether the passages given to the model hold every needed piece of evidence. A search
    that gives each filing of a comparison its own k passages sends more than k."""
    found = set().union(*(corpus.groups_met(groups, h.text, h.metadata["accession"])
                          for h in passages))
    return {"complete_sent": float(len(found) == len(groups)), "passages_sent": len(passages)}


def failed(groups: list, k: int = 5) -> dict:
    """A question that never reached retrieval counts as a miss everywhere."""
    values = {name: 0.0 for name in names(k)}
    values.update(complete_sent=0.0, passages_sent=0)
    values[f"wrong_filing@{k}"] = None
    if not any(e.get("item") for g in groups for e in g):
        values[f"section_recall@{k}"] = None
    return values


def mean(rows: list[dict], name: str) -> float | None:
    values = [r[name] for r in rows if r.get(name) is not None]
    return sum(values) / len(values) if values else None


def paired_bootstrap(run: list, reference: list, resamples: int = 10_000,
                     seed: int = 0) -> dict | None:
    """Mean difference run - reference with a 95% interval, over paired questions."""
    pairs = [(a, b) for a, b in zip(run, reference, strict=True)
             if a is not None and b is not None]
    if not pairs:
        return None
    diffs = np.array([a - b for a, b in pairs], dtype=float)
    rng = np.random.default_rng(seed)
    means = diffs[rng.integers(0, len(diffs), (resamples, len(diffs)))].mean(axis=1)
    low, high = np.percentile(means, [2.5, 97.5])
    return {"diff": float(diffs.mean()), "low": float(low), "high": float(high), "n": len(diffs)}
