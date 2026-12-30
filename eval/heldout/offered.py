"""How often are the lines offered on the public page the right ones? Practice questions in everyday words.

    PYTHONPATH=src:. python -m eval.heldout.offered FOLDER   # with questions.jsonl and key.jsonl

Counts single figures and comparisons on the primary statements, since only those lines are offered. An offer is right
if the answer to its question holds every figure in the key.
"""
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

from secrag import factstore, verified


def right(question: str, key: dict, store) -> bool:
    found = {abs(Decimal(f["value"])) for f in verified.ask(question, store)["facts"]}
    return all(abs(Decimal(g["value"])) in found for g in key["gold"])


def main(folder: Path) -> None:
    store = factstore.load()
    keys = {k["id"]: k for k in map(json.loads, (folder / "key.jsonl").read_text(encoding="utf-8").splitlines())}
    count: Counter = Counter()
    for line in (folder / "questions.jsonl").read_text(encoding="utf-8").splitlines():
        q = json.loads(line)
        key = keys.get(q["id"])  # None: dropped, because a second reader took the wording for another row
        if key is None or key["group"] not in ("statement", "companies", "years"):
            continue
        out = verified.ask(q["question"], store)
        offered = [o["question"] for o in (out.get("offer") or {"likely": []})["likely"]]
        at = next((i for i, o in enumerate(offered) if right(o, key, store)), None)
        count["asked"] += 1
        count["answered by rule"] += out["verification"] == "verified"
        count["right line offered first"] += at == 0
        count["right line among those offered"] += at is not None
    print(folder, dict(count))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
