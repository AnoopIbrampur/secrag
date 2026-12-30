"""Practise the held-out procedure on filings that were already used, to find faults in the sampler and the scorer.

    python -m eval.heldout.rehearse --seed 21 22 23 [--out eval/repro/rehearsal --ask 28]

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
from eval.heldout import sample, score, tag_lookup

STATUS = {"verified": "answered", "ambiguous": "needs_clarification"}


def word(brief: dict, names: list[str]) -> str:
    """A plain question for a brief about printed figures. It repeats the printed label, so it is easier than a
    question worded by someone else."""
    row, group = brief["rows"][0], brief["group"]
    line, year = brief["line"] if group == "calculation" else row["row"], row["fiscal_year"]
    line = line if line[:2].isupper() else line[0].lower() + line[1:]
    heading = row["heading"].strip(" :")
    line += f" ({heading})" if heading and heading.lower() not in row["row"].lower() and len(row["row"].split()) < 3 and group != "calculation" else ""
    if group == "companies":
        return f"Which had higher {line} in fiscal {year}, {names[0]} or {names[1]}, and what were the figures?"
    if group == "years":
        return f"How did {names[0]}'s {line} change from fiscal {year} to fiscal {brief['rows'][1]['fiscal_year']}?"
    where = f", according to the table \"{row['caption'].split(' / ')[0]}\"" if group in ("note", "part") else ""
    return f"What was {names[0]}'s {line} in fiscal {year}{where}?"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=config.ROOT)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--seed", type=int, nargs="+", required=True)
    parser.add_argument("--ask", type=int, default=0)
    args = parser.parse_args(argv)
    if sample.SEED in args.seed:
        parser.error("that seed is reserved for the held-out filings")
    tables = sample.read_tables(args.root)
    keys = [{**d, "id": f"s{seed}-{d['id']}"} for seed in args.seed for d in sample.draw(args.root, seed, tables=tables) if d["group"] in sample.SIZES]
    store = factstore.load()
    manifest = {"filings": list(store.filings.values())}
    counts: dict = defaultdict(Counter)
    simple, distinct, wording = Counter(), set(), {}
    left: dict[str, list[dict]] = defaultdict(list)
    for key in keys:
        names = [short_name(g["ticker"], c) for g, c in zip(key["gold"], key["company"])]
        question = word(sample.brief(key), names)
        wording[key["id"]] = question
        distinct.add(question)
        plan = resolve.plan(question, scope.resolve(question, manifest), store)
        settled = not isinstance(plan, resolve.Unresolved)
        simple["settled by rule" if settled else "passed on", score.judge(key, tag_lookup.answer(question, store, manifest))["outcome"]] += 1
        if not settled:
            counts[key["group"]]["passed on"] += 1
            left[key["group"]].append({"id": key["id"], "question": question})
            continue
        result = verified.ask(question, store)
        verdict = score.judge(key, {"status": STATUS.get(result["verification"], "abstained"), "answer": result["answer"]})
        counts[key["group"]][verdict["outcome"]] += 1
        if verdict["outcome"] != "right":
            print(verdict["outcome"].upper(), verdict.get("why", ""), question, "| printed:", [g["displayed"] for g in key["gold"]], "| answer:", result["answer"][:240])
    for group, found in counts.items():
        print(f"{group:12}", dict(found))
    print(f"{'all':12}", dict(sum(counts.values(), Counter())), f"| {len(keys)} draws, {len(distinct)} distinct questions")
    for part in ("settled by rule", "passed on"):
        print(f"simple tag lookup on those {part}:", {o: n for (p, o), n in simple.items() if p == part})
    if not args.out:
        return
    args.out.mkdir(parents=True, exist_ok=True)
    rng, pool = random.Random(args.seed[0]), {g: q[:] for g, q in left.items()}
    asked: list[dict] = []
    while len(asked) < args.ask and any(pool.values()):  # one from each group in turn
        for group in [g for g in pool if pool[g]]:
            if len(asked) < args.ask:
                asked.append(pool[group].pop(rng.randrange(len(pool[group]))))
    for name, items in (("gold", keys), ("questions", asked)):
        (args.out / f"{name}.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items), encoding="utf-8")


if __name__ == "__main__":
    main()
