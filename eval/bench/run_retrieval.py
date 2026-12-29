"""Score retrieval configurations on the benchmark. No language model is called.

    python -m eval.bench.run_retrieval --configs baseline,hybrid --split dev [--k 5]

The first config is the reference for the paired bootstrap. Scope always comes
from ``scope.resolve`` on the question text, never from the labels.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from eval.bench import metrics  # noqa: E402
from secrag import retrieve, scope as scope_mod, store  # noqa: E402

BENCH_ROOT = ROOT / "eval" / "bench"
BENCH_DIR = BENCH_ROOT / "v1"
RESULTS_DIR = ROOT / "eval" / "results"
BENCHES = ("v1", "v2", "v3")
_DEPTH = 20  # enough chunks to fill the character budget


def places(bench: str) -> tuple[Path, Path]:
    """(benchmark folder, results folder) of a version."""
    return BENCH_ROOT / bench, RESULTS_DIR if bench == "v1" else RESULTS_DIR / bench


def read_benchmark(split: str, unlock: bool, bench_dir: Path = BENCH_DIR,
                   results_dir: Path = RESULTS_DIR, note: str = "") -> tuple[list[dict], str]:
    """Rows and sha256. The test split is refused unless unlocked, and every use is logged."""
    if split == "test":
        if not unlock:
            raise SystemExit("refusing to read the test split without --unlock-test")
        results_dir.mkdir(parents=True, exist_ok=True)
        with open(results_dir / "test_runs.log", "a", encoding="utf-8") as log:
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            log.write(f"{stamp} commit={_git_commit()} {note}\n")
    data = (bench_dir / f"{split}.jsonl").read_bytes()
    rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    return rows, hashlib.sha256(data).hexdigest()


def _git_commit() -> str:
    def git(*args):
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True,
                              text=True).stdout.strip()

    commit = git("rev-parse", "HEAD")
    return f"{commit}-dirty" if git("status", "--porcelain", "--untracked-files=no") else commit


def _percentiles(values: list[float]) -> dict:
    if not values:
        return {"p50": None, "p95": None}
    return {f"p{p}": round(float(np.percentile(values, p)), 2) for p in (50, 95)}


def _columns(k: int) -> list[str]:
    return ["complete_sent", "passages_sent", *metrics.names(k)]


def run(retriever, rows: list[dict], k: int = 5) -> dict:
    """Score one retriever on every answerable row that carries evidence."""
    index = retriever.index
    manifest = {"filings": retriever.describe()["filings"]}
    corpus = metrics.Corpus(index.texts, index.metadata)
    scored = [r for r in rows if r.get("expected") == "answered" and r.get("evidence")]
    if scored:  # load models before timing anything
        warm = scope_mod.resolve(scored[0]["question"], manifest)
        retriever.search(scored[0]["question"], warm, max(k, _DEPTH))

    results, stages = [], {"embed_ms": [], "search_ms": [], "rerank_ms": [], "total_ms": []}
    for row in scored:
        scope = scope_mod.resolve(row["question"], manifest)
        record = {"id": row["id"], "type": row["type"], "tags": row.get("tags", []),
                  "scope": {"decision": scope.decision, "reason": scope.reason,
                            "filing_ids": scope.filing_ids, "comparison": scope.comparison}}
        if scope.decision != "ok":
            record.update(returned=[], metrics=metrics.failed(row["evidence"], k))
        else:
            started = time.perf_counter()
            passages = retriever.search(row["question"], scope, k)
            elapsed = (time.perf_counter() - started) * 1000
            for stage, value in retriever.timings.items():
                stages[stage].append(value)
            stages["total_ms"].append(elapsed)
            hits = retriever.search(row["question"], scope, max(k, _DEPTH))
            record.update(returned=[h.id for h in hits], sent=[h.id for h in passages],
                          metrics={**metrics.evaluate(row["evidence"], hits, corpus, k),
                                   **metrics.sent(row["evidence"], passages, corpus)})
        results.append(record)

    def summarize(records):
        values = [r["metrics"] for r in records]
        return {"n": len(records), **{m: metrics.mean(values, m) for m in _columns(k)}}

    return {
        "summary": summarize(results),
        "by_type": {t: summarize([r for r in results if r["type"] == t])
                    for t in sorted({r["type"] for r in results})},
        "scope_failures": [r["id"] for r in results if r["scope"]["decision"] != "ok"],
        "skipped_without_evidence": len(rows) - len(scored),
        "unsatisfiable_groups": sum(r["metrics"].get("unsatisfiable_groups", 0) for r in results),
        "latency": {stage: _percentiles(v) for stage, v in stages.items()},
        "questions": results,
    }


def _sizes(index: store.Index) -> dict:
    postings = (index.bm25.docs, index.bm25.tfs, index.bm25.indptr, index.bm25.lengths)
    return {
        "vectors_bytes": int(index.vectors.nbytes),
        "bm25_bytes": int(sum(a.nbytes for a in postings)),
        "text_chars": sum(len(t) for t in index.texts),
        "disk_bytes": sum(p.stat().st_size for p in index.path.iterdir() if p.is_file()),
    }


def _fmt(value) -> str:
    return "-" if value is None else f"{value:.3f}"


def table(outputs: dict[str, dict], k: int) -> str:
    cols = _columns(k)
    head = ["config", "type", "n", *cols]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for name, out in outputs.items():
        for label, summary in [("all", out["summary"]), *out["by_type"].items()]:
            cells = [name, label, str(summary["n"]), *(_fmt(summary[c]) for c in cols)]
            lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def compare(outputs: dict[str, dict], k: int) -> dict:
    """Paired bootstrap of every run against the first one."""
    names = list(outputs)
    reference = outputs[names[0]]["questions"]
    out = {}
    for name in names[1:]:
        assert [q["id"] for q in outputs[name]["questions"]] == [q["id"] for q in reference]
        out[name] = {
            m: metrics.paired_bootstrap([q["metrics"][m] for q in outputs[name]["questions"]],
                                        [q["metrics"][m] for q in reference])
            for m in _columns(k)
        }
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="run_retrieval")
    parser.add_argument("--configs", required=True, help="comma separated preset names")
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--unlock-test", action="store_true")
    parser.add_argument("--bench", choices=BENCHES, default="v1")
    args = parser.parse_args(argv)
    chosen = args.configs.split(",")
    unknown = [c for c in chosen if c not in retrieve.PRESETS]
    if unknown:
        parser.error(f"unknown configs {unknown}; choose from {sorted(retrieve.PRESETS)}")

    bench_dir, results_dir = places(args.bench)
    rows, bench_sha = read_benchmark(args.split, args.unlock_test, bench_dir, results_dir,
                                     note=f"configs={args.configs} k={args.k}")
    results_dir.mkdir(parents=True, exist_ok=True)
    outputs = {}
    for name in chosen:
        retriever = retrieve.Retriever(name)
        out = run(retriever, rows, args.k)
        description = {k_: v for k_, v in retriever.describe().items() if k_ != "filings"}
        out = {
            "config": description,
            "split": args.split,
            "k": args.k,
            "benchmark_sha256": bench_sha,
            "corpus_manifest_sha": retriever.index.meta["corpus_manifest_sha"],
            "index_meta": retriever.index.meta,
            "index_size": _sizes(retriever.index),
            "git_commit": _git_commit(),
            **out,
        }
        path = results_dir / f"retrieval_{args.split}_{name}.json"
        path.write_text(json.dumps(out, indent=1), encoding="utf-8")
        outputs[name] = out

    print(table(outputs, args.k))
    for name, out in outputs.items():
        print(f"\n{name}: latency {out['latency']}")
        print(f"{name}: scope failures {out['scope_failures']}, "
              f"unsatisfiable evidence groups {out['unsatisfiable_groups']}")
    for name, diffs in compare(outputs, args.k).items():
        print(f"\n{name} minus {chosen[0]} (95% paired bootstrap)")
        for metric, d in diffs.items():
            if d:
                print(f"  {metric}: {d['diff']:+.3f} [{d['low']:+.3f}, {d['high']:+.3f}] n={d['n']}")


if __name__ == "__main__":
    main()
