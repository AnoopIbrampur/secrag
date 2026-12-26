"""Draw docs/results.png: original against final system on the same questions.

    python -m eval.bench.plot_answers --split test
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "eval" / "results"
BASE, FINAL, INK, MUTED = "#8a8a8a", "#257de0", "#191919", "#666666"
TYPES = (
    ("numeric", "Single figure"),
    ("compare_years", "Two years compared"),
    ("compare_companies", "Two companies compared"),
    ("prose", "Written text"),
    ("unanswerable", "Not answerable, should refuse"),
)


def load(split: str) -> tuple[dict, dict]:
    base, final = (json.loads((RESULTS / f"answers_{split}_{s}.score.json").read_text())
                   for s in ("baseline", "final"))
    if base["benchmark_sha256"] != final["benchmark_sha256"]:
        raise SystemExit("the two runs used different questions")
    return base, final


def chart_rows(split: str) -> list[tuple[str, dict, dict]]:
    base, final = (d["metrics"] for d in load(split))
    pending = any(d["headline_excludes_prose"] for d in load(split))
    first = ("accuracy, non-prose", "All except written text") if pending else (
        "accuracy (errors count as wrong)", "All questions")
    wanted = [first] + [(f"accuracy: {k}", label) for k, label in TYPES
                        if not (pending and k == "prose")]
    return [(label, base[key], final[key]) for key, label in wanted
            if base.get(key, {}).get("n") and final.get(key, {}).get("n")]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "test"], default="test")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "results.png")
    args = parser.parse_args(argv)
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    rows = chart_rows(args.split)[::-1]
    plt.rcParams["font.family"] = ["Helvetica Neue", "Arial", "DejaVu Sans"]
    fig, ax = plt.subplots(figsize=(9, 4.9), dpi=160)
    for y, (_, base, final) in enumerate(rows):
        for m, color, offset in ((base, BASE, -0.16), (final, FINAL, 0.16)):
            ax.plot([m["low"], m["high"]], [y + offset] * 2, color=color, lw=2, alpha=0.4,
                    solid_capstyle="round")
            ax.plot(m["value"], y + offset, "o", color=color, ms=8, mec="white", mew=1.5,
                    clip_on=False, zorder=3)
            ax.text(1.04, y + offset, f"{m['value']:.0%}", va="center", ha="left", fontsize=9.5,
                    color=INK if color == FINAL else MUTED)
    ax.set_yticks(range(len(rows)), [f"{label}  (n={f['n']})" for label, _, f in rows],
                  fontsize=10, color=INK)
    ax.set_xlim(0, 1.12)
    ax.set_ylim(-0.6, len(rows) - 0.4)
    ax.set_xticks([0, 0.25, 0.5, 0.75, 1.0], ["0%", "25%", "50%", "75%", "100%"])
    ax.tick_params(length=0, colors=MUTED, axis="x")
    ax.tick_params(length=0, axis="y")
    ax.grid(axis="x", color="#e7e7e7", lw=0.8)
    ax.set_axisbelow(True)
    for side in ax.spines.values():
        side.set_visible(False)
    fig.suptitle("Questions handled correctly", x=0.02, ha="left", fontsize=13, color=INK,
                 fontweight="bold")
    name = {"test": "Locked test split, run once", "dev": "Development split"}[args.split]
    fig.text(0.02, 0.905, f"{name}. Same questions, filings and language model for both systems. "
             "Lines are 95% Wilson intervals.", fontsize=9.5, color=MUTED)
    fig.legend(handles=[Line2D([], [], marker="o", ls="", color=c, ms=7, label=t)
                        for c, t in ((FINAL, "Final"), (BASE, "Original"))],
               loc="upper right", ncols=2, frameon=False, fontsize=9.5, bbox_to_anchor=(0.99, 0.995))
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    fig.savefig(args.out)


if __name__ == "__main__":
    main()
