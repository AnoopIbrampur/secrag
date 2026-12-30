"""Score raw answers against the printed gold cells.

    python -m eval.heldout.score --key FILE --answers A.jsonl B.jsonl C.jsonl [--out FILE]

Works on the text a system returned, so every system meets the same rules (docs/test-protocol-v4.md). Must run in
a checkout whose corpus files are the ones the questions are about, because company names are read from them.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

from eval.bench import score_answers as rules

SUPPORTED = ("statement", "note", "companies", "years", "calculation")
KIND = {"companies": "compare_companies", "years": "compare_years"}
DRAWS = 10_000


def judge(key: dict, record: dict) -> dict:
    """outcome: right | wrong | refused | asked | error | pending (text, needs a reader)"""
    if record.get("error"):
        return {"outcome": "error"}
    if record["status"] != "answered":
        return {"outcome": "asked" if record["status"] == "needs_clarification" else "refused"}
    group, answer = key["group"], record["answer"]
    if group == "text":
        return {"outcome": "pending"}
    if group in ("unanswerable", "ambiguous"):
        return {"outcome": "wrong", "why": ["answered"]}
    if group == "calculation":
        gold = {**key["gold"][0], "value": key["result"], "unit": "pure"}
        found = [n for n in rules.amounts(answer) if n.percent and rules._equals(n, Decimal(gold["value"]), "pure", 2)]
        return {"outcome": "right"} if found else {"outcome": "wrong", "why": ["wrong_result"]}
    results = [_value(answer, g) for g in key["gold"]]
    why = [r for r in results if r != "ok"]
    if group in KIND and rules.direction({"type": KIND[group], "gold_values": key["gold"]}, answer) is False:
        why.append("wrong_direction")
    return {"outcome": "wrong", "why": why} if why else {"outcome": "right"}


def _value(answer: str, gold: dict) -> str:
    """The published value check, plus the sign of a line that can go either way."""
    result = rules.check_value(answer, gold, rules.V3)
    if not gold.get("signed"):
        return result
    if result == "sign_missing" and any(re.search(rf"\b{w}\b", answer, re.I) for w in gold["negative"]):
        return "ok"
    if result == "ok" and Decimal(gold["value"]) > 0:
        hits = [n for n in rules.amounts(rules.plain(answer)) if rules._equals(n, Decimal(gold["value"]), gold["unit"], 2)]
        if hits and all(n.negative for n in hits):
            return "sign_wrong"
    return result


def same_cell(key: dict, record: dict) -> bool | None:
    """The verified facts are the gold cells: same filing and year, same printed figure, same row label."""
    if not record.get("facts") or isinstance(record["facts"][0], str):
        return None

    def letters(text):
        return "".join(c for c in text.lower() if c.isalpha())

    have = {(f["ticker"], f["fiscal_year"], f["printed"].strip("$() "), letters(f["row_label"])) for f in record["facts"]}
    return all((g["ticker"], g["fiscal_year"], g["displayed"].strip("$()% "), letters(g["label"])) in have for g in key["gold"])


def interval(first: list[int], second: list[int], seed: int = 0) -> tuple[float, float]:
    """95% bootstrap interval of mean(first) - mean(second), resampling questions."""
    rng, n = random.Random(seed), len(first)
    gaps = [a - b for a, b in zip(first, second)]
    means = sorted(sum(rng.choices(gaps, k=n)) / n for _ in range(DRAWS))
    return means[int(DRAWS * 0.025)], means[int(DRAWS * 0.975) - 1]


def summarize(keys: list[dict], scored: dict[str, dict]) -> dict:
    out: dict = {"groups": {}}
    for group in dict.fromkeys(k["group"] for k in keys):
        out["groups"][group] = dict(Counter(scored[k["id"]]["outcome"] for k in keys if k["group"] == group))
    ids = [k["id"] for k in keys if k["group"] in SUPPORTED]
    count = Counter(scored[i]["outcome"] for i in ids)
    given = count["right"] + count["wrong"]
    out["supported"] = {"n": len(ids), **count, "wrong_among_answers": rules.share(count["wrong"], given),
                        "coverage": rules.share(given, len(ids)), "right": rules.share(count["right"], len(ids))}
    # what the reader is told about an answer: read from tags, tags with a measure chosen by the model, or text
    labels: dict[str, Counter] = {}
    for i in ids:
        if scored[i]["outcome"] in ("right", "wrong") and scored[i].get("label"):
            labels.setdefault(scored[i]["label"], Counter())[scored[i]["outcome"]] += 1
    out["by_label"] = {name: {**c, "wrong_among_answers": rules.share(c["wrong"], sum(c.values()))} for name, c in labels.items()}
    should = [k["id"] for k in keys if k["group"] == "unanswerable"]
    refused = [k["id"] for k in keys if k["group"] != "ambiguous" and scored[k["id"]]["outcome"] in ("refused", "asked")]
    out["refusals"] = {"precision": rules.share(len(set(should) & set(refused)), len(refused)),
                       "recall": rules.share(len(set(should) & set(refused)), len(should))}
    return out


def read(path: Path) -> tuple[dict, dict[str, dict]]:
    lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    return lines[0]["header"], {x["id"]: x for x in lines[1:]}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--answers", type=Path, nargs="+", required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    keys = [json.loads(x) for x in args.key.read_text(encoding="utf-8").splitlines()]
    result: dict = {"systems": {}, "compared": {}}
    outcomes: dict[str, dict] = {}
    for path in args.answers:
        header, records = read(path)
        missing = [k["id"] for k in keys if k["id"] not in records]
        assert not missing, f"{path}: {len(missing)} questions have no answer yet"
        scored = {k["id"]: {**judge(k, records[k["id"]]), "same_cell": same_cell(k, records[k["id"]]),
                            "label": records[k["id"]].get("verification")} for k in keys}
        outcomes[header["system"]] = scored
        times = [(records[k["id"]].get("latency_ms") or {}).get("total_ms") for k in keys]
        tokens = [sum(c.get("prompt_tokens") or 0 for c in records[k["id"]]["calls"]) for k in keys]
        result["systems"][header["system"]] = {
            "header": header, **summarize(keys, scored), "latency_ms": rules._percentiles(times), "prompt_tokens": rules._percentiles(tokens),
            "without_model": rules.share(sum(not records[k["id"]]["calls"] for k in keys), len(keys)), "rows": scored}
    ids = [k["id"] for k in keys if k["group"] in SUPPORTED]
    new = outcomes.get("facts")
    for name, old in outcomes.items():
        if new and name != "facts":
            result["compared"][f"facts minus {name}"] = {
                kind: {"difference": sum((new[i]["outcome"] == kind) - (old[i]["outcome"] == kind) for i in ids) / len(ids),
                       "interval": interval([new[i]["outcome"] == kind for i in ids], [old[i]["outcome"] == kind for i in ids])}
                for kind in ("wrong", "right")}
    if args.out:
        args.out.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({**result, "systems": {k: {a: b for a, b in v.items() if a not in ("rows", "header")} for k, v in result["systems"].items()}}, indent=1))


if __name__ == "__main__":
    main()
