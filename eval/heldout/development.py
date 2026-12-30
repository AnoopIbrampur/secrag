"""How the verified-figure path reads the questions of the earlier, used-up sets. A check for regressions, not a test.

    python -m eval.heldout.development [--model]

Without --model only readings made by rule or by the company's own label are counted. With it, the local model chooses
the metric for the rest (about 4 s each); its choices are cached in eval/repro. The reference figures of these sets
come from the same tags the system reads, and the rules were written with these questions in view.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from secrag import compute, config, factstore, resolve, scope

SETS = ("v1/dev", "v1/test", "v2/test", "v3/test")
FIGURES = ("numeric", "compare_years", "compare_companies", "ambiguous_period")
CACHE = config.ROOT / "eval" / "repro" / "metric-choices.jsonl"


def cached_chooser():
    from secrag import answering

    seen = {}
    if CACHE.exists():
        seen = dict(json.loads(line) for line in CACHE.read_text(encoding="utf-8").splitlines())

    def choose(system, user, schema):
        key = hashlib.sha256(f"{config.OLLAMA_MODEL}\n{system}\n{user}".encode()).hexdigest()
        if key not in seen:
            reply = answering._default_chooser(system, user, schema)
            seen[key] = reply if isinstance(reply, str) else reply[0]
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            with CACHE.open("a", encoding="utf-8") as out:
                out.write(json.dumps([key, seen[key]]) + "\n")
        return seen[key]
    return choose


def reading(item: dict, store, manifest: dict, chooser) -> tuple[str, str]:
    where = scope.resolve(item["question"], manifest)
    if where.decision != "ok":
        return "no filing or no company", ""
    plan = resolve.plan(item["question"], where, store, chooser)
    if isinstance(plan, resolve.Unresolved):
        return "passed to text search", ""
    out = compute.run(plan, store, where.filing_ids)
    if out.verification != "verified":
        return {"ambiguous": "asked back"}.get(out.verification, "refused"), out.text
    gold = item.get("gold_values") or []
    have = {(f.ticker, f.fiscal_year, Decimal(f.value)) for f in out.facts}
    right = bool(gold) and all((g["ticker"], g["fiscal_year"], Decimal(g["value"])) in have for g in gold)
    return ("right" if right else "wrong") + f", read by {plan.read_by}", out.text


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", action="store_true")
    args = parser.parse_args(argv)
    store = factstore.load()
    manifest = {"filings": list(store.filings.values())}
    chooser = cached_chooser() if args.model else None
    counts: dict = defaultdict(Counter)
    for name in SETS:
        for line in Path(config.ROOT / "eval" / "bench" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            result, text = reading(item, store, manifest, chooser)
            counts["figures" if item["type"] in FIGURES else "text or no answer"][result] += 1
            if result.startswith("wrong"):
                print("WRONG", item["id"], item["question"], "|", text[:200])
    for kind, found in counts.items():
        print(kind, sum(found.values()), dict(found.most_common()))


if __name__ == "__main__":
    main()
