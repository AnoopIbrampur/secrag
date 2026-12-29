"""Write docs/results-v2.md: the second locked test and its decision. No number is typed by hand.

    python -m eval.bench.report_v2
"""

from __future__ import annotations

import json

from . import metrics, run_retrieval
from .score_answers import mcnemar

PREVIOUS, NEW = "previous", "final"
TYPES = (("numeric", "single figure"), ("compare_years", "two years compared"),
         ("compare_companies", "two companies compared"), ("ambiguous_period", "no year stated"),
         ("prose", "written text"), ("unanswerable", "not answerable, should refuse"))


def decide(search: dict, answers: dict) -> tuple[bool, str]:
    """The rule in docs/test-protocol-v2.md, written before the test was run."""
    if search["low"] <= 0:
        return False, "Search did not improve with an interval above zero, so the previous search stays."
    if answers["diff"] < 0:
        return False, "Search improved but fewer questions were handled correctly, so the previous search stays."
    return True, "Search improved with an interval above zero and answers did not get worse, so the new search ships."


def paired(previous: list[dict], new: list[dict], value, keep=lambda row: True) -> dict | None:
    """Both means and their paired difference over the same questions."""
    if [r["id"] for r in previous] != [r["id"] for r in new]:
        raise SystemExit("the two runs do not cover the same questions")
    a, b = ([float(value(r)) for r in rows if keep(r)] for rows in (previous, new))
    if not a:
        return None
    return {"previous": sum(a) / len(a), "new": sum(b) / len(b), "a": a, "b": b,
            **metrics.paired_bootstrap(b, a)}


def line(label: str, d: dict | None) -> list[str]:
    return [] if d is None else [
        f"| {label} | {d['previous']:.3f} | {d['new']:.3f} | "
        f"{d['diff']:+.3f} [{d['low']:+.3f}, {d['high']:+.3f}] | {d['n']} |"]


def section(rows: tuple[list, list], value, overall: str) -> tuple[dict, list[str]]:
    total = paired(*rows, value)
    out = ["| | Previous | New | Difference (95% interval) | n |", "|---|---|---|---|---|",
           *line(f"**{overall}**", total)]
    for kind, label in TYPES:
        out += line(f"- {label}", paired(*rows, value, lambda r, kind=kind: r["type"] == kind))
    return total, out


def corrected(rows: list[dict], corrections: list[dict], system: str) -> list[dict]:
    """The same rows with the re-read's verdicts. Every correction must change a verdict."""
    wanted = {c["id"]: c["correct"] for c in corrections if c["system"] == system}
    changed = [r["id"] for r in rows if r["id"] in wanted and bool(r["correct"]) != wanted[r["id"]]]
    if set(changed) != set(wanted):
        raise SystemExit(f"re-read does not match the {system} run: {sorted(set(wanted) - set(changed))}")
    return [{**r, "correct": wanted.get(r["id"], r["correct"])} for r in rows]


def reread_section(rows: tuple[list, list], path) -> tuple[dict | None, list[str]]:
    if not path.exists():
        return None, []
    data = json.loads(path.read_text(encoding="utf-8"))
    fixed = tuple(corrected(r, data["corrections"], s) for r, s in zip(rows, (PREVIOUS, NEW)))
    d = paired(*fixed, lambda r: bool(r["correct"]))
    return d, ["## Checking the scorer", "", data["note"], "",
               f"It disagreed with the scorer on {len(data['corrections'])} of {sum(data['read'].values())}. "
               "The scorer's mistakes favoured the new system, so the corrected gain is smaller:", "",
               "| | Previous | New | Difference (95% interval) | n |", "|---|---|---|---|---|",
               *line("Handled correctly, after the re-read", d), "",
               "| Question | System | Re-read verdict | Why |", "|---|---|---|---|",
               *(f"| {c['id']} | {'new' if c['system'] == NEW else 'previous'} | "
                 f"{'right' if c['correct'] else 'wrong'} | {c['why']} |" for c in data["corrections"]), ""]


def build(results=None) -> tuple[str, dict]:
    bench, default = run_retrieval.places("v2")
    results = results or default
    found = [json.loads((results / f"retrieval_test_{p}.json").read_text())
             for p in ("dense_filter", "units")]
    scored = [json.loads((results / f"answers_test_{s}.score.json").read_text())
              for s in (PREVIOUS, NEW)]
    if len({d["benchmark_sha256"] for d in (*found, *scored)}) != 1:
        raise SystemExit("the runs used different versions of the questions")
    prose = {q["id"] for q in found[0]["questions"] if q["type"] == "prose"}  # left out by the protocol
    if any(set(d["skipped"]) - prose for d in scored):
        raise SystemExit("an answer run is not finished")
    passages, t1 = section(tuple(d["questions"] for d in found),
                           lambda r: r["metrics"]["complete_sent"], "All answerable questions")
    answer_rows = tuple([r for r in d["rows"] if r["type"] != "prose"] for d in scored)
    answers, t2 = section(answer_rows, lambda r: bool(r["correct"]), "All questions except written text")
    test = mcnemar(*([bool(v) for v in answers[k]] for k in "ab"))
    refused = paired(*answer_rows, lambda r: r["abstained"], lambda r: r["type"] != "unanswerable")
    ships, why = decide(passages, answers)
    wrong = paired(*answer_rows, lambda r: not r["correct"] and not r["abstained"],
                   lambda r: r["type"] != "unanswerable")
    checked, t3 = reread_section(answer_rows, results / "reread.json")
    sent = [sum(r["metrics"]["passages_sent"] for r in d["questions"]) / len(d["questions"]) for d in found]
    errors = [sum(bool(r["error"]) for r in rows) for rows in answer_rows]
    fixed, broke = (sum(x < y for x, y in zip(*pair)) for pair in
                    ((answers["a"], answers["b"]), (answers["b"], answers["a"])))
    text = "\n".join([
        "# Second locked test", "",
        "Generated by `python -m eval.bench.report_v2` from `eval/results/v2/`. Rules, written first: "
        "[test protocol 2](test-protocol-v2.md).", "", f"**{why}**", "",
        "## Search: was every needed passage given to the model?", "", *t1, "",
        f"Average passages per question: {sent[0]:.1f} before, {sent[1]:.1f} now.", "",
        "## Answers: was the question handled correctly?", "", *t2, "",
        f"The new search fixed {fixed} questions and broke {broke} (exact McNemar p = {test['p']:.2g}). "
        f"Provider errors: {errors[0]} and {errors[1]}, counted as wrong.", "",
        "| | Previous | New | Difference (95% interval) | n |", "|---|---|---|---|---|",
        *line("Answerable questions refused (lower is better)", refused),
        *line("Answerable questions given a wrong answer (lower is better)", wrong), "", *t3,
        f"Generator `{scored[1]['header']['model']}`. Written-text answers were not scored: no independent "
        "judge was available. Same 14 companies as the first test, so this shows the change holds for new "
        "questions, not for new companies.", ""])
    return text, {"ships": ships, "search": passages, "answers": answers, "reread": checked, "fixed": fixed, "broke": broke}


if __name__ == "__main__":
    written, outcome = build()
    (run_retrieval.ROOT / "docs" / "results-v2.md").write_text(written, encoding="utf-8")
    print(written)
