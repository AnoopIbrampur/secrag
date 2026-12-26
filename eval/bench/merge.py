"""Merge independently checked prose rows into dev.jsonl and test.jsonl.

    python eval/bench/merge.py

A draft from v1/prose_drafts.jsonl is included only if v1/prose_check.jsonl
lists its id with verdict "accept". The deterministic rows written by build.py
are kept byte for byte; prose rows follow them in id order. Running it again
changes nothing.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPLITS = ("dev", "test")
CHECK_NOTE = "independent blind answering pass: accepted"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def verdicts(path: Path, known: set[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for entry in read_jsonl(path):
        rid, verdict = entry.get("id"), entry.get("verdict")
        if verdict not in ("accept", "reject"):
            raise ValueError(f"{rid}: verdict must be accept or reject, not {verdict!r}")
        if rid not in known:
            raise ValueError(f"{rid}: checked but not in the drafts")
        if out.setdefault(rid, verdict) != verdict:
            raise ValueError(f"{rid}: conflicting verdicts")
    return out


def merge(directory: Path = HERE / "v1") -> dict[str, int]:
    """Rewrite both split files. Returns counts; validates all input first."""
    drafts = read_jsonl(directory / "prose_drafts.jsonl")
    ids = [d["id"] for d in drafts]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate ids in the drafts")
    for d in drafts:
        if d["type"] != "prose" or d["split"] not in SPLITS or not d["id"].startswith(d["split"] + "-"):
            raise ValueError(f"{d['id']}: not a prose row of its split")
    checked = verdicts(directory / "prose_check.jsonl", set(ids))

    pending = {}
    counts = {"accepted": 0, "rejected": 0, "unchecked": len(ids) - len(checked)}
    counts["rejected"] = sum(v == "reject" for v in checked.values())
    for split in SPLITS:
        path = directory / f"{split}.jsonl"
        lines = [line for line in path.read_text(encoding="utf-8").splitlines()
                 if line.strip() and json.loads(line)["type"] != "prose"]
        for row in sorted(drafts, key=lambda d: d["id"]):
            if row["split"] != split or checked.get(row["id"]) != "accept":
                continue
            checks = row["verification"]["checks"]
            row["verification"]["checks"] = [c for c in checks if c != CHECK_NOTE] + [CHECK_NOTE]
            lines.append(json.dumps(row, ensure_ascii=False))
            counts["accepted"] += 1
        pending[path] = "".join(line + "\n" for line in lines).encode("utf-8")
    for path, data in pending.items():
        temporary = path.with_name(f".{path.name}.part")
        temporary.write_bytes(data)
        os.replace(temporary, path)
    return counts


def main() -> int:
    try:
        counts = merge()
    except FileNotFoundError as exc:
        print(f"nothing merged: {exc.filename} does not exist", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"nothing merged: {exc}", file=sys.stderr)
        return 1
    print(", ".join(f"{k}={v}" for k, v in counts.items()))
    print("now run: python eval/bench/validate.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
