"""A packet for people to check answers by hand, and the comparison of their marks with the scorer.

    python -m eval.heldout.packet make --key gold.jsonl --questions questions.jsonl --answers a.jsonl b.jsonl --out DIR [--n 40]
    python -m eval.heldout.packet compare --out DIR --marks marks-1.csv [marks-2.csv ...]

`make` writes three files. packet.csv goes to the reviewers: a question, one answer and a link to the filing, in random
order, without the name of the system or the scorer's verdict. INSTRUCTIONS.md goes with it. sealed.json links each row
back to its system and verdict; do not send it. No review has been done until a person returns the marks.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter
from pathlib import Path

from secrag import config
from eval.heldout import score

MARKS = ("right", "wrong", "unsure")
COLUMNS = ("row", "question", "answer", "filings", "mark", "comment")
INSTRUCTIONS = """# Checking answers about annual reports

Thank you for helping. Each row of `packet.csv` has a question, one answer and links to the filings. Please work alone.

1. Open the filing and find the figure or passage yourself before you judge the answer.
2. In `mark`, write `right`, `wrong` or `unsure`.
   - `right`: every figure the question asks for is there, for the right company, year and measure, and any conclusion is
     correct. Rounding is fine.
   - `wrong`: a needed figure or conclusion is missing or false. A true figure for another line, year or part of the
     business counts as wrong.
   - `unsure`: you cannot tell, or the question has more than one fair reading. Say why in `comment`.
3. Do not look for who wrote the answer or compare notes with another reviewer.

A row takes about two minutes. Save the file as CSV and send it back under a new name, such as `marks-yourname.csv`.
"""


def make(keys: list[dict], questions: dict[str, str], systems: dict[str, dict], n: int, seed: int = 0) -> tuple[list[dict], dict]:
    """The same questions for every system, answered ones only, drawn evenly from the scorer's right and wrong."""
    rng = random.Random(seed)
    pool: dict[str, list] = {"right": [], "wrong": []}
    for key in keys:
        for name, records in systems.items():
            record = records.get(key["id"])
            verdict = score.judge(key, record)["outcome"] if record else None
            if verdict in pool and key["gold"]:
                pool[verdict].append((key, name, record["answer"], verdict))
    half = n // 2
    wrong = rng.sample(pool["wrong"], min(half, len(pool["wrong"])))
    drawn = wrong + rng.sample(pool["right"], min(n - len(wrong), len(pool["right"])))
    rng.shuffle(drawn)
    urls = {f["filing_id"]: f.get("url", "") for f in json.loads((config.ROOT / "corpus" / "manifest.json").read_text(encoding="utf-8"))["filings"]}
    rows, sealed = [], {}
    for i, (key, name, answer, verdict) in enumerate(drawn, 1):
        links = " ".join(dict.fromkeys(urls.get(g["filing_id"], g["filing_id"]) for g in key["gold"]))
        rows.append({"row": i, "question": questions[key["id"]], "answer": answer, "filings": links, "mark": "", "comment": ""})
        sealed[str(i)] = {"id": key["id"], "system": name, "scorer": verdict}
    return rows, sealed


def compare(sealed: dict, reviews: dict[str, dict[str, str]]) -> dict:
    """How often each reviewer agrees with the scorer, and reviewers with each other, on rows both marked right or wrong."""
    def agreement(a: dict, b: dict) -> dict:
        both = [k for k in a if a[k] in MARKS[:2] and b.get(k) in MARKS[:2]]
        return {"rows": len(both), "agree": sum(a[k] == b[k] for k in both), "differ": sorted((k for k in both if a[k] != b[k]), key=int)}

    scorer = {k: v["scorer"] for k, v in sealed.items()}
    names = list(reviews)
    return {"marks": {n: dict(Counter(m for m in reviews[n].values() if m)) for n in names},
            "with the scorer": {n: agreement(scorer, reviews[n]) for n in names},
            "between reviewers": {f"{a} and {b}": agreement(reviews[a], reviews[b]) for i, a in enumerate(names) for b in names[i + 1:]}}


def read_marks(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        marks = {r["row"]: r["mark"].strip().lower() for r in csv.DictReader(f)}
    unknown = {m for m in marks.values() if m and m not in MARKS}
    if unknown:
        raise SystemExit(f"{path.name}: marks must be one of {', '.join(MARKS)}, not {sorted(unknown)}")
    return marks


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["make", "compare"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--questions", type=Path)
    parser.add_argument("--answers", type=Path, nargs="+")
    parser.add_argument("--marks", type=Path, nargs="+")
    parser.add_argument("--n", type=int, default=40)
    args = parser.parse_args(argv)
    if args.command == "compare":
        sealed = json.loads((args.out / "sealed.json").read_text(encoding="utf-8"))
        print(json.dumps(compare(sealed, {p.stem: read_marks(p) for p in args.marks}), indent=1))
        return
    lines = lambda path: [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]  # noqa: E731
    rows, sealed = make(lines(args.key), {q["id"]: q["question"] for q in lines(args.questions)},
                        {p.stem: score.read(p)[1] for p in args.answers}, args.n)
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "packet.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "sealed.json").write_text(json.dumps(sealed, indent=1), encoding="utf-8")
    (args.out / "INSTRUCTIONS.md").write_text(INSTRUCTIONS, encoding="utf-8")
    print(f"{len(rows)} rows. Human review: pending.")


if __name__ == "__main__":
    main()
