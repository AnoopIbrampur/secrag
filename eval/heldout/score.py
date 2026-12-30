"""Score raw answers against the printed gold cells.

    python -m eval.heldout.score --key FILE --answers A.jsonl B.jsonl C.jsonl [--out FILE] [--text DIR]
    python -m eval.heldout.score --key FILE --answers A.jsonl B.jsonl C.jsonl --text DIR --prepare

Text answers need a reader. `--prepare` writes DIR/judge/tasks.jsonl: paragraph, question and answer in random order,
without the system's name. The reader writes judge/verdicts.jsonl next to it, and a later run counts them.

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

from secrag import grounding, scope
from eval.bench import score_answers as rules

SUPPORTED = ("statement", "note", "companies", "years", "calculation")
KIND = {"companies": "compare_companies", "years": "compare_years"}
DRAWS = 10_000
# Other ways to say in words what a label says about the sign
_ALSO = {"used": r"used|consumed|spent|(?:net )?outflows?", "loss": "loss|losses|lost", "losses": "loss|losses|lost"}


def judge(key: dict, record: dict) -> dict:
    """outcome: right | wrong | refused | asked | unfinished (the parts, not the result) | error | pending (text, needs a reader)"""
    if record.get("error"):
        return {"outcome": "error"}
    if record["status"] != "answered":
        return {"outcome": "asked" if record["status"] == "needs_clarification" else "refused"}
    group, answer = key["group"], record["answer"]
    if group == "text":
        return {"outcome": "pending"}
    if group == "unanswerable":
        return {"outcome": "wrong", "why": ["answered"]}
    if group == "ambiguous":  # both readings with their figures is as good as asking
        both = all(_shown(answer, abs(Decimal(g["value"])), g["unit"]) for g in key["gold"])
        return {"outcome": "right"} if both else {"outcome": "wrong", "why": ["one_reading"]}
    if group == "calculation":
        gold = {**key["gold"][0], "value": key["result"], "unit": "pure"}
        found = [n for n in rules.amounts(answer) if n.percent and rules._equals(n, Decimal(gold["value"]), "pure", 2)]
        if found:
            return {"outcome": "right"}
        # Both parts right and no result claimed: the question is left open, but nobody was told anything false
        parts = all(_value(answer, g) == "ok" for g in key["gold"])
        result = any(n.percent for n in rules.amounts(answer)) or re.search(r"\bpercent\b", answer, re.I)
        return {"outcome": "unfinished"} if parts and not result else {"outcome": "wrong", "why": ["wrong_result"]}
    results = [_value(answer, g) for g in key["gold"]]
    why = [r for r in results if r != "ok"]
    if group in KIND:
        way = rules.direction({"type": KIND[group], "gold_values": key["gold"]}, _comparable(answer))
        first, second = (Decimal(g["value"]) for g in key["gold"])
        if why and set(why) == {"missing"} and way and not _other_figures(answer, key["gold"]) and (
                _shown(answer, abs(first - second), key["gold"][0]["unit"], 2)
                or group == "years" and first > 0 and _shown(answer, abs(second - first) / first, "pure", 1)):
            why = []  # "It fell by $54 million" and "it rose 2%" answer the question
        if way is False:
            why.append("wrong_direction")
    return {"outcome": "wrong", "why": why} if why else {"outcome": "right"}


def _shown(answer: str, value: Decimal, unit: str, digits: int = 3) -> bool:
    return any(rules._equals(n, value, unit, digits) for n in rules.amounts(rules.plain(answer)))


def _other_figures(answer: str, gold: list[dict]) -> bool:
    """A figure for these years that is neither asked for nor the change between them: the right change came from another line."""
    values = [Decimal(g["value"]) for g in gold]
    known, years = [*map(abs, values), abs(values[0] - values[1])], {str(g["fiscal_year"]) for g in gold}
    text = re.sub(rf"\b{grounding._MONTH}\s+\d{{1,2}},?\s+\d{{4}}", "", _comparable(answer))
    for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text):
        if set(re.findall(r"\b20\d\d\b", sentence)) - years:
            continue  # it is about another year as well, such as the change before this one
        for n in rules.amounts(sentence):
            if (n.money or n.scale) and not n.percent and not any(rules._equals(n, v, gold[0]["unit"], 2) for v in known):
                return True
    return False


def _comparable(answer: str) -> str:
    """The published direction check splits sentences at full stops and knows only "than"."""
    text = re.sub(r"\b(Inc|Corp|Co|Cos|Ltd|U\.S)\.", r"\1", answer)
    text = re.sub(r"\b(was|were|is|are|went|came in) up\b", r"\1 increased", text, flags=re.I)
    text = re.sub(r"\b(was|were|is|are|went|came in) down\b", r"\1 decreased", text, flags=re.I)
    return re.sub(r"\b(?:compared|relative) (?:to|with)\b|\bversus\b|\bvs\.?(?=\s)", "than", text, flags=re.I)


def know_heldout_names() -> None:
    """Without these names the direction check finds no company in an answer and lets a reversed comparison pass."""
    scope.aliases().update(json.loads(Path(__file__).with_name("aliases.json").read_text(encoding="utf-8")))


def _value(answer: str, gold: dict) -> str:
    """The published value check, plus the sign of a line that can go either way."""
    result = rules.check_value(answer, gold, rules.V3)
    if not gold.get("signed"):
        return result
    if result == "sign_missing" and any(re.search(rf"\b(?:{_ALSO.get(w, w)})\b", answer, re.I) for w in gold["negative"]):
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


def text_tasks(keys: list[dict], answers: dict[str, dict[str, dict]], seed: int = 0) -> tuple[list[dict], dict]:
    """(what the reader sees, task -> [question id, system])"""
    pool = [(k, name) for k in keys if k["group"] == "text" for name in answers if judge(k, answers[name][k["id"]])["outcome"] == "pending"]
    random.Random(seed).shuffle(pool)
    tasks = [{"task": i, "passage": k["passage"], "question": answers[name][k["id"]]["question"],
              "answer": re.sub(r"\s*\[\d+\]", "", answers[name][k["id"]]["answer"])} for i, (k, name) in enumerate(pool, 1)]
    return tasks, {str(i): [k["id"], name] for i, (k, name) in enumerate(pool, 1)}


def text_verdicts(folder: Path) -> dict[tuple[str, str], str]:
    """(question id, system) -> right | partly | wrong"""
    sealed = json.loads((folder / "sealed.json").read_text(encoding="utf-8"))
    given = [json.loads(x) for x in (folder / "judge" / "verdicts.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert {str(v["task"]) for v in given} == set(sealed) and all(v["verdict"] in ("right", "partly", "wrong") for v in given), "verdicts are missing or unknown"
    return {tuple(sealed[str(v["task"])]): v["verdict"] for v in given}


def summarize(keys: list[dict], scored: dict[str, dict]) -> dict:
    out: dict = {"groups": {}}
    for group in dict.fromkeys(k["group"] for k in keys):
        out["groups"][group] = dict(Counter(scored[k["id"]]["outcome"] for k in keys if k["group"] == group))
    ids = [k["id"] for k in keys if k["group"] in SUPPORTED]
    count = Counter(scored[i]["outcome"] for i in ids)
    given = count["right"] + count["wrong"]
    out["supported"] = {"n": len(ids), **count, "wrong_among_answers": rules.share(count["wrong"], given),
                        "coverage": rules.share(given, len(ids)), "right": rules.share(count["right"], len(ids))}
    out["by_wording"] = {style: dict(Counter(scored[k["id"]]["outcome"] for k in keys if k["id"] in ids and k.get("style") == style))
                         for style in ("everyday", "plain")}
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
    parser.add_argument("--text", type=Path)
    parser.add_argument("--prepare", action="store_true")
    args = parser.parse_args(argv)
    keys = [json.loads(x) for x in args.key.read_text(encoding="utf-8").splitlines()]
    know_heldout_names()
    result: dict = {"systems": {}, "compared": {}}
    outcomes: dict[str, dict] = {}
    if args.prepare:
        tasks, sealed = text_tasks(keys, {read(p)[0]["system"]: read(p)[1] for p in args.answers})
        (args.text / "judge").mkdir(parents=True, exist_ok=True)
        (args.text / "judge" / "tasks.jsonl").write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tasks), encoding="utf-8")
        (args.text / "judge" / "INSTRUCTIONS.md").write_text((Path(__file__).parent / "judge.md").read_text(encoding="utf-8"), encoding="utf-8")
        (args.text / "sealed.json").write_text(json.dumps(sealed), encoding="utf-8")
        print(len(tasks), "text answers to read")
        return
    judged = text_verdicts(args.text) if args.text else {}
    for path in args.answers:
        header, records = read(path)
        missing = [k["id"] for k in keys if k["id"] not in records]
        assert not missing, f"{path}: {len(missing)} questions have no answer yet"
        scored = {k["id"]: {**judge(k, records[k["id"]]), "same_cell": same_cell(k, records[k["id"]]),
                            "label": records[k["id"]].get("verification")} for k in keys}
        for k in keys:
            if (k["id"], header["system"]) in judged:
                scored[k["id"]]["outcome"] = judged[k["id"], header["system"]]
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
