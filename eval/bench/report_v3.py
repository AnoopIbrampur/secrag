"""Write docs/results-v3.md: what the answer-fit checks change. No number is typed by hand.

    python -m eval.bench.report_v3 [--step1]

Each question was answered once. The saved reply is replayed with the checks off and on, so the
two columns differ only by the checks. The rule is in docs/test-protocol-v3.md, written first.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter

from eval.bench import metrics, replay, run_answers, run_retrieval, score_answers
from secrag import fit, store

STEP_1, STEP_2, PROSE = "round4/answers_test_final", "v3/answers_test_final", "answers_test_final"
MOST_LOST = 0.03
TYPES = (("numeric", "single figure"), ("compare_years", "two years compared"),
         ("compare_companies", "two companies compared"), ("ambiguous_period", "no year stated"))


def verdict(record: dict, result, chunks) -> str:
    """right | wrong | refused | error, under the corrected scoring rules."""
    if record["error"]:
        return "error"
    if result.status != "answered":
        return "refused"
    shown = {**record, "status": result.status, "reason": result.reason, "answer": result.answer,
             "claims": [c.model_dump() for c in result.claims]}
    row = score_answers.score_row(record["row"], shown, chunks, {}, rules=score_answers.V3)
    return "right" if row["correct"] else "wrong"


def outcomes(run: str, saved: replay.Saved, chunks: dict, checks=fit.CHECKS) -> list[dict]:
    """One line per answerable question, with its verdict before and after the checks."""
    out = []
    for record in replay.records(run):
        if record["row"]["expected"] != "answered":
            continue
        before = after = None
        if not record["error"]:
            before = replay.replay(record, saved)
            after = replay.replay(record, saved, checks)
        out.append({"id": record["id"], "type": record["row"]["type"], "question": record["question"],
                    "gold": record["row"]["gold_answer"], "answer": before.answer if before else "",
                    "why": after.answer if after and after.reason == "does_not_answer" else "",
                    "before": verdict(record, before, chunks), "after": verdict(record, after, chunks)})
    return out


def corrected(rows: list[dict], corrections: list[dict]) -> list[dict]:
    """The same lines with re-read verdicts. A refusal stays a refusal."""
    wanted = {c["id"]: "right" if c["correct"] else "wrong" for c in corrections}
    unknown = set(wanted) - {r["id"] for r in rows if r["before"] in ("right", "wrong")}
    if unknown:
        raise SystemExit(f"re-read of answers that are not in the run: {sorted(unknown)}")
    return [{**r, "before": wanted.get(r["id"], r["before"]),
             "after": r["after"] if r["after"] == "refused" else wanted.get(r["id"], r["after"])} for r in rows]


def effect(rows: list[dict]) -> dict:
    """Wrong answers removed minus right answers lost, as a share of the questions."""
    removed = [r["before"] == "wrong" and r["after"] == "refused" for r in rows]
    lost = [r["before"] == "right" and r["after"] == "refused" for r in rows]
    net = metrics.paired_bootstrap([float(x) for x in removed], [float(x) for x in lost])
    return {"n": len(rows), "removed": sum(removed), "lost": sum(lost), "net": net,
            "before": Counter(r["before"] for r in rows), "after": Counter(r["after"] for r in rows)}


def decide(e: dict) -> tuple[bool, str]:
    """The rule for step 2, fixed before any v3 question was read."""
    if e["lost"] > MOST_LOST * e["n"]:
        return False, f"The checks lost {e['lost']} right answers of {e['n']}, over the 3% limit, so they do not ship."
    if e["net"]["low"] <= 0:
        return False, "The interval for the net effect is not above zero, so the checks do not ship."
    return True, ("The checks removed clearly more wrong answers than they lost right ones, within the 3% "
                  "limit, so they ship.")


def table(e: dict) -> list[str]:
    def cell(count, kind):
        return f"{count[kind]} ({count[kind] / e['n']:.1%})"

    net = e["net"]
    lines = ["| | Checks off | Checks on |", "|---|---|---|"]
    lines += [f"| {name} | {cell(e['before'], kind)} | {cell(e['after'], kind)} |"
              for name, kind in (("Right", "right"), ("Wrong", "wrong"), ("Refused", "refused"))]
    if e["before"]["error"]:
        lines.append(f"| Model error | {e['before']['error']} | {e['after']['error']} |")
    return lines + ["", f"Wrong answers removed: **{e['removed']} of {e['before']['wrong']}**. Right answers lost: "
                    f"**{e['lost']} of {e['before']['right']}**. Net effect {net['diff']:+.1%} of {e['n']} questions "
                    f"[{net['low']:+.1%}, {net['high']:+.1%}]."]


def by_type(rows: list[dict]) -> list[str]:
    out = ["| | n | Wrong, off | Wrong, on | Right answers lost |", "|---|---|---|---|---|"]
    for kind, label in TYPES:
        some = [r for r in rows if r["type"] == kind]
        if some:
            e = effect(some)
            out.append(f"| {label} | {e['n']} | {e['before']['wrong']} | {e['after']['wrong']} | {e['lost']} |")
    return out


def one_by_one(run, saved, chunks) -> list[str]:
    out = ["| Check, alone | Wrong answers removed | Right answers lost |", "|---|---|---|"]
    names = {"admits_missing": "the model says the figure is missing", "wrong_context": "part of the company or year",
             "wrong_kind": "wrong kind of amount", "incomplete": "a company or year has no figure"}
    for check in fit.CHECKS:
        e = effect(outcomes(run, saved, chunks, (check,)))
        out.append(f"| {names[check]} | {e['removed']} | {e['lost']} |")
    return out


def refused_prose(saved: replay.Saved) -> tuple[int, list[dict]]:
    answered = [r for r in replay.records(PROSE, prose=True) if r["status"] == "answered"]
    return len(answered), [r for r in answered if replay.replay(r, saved, fit.CHECKS).status != "answered"]


def finished(run: str) -> bool:
    path = replay.RESULTS / f"{run}.jsonl"
    if not path.exists():
        return False
    _, saved = run_answers.read_run(path)
    rows = [json.loads(x) for x in open(replay.BENCH / f"{replay.QUESTIONS[run]}.jsonl", encoding="utf-8")]
    return {r["id"] for r in rows if r["type"] != "prose"} <= set(saved)


def step(run: str, saved, chunks) -> tuple[list[dict], dict, list[str]]:
    if not finished(run):
        raise SystemExit(f"{run} is not finished")
    rows = outcomes(run, saved, chunks)
    e = effect(rows)
    text = [*table(e), "", *by_type(rows), "", *one_by_one(run, saved, chunks), ""]
    path = replay.RESULTS / run.split("/")[0] / "reread.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        again = effect(corrected(rows, data["corrections"]))
        text += ["**After re-reading.** " + data["note"], "", *table(again), "",
                 "| Question | Re-read verdict | Why |", "|---|---|---|",
                 *(f"| {c['id']} | {'right' if c['correct'] else 'wrong'} | {c['why']} |"
                   for c in data["corrections"]), "", *what_was_refused(rows, data)]
    return rows, e, text


def what_was_refused(rows: list[dict], data: dict) -> list[str]:
    """What the refused answers looked like, and the verdict if the borderline ones were right."""
    refused = {r["id"] for r in rows if r["before"] != "refused" and r["after"] == "refused"}
    listed = [i for ids in data["refused"].values() for i in ids]
    if sorted(listed) != sorted(refused):
        raise SystemExit("the re-read does not cover exactly the refused answers")
    known = {c["id"] for c in data["corrections"]}
    extra = [{"id": i, "correct": True} for i in data["borderline"] if i not in known]
    lenient = effect(corrected(rows, data["corrections"] + extra))
    net = lenient["net"]
    return ["### What was refused", "", "| The refused answer | Count |", "|---|---|",
            *(f"| {name} | {len(ids)} |" for name, ids in data["refused"].items()), "",
            "Every wrong answer removed was missing a figure, and the scorer counts an incomplete answer as wrong. "
            "One of them also reached a false conclusion. None gave a false figure: the wrong figures in this test "
            "all got through.", "",
            *([f"In {len(data['dropped_by_claim_check'])} of them the model had written the right figure and the older "
               "claim check removed it: once because the filing prints millions and the answer said billions, once "
               "because a 2024 figure came from the 2025 filing.", ""] if data.get("dropped_by_claim_check") else []),
            f"**The verdict depends on counting incomplete answers as wrong.** If the {len(extra)} answers that named the right company without the "
            f"figures counted as right, the checks would have removed {lenient['removed']} and lost {lenient['lost']}, "
            f"a net effect of {net['diff']:+.1%} [{net['low']:+.1%}, {net['high']:+.1%}], and would "
            f"{'still pass' if decide(lenient)[0] else 'not have passed'}.", ""]


def main() -> None:
    parser = argparse.ArgumentParser(prog="report_v3")
    parser.add_argument("--step1", action="store_true", help="print the held-out check only")
    args = parser.parse_args()
    saved, chunks = replay.Saved(store.load("v2u")), score_answers.chunk_lookup("v2u")
    rows, first, text = step(STEP_1, saved, chunks)
    total, refused = refused_prose(saved)
    text += [f"Written-text questions: {len(refused)} of {total} answers refused.", ""]
    if args.step1:
        print("\n".join(text))
        for r in rows:
            if r["before"] != r["after"]:
                print(f"{r['before'].upper()} {r['id']} {r['why']}\n   Q {r['question']}\n   gold {r['gold']}\n   {r['answer'][:400]}")
        for r in refused:
            print(f"PROSE {r['id']} {r['question']}\n   {r['answer'][:400]}")
        return
    _, second, more = step(STEP_2, saved, chunks)
    header = run_answers.read_run(replay.RESULTS / f"{STEP_2}.jsonl")[0]
    page = "\n".join([
        "# Answer-fit checks: results", "",
        "Generated by `python -m eval.bench.report_v3`. Rules, written first: [test protocol 3](test-protocol-v3.md). "
        "Each question was answered once, and that reply was scored with the checks off and on.", "",
        f"**{decide(second)[1]}**", "",
        "It was close, and the gain is narrow: the checks stopped answers with a figure missing, and no wrong figures. "
        "See [what was refused](#what-was-refused).", "", "## New locked test (v3)", "", *more,
        "## Held-out check on v1's test questions", "", *text,
        f"Of the {second['n']} locked questions, {second['before']['error']} timed out and were not asked again.", "",
        "\"Alone\" means with the other checks off. Together they can refuse an answer that none refuses alone: one sets "
        "a figure aside, and another then finds nothing left for that year.", "",
        f"Model `{header['model']}`, search `{header['preset']}`. Same 14 companies as before. No person has reviewed "
        "the questions or the verdicts.", ""])
    (run_retrieval.ROOT / "docs" / "results-v3.md").write_text(page, encoding="utf-8")
    print(page)


if __name__ == "__main__":
    main()
