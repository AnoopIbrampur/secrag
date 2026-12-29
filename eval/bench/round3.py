"""Round 3 of the search experiments (docs/ablations.md), on all of v1.

    python -m eval.bench.round3        # needs the v2u index; about a minute, no language model

Both v1 splits are development data since 2026-12-28. Writes eval/results/round3.json. The
last line checks that the shipped preset gives exactly what the experiment measured.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from eval.bench import metrics, run_retrieval  # noqa: E402
from secrag import retrieve, scope as scope_mod  # noqa: E402

OUT = run_retrieval.RESULTS_DIR / "round3.json"
SHIPPED, CHOSEN = "A shipped search", "D rows and sentences, focused, k per filing"
# name: (rankings to fuse, words of the question used for units, k per filing)
RUNS = {
    SHIPPED: (("passage",), "full", False),
    "B shipped search, k per filing": (("passage",), "full", True),
    "C1 rows and sentences": (("unit",), "full", False),
    "C2 C1 + whole passage": (("unit", "passage"), "full", False),
    "C3 C2 + BM25": (("unit", "passage", "bm25"), "full", False),
    "D rows and sentences, focused": (("unit",), "focus", False),
    "D C2 with focused units": (("unit", "passage"), "focus", False),
    CHOSEN: (("unit",), "focus", True),
}


def questions() -> list[dict]:
    rows = []
    for split in ("dev", "test"):
        path = run_retrieval.BENCH_ROOT / "v1" / f"{split}.jsonl"
        rows += [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [r for r in rows if r["expected"] == "answered" and r.get("evidence")]


class Experiment:
    def __init__(self):
        self.retriever = retrieve.Retriever("units")
        self.index = self.retriever.index
        self.corpus = metrics.Corpus(self.index.texts, self.index.metadata)
        filings = self.retriever.describe()["filings"]
        names = {f["ticker"]: f["company"] for f in filings}
        self.rows = questions()
        self.cases = []
        for row in self.rows:
            scope = scope_mod.resolve(row["question"], {"filings": filings})
            words = {"full": row["question"],
                     "focus": scope_mod.focus_query(row["question"], scope, names)}
            vectors = {k: np.asarray(self.retriever._embed(q), np.float32) for k, q in words.items()}
            self.cases.append((row, scope, {
                "passage": self.index.vectors @ vectors["full"],
                "bm25": self.index.bm25.scores(row["question"]),
                **{f"unit-{k}": self.retriever._best_units(v, scope.filing_ids)
                   for k, v in vectors.items()}}))

    def rank(self, scores, kinds, words, filing_ids, n) -> list[int]:
        allowed = np.flatnonzero(np.isin(self.retriever._filing, filing_ids))
        lists = [self.retriever._top(scores[f"unit-{words}" if k == "unit" else k], allowed, 200)
                 for k in kinds]
        if len(lists) == 1:
            return lists[0][:n]
        fused = retrieve.rrf(lists)
        return sorted(fused, key=lambda i: (-fused[i], self.index.ids[i]))[:n]

    def run(self, kinds, words, per_filing, k) -> list[dict]:
        out = []
        for row, scope, scores in self.cases:
            groups = ([[f] for f in scope.filing_ids] if per_filing and scope.comparison
                      else [scope.filing_ids])
            chosen = [i for g in groups for i in self.rank(scores, kinds, words, g, k)]
            hits = [retrieve.Hit(self.index.ids[i], self.index.texts[i], self.index.metadata[i], 0.0)
                    for i in chosen]
            out.append({"id": row["id"], "type": row["type"], "sent": [h.id for h in hits],
                        "chars": sum(len(h.text) for h in hits),
                        **metrics.sent(row["evidence"], hits, self.corpus)})
        return out


def summary(rows: list[dict], reference: list[dict] | None) -> dict:
    found = [r["complete_sent"] for r in rows]
    kinds = sorted({r["type"] for r in rows})
    out = {"n": len(rows), "complete": metrics.mean(rows, "complete_sent"),
           "passages": metrics.mean(rows, "passages_sent"), "chars": metrics.mean(rows, "chars"),
           "by_type": {t: metrics.mean([r for r in rows if r["type"] == t], "complete_sent")
                       for t in kinds}}
    if reference is not None:
        out["minus_shipped_at_this_k"] = metrics.paired_bootstrap(
            found, [r["complete_sent"] for r in reference])
    return out


def main() -> int:
    experiment = Experiment()
    results, rows = {}, {}
    for k in (5, 10):
        for name, settings in RUNS.items():
            rows[name, k] = experiment.run(*settings, k)
            results[f"{name}, k={k}"] = summary(
                rows[name, k], None if name == SHIPPED else rows[SHIPPED, k])
    results[f"{SHIPPED}, k=15"] = summary(experiment.run(*RUNS[SHIPPED], 15), rows[SHIPPED, 5])
    results["steps at k=5"] = {
        "k per filing, over D": metrics.paired_bootstrap(
            [r["complete_sent"] for r in rows[CHOSEN, 5]],
            [r["complete_sent"] for r in rows["D rows and sentences, focused", 5]])}

    print("| configuration | passages | all evidence | difference (95% CI) |\n|---|---|---|---|")
    for name, r in results.items():
        if "complete" in r:
            d = r.get("minus_shipped_at_this_k")
            print(f"| {name} | {r['passages']:.1f} | {r['complete']:.3f} | "
                  + (f"{d['diff']:+.3f} [{d['low']:+.3f}, {d['high']:+.3f}] |" if d else "|"))
    print(json.dumps(results[f"{CHOSEN}, k=5"]["by_type"]), json.dumps(results["steps at k=5"]))

    OUT.write_text(json.dumps({
        "note": "development data: both v1 splits", "index_meta": experiment.index.meta,
        "git_commit": run_retrieval._git_commit(), "summary": results,
        "questions": {n: rows[n, 5] for n in (SHIPPED, CHOSEN)}}, indent=1) + "\n", encoding="utf-8")

    differs = [row["id"] for (row, scope, _), measured in zip(experiment.cases, rows[CHOSEN, 5])
               if {h.id for h in experiment.retriever.search(row["question"], scope, 5)}
               != set(measured["sent"])]
    print(f"preset 'units' differs from the experiment on {len(differs)} questions {differs[:5]}")
    return 1 if differs else 0


if __name__ == "__main__":
    sys.exit(main())
