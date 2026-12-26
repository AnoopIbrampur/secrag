"""Pin the benchmark files in v1/MANIFEST.json, or check they still match it.

    python eval/bench/freeze.py            # freeze (validates everything first)
    python eval/bench/freeze.py --check    # CI: fail if anything differs

Freezing needs the raw filings and extracted facts; --check needs neither.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SPLITS = ("dev", "test")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def describe(directory: Path, corpus_manifest: Path) -> dict:
    """Everything the manifest records that can be recomputed from the files."""
    splits = {}
    for split in SPLITS:
        path = directory / f"{split}.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()]
        splits[split] = {
            "file": path.name, "sha256": sha256(path), "rows": len(rows),
            "by_type": dict(Counter(r["type"] for r in rows)),
            "by_tag": dict(Counter(t for r in rows for t in r["tags"])),
            "by_company": dict(Counter(t for r in rows for t in r["tickers"])),
        }
    return {"splits": splits, "corpus_manifest_sha256": sha256(corpus_manifest)}


def freeze(directory: Path, corpus_manifest: Path, seed: int, today: str) -> dict:
    manifest = {"version": directory.name, "seed": seed, "frozen": today,
                **describe(directory, corpus_manifest)}
    path = directory / "MANIFEST.json"
    if path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        if {**old, "frozen": today} == manifest:
            return old  # unchanged content keeps its original date
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def check(directory: Path, corpus_manifest: Path) -> list[str]:
    path = directory / "MANIFEST.json"
    if not path.exists():
        return [f"{path} does not exist: the benchmark is not frozen"]
    frozen = json.loads(path.read_text(encoding="utf-8"))
    try:
        current = describe(directory, corpus_manifest)
    except (OSError, ValueError, KeyError) as exc:
        return [f"cannot read the benchmark: {exc!r}"]
    problems = []
    if current["corpus_manifest_sha256"] != frozen["corpus_manifest_sha256"]:
        problems.append("corpus manifest differs from the frozen one")
    for split in SPLITS:
        for key, value in current["splits"][split].items():
            if frozen["splits"][split].get(key) != value:
                problems.append(f"{split}: {key} differs from the frozen manifest")
    return problems


def validation_problems() -> list[str]:
    for folder in (HERE, ROOT / "src"):
        sys.path.insert(0, str(folder))
    import validate

    corpus = json.loads((ROOT / "corpus" / "manifest.json").read_text(encoding="utf-8"))
    rows = validate.load()
    problems = validate.static_problems(rows, corpus) + validate.source_problems(rows, corpus)
    problems += [f"{s}: no prose rows; run merge.py first"
                 for s in SPLITS if not any(r["type"] == "prose" for r in rows[s])]
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare the files with the manifest")
    args = parser.parse_args(argv)
    directory, corpus_manifest = HERE / "v1", ROOT / "corpus" / "manifest.json"
    if args.check:
        problems = check(directory, corpus_manifest)
    else:
        problems = validation_problems()
        if not problems:
            import build

            manifest = freeze(directory, corpus_manifest, build.SEED, date.today().isoformat())
            print(f"frozen {manifest['frozen']}: " + ", ".join(
                f"{s}={manifest['splits'][s]['rows']}" for s in SPLITS))
    for problem in problems:
        print("FAIL", problem)
    if args.check and not problems:
        print("benchmark matches its manifest")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
