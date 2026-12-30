"""Between the drawn rows and the final questions: a writer words them, a second reader checks them.

    python -m eval.heldout.wording briefs  --dir DIR                # writer/briefs.jsonl and its instructions
    python -m eval.heldout.wording reader  --dir DIR --root ROOT    # reader/tasks.jsonl, from writer/questions.jsonl
    python -m eval.heldout.wording finish  --dir DIR                # questions.jsonl, key.jsonl and dropped.jsonl

DIR holds gold.jsonl and briefs.jsonl from eval.heldout.sample. The writer and the reader each work in a folder of
their own and see nothing else: no figures, no metric list and no code. The reader's choices, not the writer's word,
decide whether a question stays.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import shutil
from collections import Counter
from pathlib import Path

from eval.heldout import rows as printed
from eval.heldout import sample

HERE = Path(__file__).resolve().parent
CANDIDATES = 40
PLACES = {"balance": "balance sheet", "income": "income statement", "cash_flow": "cash flow statement"}
_FIGURES = ("statement", "note", "part", "companies", "years", "calculation", "ambiguous")


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def save(path: Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items), encoding="utf-8")


def size(cell: str) -> str:
    """A printed figure without its layout, so that the same amount in two tables is one amount."""
    value = printed.number(cell)
    return "" if value is None else str(abs(value).normalize()) + ("%" if "%" in cell else "")


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", text.lower())} - {"total", "the", "and", "from", "for", "fiscal", "year", "what", "wa"}


def candidates(question: str, golds: list[dict], table: list[printed.Row], year: int, rng: random.Random) -> list[dict]:
    """Rows of one filing that the question could mean: the drawn ones and those sharing most words with it."""
    asked = _words(question) | {w for g in golds for w in _words(g["label"])}
    found: dict[tuple, dict] = {}
    for r in table:
        cell = dict(r.cells).get(year)
        if cell is None or not size(cell):
            continue
        name = (r.caption.split(" / ")[0], r.parents, sample.clean(r.label), PLACES.get(r.statement, "a note or another table"))
        drawn = any(r.label == g["label"] and r.caption == g["caption"] and r.parents == g["parents"] for g in golds)
        overlap = len(asked & _words(f"{r.label} {r.parents}")) / (len(_words(r.label)) + 1) ** 0.5
        if drawn or overlap:
            found.setdefault(name, {"table": name[0], "heading": name[1], "row": name[2], "where": name[3], "size": size(cell), "rank": (not drawn, -overlap)})
    kept = sorted(found.values(), key=lambda x: x["rank"])[:CANDIDATES]
    rng.shuffle(kept)
    return kept


def reader_tasks(keys: dict[str, dict], questions: list[dict], filings: list[dict], tables: dict) -> tuple[list[dict], dict]:
    """What the reader sees, and the hidden amounts behind each numbered row."""
    rng, year = random.Random(0), {f["filing_id"]: f["fiscal_year"] for f in filings}
    tasks, hidden = [], {}
    for q in questions:
        key = keys[q["id"]]
        if key["group"] == "text":
            tasks.append({"id": q["id"], "question": q["question"], "passage": key["passage"]})
        elif key["group"] in _FIGURES:
            for n, filing in enumerate(dict.fromkeys(g["filing_id"] for g in key["gold"])):
                shown = candidates(q["question"], [g for g in key["gold"] if g["filing_id"] == filing], tables[filing], year[filing], rng)
                task = f"{q['id']}#{n + 1}"
                hidden[task] = [c["size"] for c in shown]
                tasks.append({"id": task, "question": q["question"], "filing": filing,
                              "rows": [{"n": i + 1, **{k: c[k] for k in ("where", "table", "heading", "row")}} for i, c in enumerate(shown)]})
    return tasks, hidden


def verdict(key: dict, choices: dict[str, dict], hidden: dict) -> str:
    """Why a question is dropped, or ""."""
    if key["group"] == "unanswerable":
        return ""
    if key["group"] == "text":
        return "" if choices.get(key["id"], {}).get("answered") is True else "the paragraph does not answer it"
    for n, filing in enumerate(dict.fromkeys(g["filing_id"] for g in key["gold"])):
        task = f"{key['id']}#{n + 1}"
        chosen = {hidden[task][i - 1] for i in choices.get(task, {}).get("rows", []) if 0 < i <= len(hidden[task])}
        wanted = {size(g["displayed"]) for g in key["gold"] if g["filing_id"] == filing}
        if chosen != wanted:
            return "the reader chose no row" if not chosen else "the reader chose other rows"
    return ""


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["briefs", "reader", "finish"])
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--root", type=Path)
    args = parser.parse_args(argv)
    writer, reader = args.dir / "writer", args.dir / "reader"
    if args.step == "briefs":
        save(writer / "briefs.jsonl", [b for b in lines(args.dir / "briefs.jsonl") if b["group"] != "unanswerable"])
        shutil.copy(HERE / "writer.md", writer / "INSTRUCTIONS.md")
        return
    keys = {k["id"]: k for k in lines(args.dir / "gold.jsonl")}
    written = {q["id"]: q["question"].strip() for q in lines(writer / "questions.jsonl")}
    questions = [{"id": i, "question": k.get("question") or written.get(i, "")} for i, k in keys.items()]
    if args.step == "reader":
        filings, tables = sample.read_tables(args.root)
        tasks, hidden = reader_tasks(keys, [q for q in questions if q["question"]], filings, tables)
        save(reader / "tasks.jsonl", tasks)
        shutil.copy(HERE / "reader.md", reader / "INSTRUCTIONS.md")
        (args.dir / "hidden.json").write_text(json.dumps(hidden), encoding="utf-8")
        return
    hidden = json.loads((args.dir / "hidden.json").read_text(encoding="utf-8"))
    choices = {c["id"]: c for c in lines(reader / "choices.jsonl")}
    why = {q["id"]: verdict(keys[q["id"]], choices, hidden) if q["question"] else "no question was written" for q in questions}
    kept = [q for q in questions if not why[q["id"]]]
    limit = {"ambiguous": sample.others.SIZES["ambiguous"]}
    seen: Counter = Counter()
    final = []
    for q in kept:
        group = keys[q["id"]]["group"]
        seen[group] += 1
        if seen[group] <= limit.get(group, len(keys)):
            final.append(q)
    save(args.dir / "questions.jsonl", final)
    save(args.dir / "key.jsonl", [keys[q["id"]] for q in final])
    save(args.dir / "dropped.jsonl", [{**q, "why": why[q["id"]]} for q in questions if why[q["id"]]])
    print("kept", dict(Counter(keys[q["id"]]["group"] for q in final)), "dropped", dict(Counter(keys[i]["group"] + ": " + w for i, w in why.items() if w)))


if __name__ == "__main__":
    main()
