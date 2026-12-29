"""Practise the held-out procedure on filings that were already used, to find faults in the sampler and the scorer.

    python -m eval.heldout.rehearse --out eval/repro/rehearsal --seed 7 [--ask 28]

Draws rows as eval.heldout.sample does, words them by template instead of by a writer, and scores the answers that
need no model. `--ask N` also writes N of the questions left over, for eval/heldout/run.py. The questions are
development data: a system may be changed after reading them, so their scores say nothing about new questions.
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from secrag import config, factstore, resolve, scope, verified
from secrag.compute import short_name
from eval.heldout import sample, score

STATUS = {"verified": "answered", "ambiguous": "needs_clarification"}


def word(brief: dict, names: list[str]) -> str:
    """A plain question for a brief about printed figures."""
    row, group = brief["rows"][0], brief["group"]
    line, year = row["row"], row["fiscal_year"]
    line = line if line[:2].isupper() else line[0].lower() + line[1:]
    if group == "companies":
        return f"Which had higher {brief['line']} in fiscal {year}, {names[0]} or {names[1]}, and what were the figures?"
    if group == "years":
        return f"How did {names[0]}'s {brief['line']} change from fiscal {year} to fiscal {brief['rows'][1]['fiscal_year']}?"
    if group == "calculation":
        return f"What was {names[0]}'s {brief['line']} in fiscal {year}?"
    heading = row["heading"].strip(" :")
    under = f" ({heading})" if heading and len(line.split()) < 3 else ""
    where = f", according to the table \"{row['caption'].split(' / ')[0]}\"" if group in ("note", "part") else ""
    return f"What was {names[0]}'s {line}{under} in fiscal {year}{where}?"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=config.ROOT)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--ask", type=int, default=0)
    args = parser.parse_args(argv)
    if args.seed == sample.SEED:
        parser.error("that seed is reserved for the held-out filings")
    keys = [d for d in sample.draw(args.root, args.seed) if d["group"] in sample.SIZES]
    store = factstore.load()
    manifest = {"filings": list(store.filings.values())}
    counts: dict = defaultdict(Counter)
    left: dict[str, list[dict]] = defaultdict(list)
    for key in keys:
        names = [short_name(g["ticker"], c) for g, c in zip(key["gold"], key["company"])]
        question = word(sample.brief(key), names)
        plan = resolve.plan(question, scope.resolve(question, manifest), store)
        if isinstance(plan, resolve.Unresolved):
            counts[key["group"]]["left to the model"] += 1
            left[key["group"]].append({"id": key["id"], "question": question})
            continue
        result = verified.ask(question, store)
        verdict = score.judge(key, {"status": STATUS.get(result["verification"], "abstained"), "answer": result["answer"]})
        counts[key["group"]][verdict["outcome"]] += 1
        if verdict["outcome"] != "right":
            print(verdict["outcome"].upper(), verdict.get("why", ""), question, "| printed:", [g["displayed"] for g in key["gold"]], "| answer:", result["answer"][:240])
    args.out.mkdir(parents=True, exist_ok=True)
    rng, pool = random.Random(args.seed), {g: q[:] for g, q in left.items()}
    asked: list[dict] = []
    while len(asked) < args.ask and any(pool.values()):  # one from each group in turn
        for group in [g for g in pool if pool[g]]:
            if len(asked) < args.ask:
                asked.append(pool[group].pop(rng.randrange(len(pool[group]))))
    for name, items in (("gold", keys), ("questions", asked)):
        (args.out / f"{name}.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items), encoding="utf-8")
    for group, found in counts.items():
        print(f"{group:12}", dict(found))


if __name__ == "__main__":
    main()
