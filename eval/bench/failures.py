"""Sort every saved wrong or withheld answer by cause, and print the counts.

    python -m eval.bench.failures

Causes were assigned by a language model reading each answer beside the reference and the XBRL
tag of the figure given. No person has reviewed them.
"""

from __future__ import annotations

from collections import Counter

from eval.bench import replay, report_v3, score_answers
from secrag import store

RUNS = ("v2/answers_test_final", "v3/answers_test_final", "round4/answers_test_final")
# cause -> what has to change to fix it
FIX = {
    "wrong metric": "validation: compare the tagged concept, not the printed label",
    "wrong period": "validation: compare the tagged period",
    "segment or parent only": "validation: compare the tagged dimensions",
    "unit or scale": "validation: take the scale from the tag",
    "sign or direction": "validation: work out direction from signed values",
    "wrong conclusion": "validation: calculate the comparison in code",
    "missing evidence": "retrieval: look the fact up when search does not return it",
    "scorer error": "none: the answer is right",
}
CAUSES = {
    "wrong metric": """v2-cmpc-004 v2-cmpc-007 v2-cmpc-014 v2-cmpc-020 v2-cmpc-021 v2-cmpc-027 v2-cmpy-017
        v2-cmpy-023 v2-num-026 v2-num-050 v2-num-060 v3-cmpc-002 v3-cmpc-005 v3-cmpc-015 v3-cmpc-022
        v3-cmpc-036 v3-cmpc-037 v3-cmpc-040 v3-cmpc-041 v3-cmpy-001 v3-cmpy-015 v3-cmpy-040 v3-num-001
        num-012 num-023 num-046 cmpc-001""",
    "wrong period": "v2-cmpy-018 v2-num-059 cmpy-012",
    "segment or parent only": "v2-cmpc-016 v2-cmpy-022 cmpy-009",
    "unit or scale": "v3-cmpy-045 v3-num-039",
    "sign or direction": "cmpy-002",
    "wrong conclusion": "v3-cmpc-019 v3-cmpc-033",
    "missing evidence": """v2-cmpy-001 v2-cmpy-012 v2-num-058 v3-cmpc-009 v3-cmpc-016 v3-cmpc-017 v3-cmpc-027
        v3-cmpc-035 v3-cmpc-049 v3-cmpy-019 v3-cmpy-041 cmpc-004""",
    "scorer error": "v3-cmpc-003 v3-cmpc-045",
}


def causes() -> dict[str, str]:
    out: dict[str, str] = {}
    for cause, ids in CAUSES.items():
        for i in ids.split():
            if f"test-{i}" in out:
                raise SystemExit(f"{i} has two causes")
            out[f"test-{i}"] = cause
    return out


def main() -> None:
    known, saved = causes(), replay.Saved(store.load("v2u"))
    chunks = score_answers.chunk_lookup("v2u")
    shown, withheld, seen = Counter(), Counter(), set()
    refused = errors = total = 0
    for run in RUNS:
        for row in report_v3.outcomes(run, saved, chunks):
            total += 1
            errors += row["before"] == "error"
            refused += row["before"] == "refused"
            if row["before"] == "wrong":
                seen.add(row["id"])
                (withheld if row["after"] == "refused" else shown)[known.get(row["id"], "?")] += 1
    print(f"{total} answerable questions: {sum(shown.values())} wrong answers shown, "
          f"{sum(withheld.values())} wrong answers withheld by the fit check, {refused} other refusals, "
          f"{errors} timeouts.\n")
    print("| Cause | Shown | Withheld | What fixes it |\n|---|---|---|---|")
    for cause in FIX:
        print(f"| {cause} | {shown[cause]} | {withheld[cause]} | {FIX[cause]} |")
    if seen != set(known):
        raise SystemExit(f"causes do not match the runs: {sorted(seen ^ set(known))}")


if __name__ == "__main__":
    main()
