"""Pin each benchmark version in its MANIFEST.json, or check the files still match it.

    python eval/bench/freeze.py --version v2   # freeze (validates everything first)
    python eval/bench/freeze.py --check        # CI: fail if any version differs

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
VERSIONS = {"v1": SPLITS, "v2": ("test",), "v3": ("test",)}  # v2 and v3 are locked sets only


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def describe(directory: Path, corpus_manifest: Path) -> dict:
    """Everything the manifest records that can be recomputed from the files."""
    splits = {}
    for split in VERSIONS.get(directory.name, SPLITS):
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
    for split, now in current["splits"].items():
        for key, value in now.items():
            if frozen["splits"][split].get(key) != value:
                problems.append(f"{split}: {key} differs from the frozen manifest")
    return problems


def validation_problems(version: str) -> list[str]:
    for folder in (HERE, ROOT / "src"):
        sys.path.insert(0, str(folder))
    if version != "v1":
        import build_v2
        import build_v3

        build_v2.read_filings_in_parallel()
        module = {"v2": build_v2, "v3": build_v3}[version]
        return module.problems(build_v2.rows_of(HERE / version / "test.jsonl"))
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
    parser.add_argument("--version", choices=VERSIONS, help="version to freeze; --check covers all")
    args = parser.parse_args(argv)
    corpus_manifest = ROOT / "corpus" / "manifest.json"
    if args.check:
        problems = [f"{v}: {p}" for v in VERSIONS for p in check(HERE / v, corpus_manifest)]
    else:
        version = args.version or parser.error("--version is needed to freeze")
        problems = validation_problems(version)
        if not problems:
            import build
            import build_v2
            import build_v3

            seed = {"v1": build.SEED, "v2": build_v2.SEED, "v3": build_v3.SEED}[version]
            manifest = freeze(HERE / version, corpus_manifest, seed, date.today().isoformat())
            print(f"frozen {manifest['frozen']}: " + ", ".join(
                f"{s}={info['rows']}" for s, info in manifest["splits"].items()))
    for problem in problems:
        print("FAIL", problem)
    if args.check and not problems:
        print("every benchmark version matches its manifest")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
