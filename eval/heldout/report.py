"""The breakdowns the protocol promises beside the main score.

    python -m eval.heldout.report --dir eval/results/locked-v4

Reads results.json, the raw answers and causes.json from DIR and writes DIR/analysis.json. Changes no score. Like
score.py it must run in a checkout that holds the filings the questions are about.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from secrag import store
from eval.bench import score_answers as rules
from eval.heldout.score import SUPPORTED, interval

# A was interrupted by the laptop's lid. From this question on it ran at full speed (docs/test-protocol-v4.md).
TIMED_FROM = "h1-note-021"
INTERRUPTED = "h1-note-010"
_FIGURE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def figures(answer: str) -> list[str]:
    """The figures an answer states, without citation marks, dates and bare years."""
    text = re.sub(r"\[\d+(?:,\s*\d+)*\]", " ", answer)
    text = re.sub(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}(?:, \d{4})?", " ", text)
    found = [f.rstrip(",.") for f in _FIGURE.findall(text)]
    return [f for f in found if not re.fullmatch(r"(?:19|20)\d\d", f)]


def cited_text(record: dict, texts: dict) -> str:
    used = set(rules.markers(record["answer"]))
    return " ".join(texts[s["id"]] for s in record["sources"] if s["n"] in used)


def in_cited(record: dict, texts: dict) -> bool | None:
    """Whether every figure in the answer is printed in a passage it cites. None when it states or cites nothing."""
    stated, text = figures(record["answer"]), cited_text(record, texts)
    if not stated or not text:
        return None
    printed = set(f.rstrip(",.") for f in _FIGURE.findall(text))
    return all(f in printed for f in stated)


def counted_as(outcome: str, a: dict, c: dict, ids: list[str]) -> dict:
    """The comparison with A's interrupted question counted as `outcome`."""
    old = {i: outcome if i == INTERRUPTED else a[i]["outcome"] for i in ids}
    return {kind: {"facts": sum(c[i]["outcome"] == kind for i in ids), "passages": sum(old[i] == kind for i in ids),
                   "interval": interval([c[i]["outcome"] == kind for i in ids], [old[i] == kind for i in ids])} for kind in ("wrong", "right")}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", type=Path, required=True)
    args = parser.parse_args(argv)
    keys = [json.loads(x) for x in (args.dir / "key.jsonl").read_text(encoding="utf-8").splitlines()]
    systems = json.loads((args.dir / "results.json").read_text(encoding="utf-8"))["systems"]
    causes = json.loads((args.dir / "causes.json").read_text(encoding="utf-8"))
    records = {n: {r["id"]: r for r in map(json.loads, (args.dir / f"{n}.jsonl").read_text(encoding="utf-8").splitlines()[1:])} for n in systems}
    index = store.load("v2u")
    texts = dict(zip(index.ids, index.texts))
    a, c = systems["passages"]["rows"], systems["facts"]["rows"]
    ids = [k["id"] for k in keys if k["group"] in SUPPORTED]
    out: dict = {"interrupted_question": {o: counted_as(o, a, c, ids) for o in ("right", "wrong")}}

    for name in ("facts", "passages"):
        wrong = {i for i in ids if systems[name]["rows"][i]["outcome"] == "wrong"}
        assert wrong == set(causes[name]), f"{name}: causes.json does not match the wrong answers"
    out["causes"] = {n: dict(Counter(causes[n].values())) for n in ("facts", "passages")}
    out["changed"] = dict(Counter(f"{a[i]['outcome']} -> {c[i]['outcome']}" for i in ids if a[i]["outcome"] != c[i]["outcome"]))

    # Smaller groups. Nothing was decided on them
    some = {"close to the label": [k["id"] for k in keys if k["id"] in set(ids) and k["style"] == "plain"],
            "everyday words": [k["id"] for k in keys if k["id"] in set(ids) and k["style"] == "everyday"],
            "one part of a company": [k["id"] for k in keys if k["group"] == "part"]}
    out["smaller_groups"] = {name: {"n": len(part), **{kind: {
        "passages": sum(a[i]["outcome"] == kind for i in part), "facts": sum(c[i]["outcome"] == kind for i in part),
        "interval": interval([c[i]["outcome"] == kind for i in part], [a[i]["outcome"] == kind for i in part])} for kind in ("right", "wrong")}}
        for name, part in some.items()}

    # Text answers are read by a model and are not part of any of these
    figured = [k["id"] for k in keys if k["group"] != "text"]
    label = {"supported": ids, "all_but_text": figured}
    out["by_label"] = {name: {lab: rules.share(sum(c[i]["outcome"] == "wrong" for i in some if c[i]["label"] == lab),
                                             sum(c[i]["outcome"] in ("right", "wrong") for i in some if c[i]["label"] == lab))
                              for lab in ("verified", "interpreted", "text_supported")} for name, some in label.items()}
    out["by_choice_of_metric"] = {}
    for i in ids:
        r = records["facts"][i]
        how = r["reading"]["read_by"] if r["mode"] == "facts" and r["reading"] else "text"
        out["by_choice_of_metric"].setdefault(how, Counter())[c[i]["outcome"]] += 1
    out["same_cell"] = dict(Counter(str(c[i]["same_cell"]) for i in ids if c[i]["outcome"] == "right" and records["facts"][i]["mode"] == "facts"))
    out["same_name_other_tag"] = [i for i in ids if c[i]["outcome"] == "refused" and "tag it differently" in (records["facts"][i]["answer"] or "")]

    out["figures_printed_in_cited_passage"] = {}
    for name in ("passages", "facts"):
        rows = systems[name]["rows"]
        got = {o: [in_cited(records[name][i], texts) for i in ids if rows[i]["outcome"] == o and records[name][i].get("mode") != "facts"] for o in ("right", "wrong")}
        out["figures_printed_in_cited_passage"][name] = {o: dict(Counter(map(str, v))) for o, v in got.items()}

    order = [k["id"] for k in keys]
    timed = list(records["passages"])[list(records["passages"]).index(TIMED_FROM):]
    out["latency_ms_same_questions"] = {n: rules._percentiles([records[n][i]["latency_ms"]["total_ms"] for i in timed]) for n in systems}
    out["model_calls"] = {n: sum(len(records[n][i]["calls"]) for i in order) for n in systems}
    out["output_tokens"] = {n: sum(x.get("output_tokens") or 0 for i in order for x in records[n][i]["calls"]) for n in systems}
    out["prompt_tokens"] = {n: sum(x.get("prompt_tokens") or 0 for i in order for x in records[n][i]["calls"]) for n in systems}
    (args.dir / "analysis.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
