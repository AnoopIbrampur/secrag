"""Effect of the answer-fit checks on saved answers: wrong answers removed, right answers lost.

    python -m eval.bench.fit_report [--held-out] [--show]

Each check is measured alone and then all together, by replaying the saved replies. Scores
come from the saved score files, so a refused answer is never scored again.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter

from eval.bench import replay
from secrag import fit, store


def verdicts(run: str) -> dict[str, str]:
    rows = json.loads((replay.RESULTS / f"{run}.score.json").read_text(encoding="utf-8"))["rows"]
    return {r["id"]: "right" if r["correct"] else "refused" if r["abstained"] else "wrong" for r in rows}


def effect(run: str, saved, checks) -> tuple[Counter, list]:
    known, count, refused = verdicts(run), Counter(), []
    for record in replay.records(run):
        if record["row"]["expected"] != "answered" or record["status"] != "answered":
            continue
        kind = known[record["id"]]
        count[kind] += 1
        new = replay.replay(record, saved, checks)
        if new.status != "answered":
            count[f"{kind} refused"] += 1
            refused.append((kind, record, new))
    return count, refused


def prose_refused(run: str, saved) -> tuple[int, list]:
    """Written-text answers the checks would refuse. They have no score here, so each is shown."""
    answered = [r for r in replay.records(run, prose=True) if r["status"] == "answered"]
    out = [(r, new) for r in answered
           if (new := replay.replay(r, saved, fit.CHECKS)).status != "answered"]
    return len(answered), out


def main() -> None:
    parser = argparse.ArgumentParser(prog="fit_report")
    parser.add_argument("--held-out", action="store_true")
    parser.add_argument("--show", action="store_true", help="print each refused answer")
    args = parser.parse_args()
    saved = replay.Saved(store.load("v2u"))
    for run in replay.HELD_OUT if args.held_out else replay.DEVELOPMENT:
        print(run)
        for checks in [(c,) for c in fit.CHECKS] + [fit.CHECKS]:
            count, refused = effect(run, saved, checks)
            print(f"  {'all' if len(checks) > 1 else checks[0]:15} wrong {count['wrong refused']:2} of "
                  f"{count['wrong']:2} refused | right {count['right refused']:2} of {count['right']:2} lost")
        for kind, record, new in refused if args.show else []:
            print(f"    {kind.upper():5} {record['id']} {new.answer} | {record['question']}\n"
                  f"          {record['answer'][:330]}")


    # Written-text questions were only ever answered with the earlier search.
    run = "answers_test_final" if args.held_out else "answers_dev_final"
    total, refused = prose_refused(run, saved)
    print(f"{run}, written-text questions: {len(refused)} of {total} answers refused")
    for record, new in refused if args.show else []:
        print(f"    {record['id']} {new.answer} | {record['question']}\n          {record['answer'][:330]}")


if __name__ == "__main__":
    main()
