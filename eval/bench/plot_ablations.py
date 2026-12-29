"""Draw docs/ablations.png from the saved dev results.

    python -m eval.bench.plot_ablations
"""

from __future__ import annotations

import json
from pathlib import Path

from . import metrics

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = "dense_filter"
LABELS = {
    "baseline": "Original system (dense)",
    "parse": "New parser, dense",
    "bm25": "BM25",
    "baseline_filter": "Original + filing filter",
    "dense_filter_focus": "Dense + filter, focused query",
    "hybrid": "Dense + BM25",
    "bm25_filter": "BM25 + filter",
    "header": "New parser + header, dense",
    "bm25_filter_focus": "BM25 + filter, focused query",
    "hybrid_filter_rerank": "Dense + BM25 + filter + reranker",
    "baseline_filter_focus": "Original + filter, focused query",
    "hybrid_filter_focus": "Dense + BM25 + filter, focused query",
    "hybrid_filter_per_target": "Dense + BM25 + filter, split per target",
    "dense_filter": "Dense + filter (shipped after round 2)",
    "hybrid_filter_rerank_per_target": "Dense + BM25 + filter + reranker, split",
    "hybrid_filter_focus_rerank": "Dense + BM25 + filter + reranker, focused",
    "hybrid_filter_focus_nohdr": "Dense + BM25 + filter, focused, no header",
    "hybrid_filter": "Dense + BM25 + filter",
}


def main() -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = []
    for name, label in LABELS.items():
        run = json.loads((ROOT / f"eval/results/retrieval_dev_{name}.json").read_text())
        values = [q["metrics"]["complete@5"] for q in run["questions"]]
        ci = metrics.paired_bootstrap(values, [0.0] * len(values))
        rows.append((ci["diff"], ci["low"], ci["high"], name, label, len(values)))
    rows.sort(key=lambda r: (r[0], r[3] == SHIPPED))

    plt.rcParams["font.family"] = ["Helvetica Neue", "Arial", "DejaVu Sans"]
    fig, ax = plt.subplots(figsize=(9, 6.4), dpi=160)
    for y, (mean, low, high, name, _, _) in enumerate(rows):
        color = "#257de0" if name == SHIPPED else "#8a8a8a"
        ax.plot([low, high], [y, y], color=color, lw=2, alpha=0.45, solid_capstyle="round")
        ax.plot(mean, y, "o", color=color, ms=8, mec="white", mew=1.5)
        ax.text(0.845, y, f"{mean:.0%}", va="center", ha="right", fontsize=9.5, color="#191919")
    ax.set_yticks(range(len(rows)), [r[4] for r in rows], fontsize=9.5, color="#191919")
    ax.set_xlim(0, 0.85)
    ax.set_ylim(-0.7, len(rows) - 0.3)
    ax.set_xticks([0, 0.2, 0.4, 0.6, 0.8], ["0%", "20%", "40%", "60%", "80%"])
    ax.tick_params(length=0, colors="#666666", axis="x")
    ax.tick_params(length=0, axis="y")
    ax.grid(axis="x", color="#e7e7e7", lw=0.8)
    ax.set_axisbelow(True)
    for side in ax.spines.values():
        side.set_visible(False)
    fig.suptitle("Questions with all needed evidence in the top 5 passages", x=0.02, ha="left",
                 fontsize=13, color="#191919", fontweight="bold")
    fig.text(0.02, 0.925, f"Development split, n={rows[0][5]}, same questions for every row. "
             "Bars are 95% bootstrap intervals.", fontsize=9.5, color="#666666")
    fig.tight_layout(rect=(0, 0, 1, 0.925))
    fig.savefig(ROOT / "docs/ablations.png")


if __name__ == "__main__":
    main()
