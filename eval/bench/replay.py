"""Replay saved model replies through the current answer checks, without the model.

    python -m eval.bench.replay            # do today's checks reproduce every saved answer?

A saved run keeps each raw reply and the ids of the passages it was given, so a change to
the checks after the model can be measured on old answers exactly, in seconds.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from eval.bench import run_answers  # noqa: E402
from secrag import answering, store  # noqa: E402

RESULTS = ROOT / "eval" / "results"
BENCH = ROOT / "eval" / "bench"
# run -> its questions. Prose rows have no scored answer and are left out.
DEVELOPMENT = {"v2/answers_test_final": "v2/test", "v2/answers_test_previous": "v2/test",
               "round3/answers_dev_final": "v1/dev", "answers_dev_final": "v1/dev"}
HELD_OUT = {"round4/answers_test_final": "v1/test"}
QUESTIONS = DEVELOPMENT | HELD_OUT | {"answers_test_final": "v1/test", "v3/answers_test_final": "v3/test"}


@dataclass
class Hit:
    id: str
    text: str
    metadata: dict
    score: float = 0.0
    ranks: dict = field(default_factory=dict)


class Saved:
    """Stands in for the search: returns the passages the saved run used."""

    def __init__(self, index):
        self.rows = {i: n for n, i in enumerate(index.ids)}
        self.index, self.hits = index, []

    def load(self, record: dict) -> None:
        self.hits = []
        for source in record["sources"]:
            row = self.rows[source["id"]]
            text = self.index.texts[row]
            if run_answers.sha(text) != source["sha"]:
                raise ValueError(f"{record['id']}: passage {source['id']} has changed since the run")
            self.hits.append(Hit(source["id"], text, dict(self.index.metadata[row])))

    def describe(self) -> dict:
        return {"name": "replay"}

    def search(self, question, scope, k):
        return self.hits


def replay(record: dict, saved: Saved, fit_checks=()) -> answering.AnswerResult:
    saved.load(record)
    replies = iter(call["raw"] for call in record["calls"])
    return answering.answer(record["question"], saved, k=run_answers.K,
                            generator=lambda system, user, schema: next(replies),
                            fit_checks=fit_checks)


def records(run: str, prose: bool = False) -> list[dict]:
    """The run's records without prose, or only prose, each with its question row."""
    rows = {r["id"]: r for r in map(json.loads, open(BENCH / f"{QUESTIONS[run]}.jsonl",
                                                 encoding="utf-8"))}
    _, saved = run_answers.read_run(RESULTS / f"{run}.jsonl")
    return [{**r, "row": rows[i]} for i, r in saved.items() if (rows[i]["type"] == "prose") == prose]


def differences(run: str, saved: Saved) -> list[str]:
    out = []
    for record in records(run):
        if record["error"]:
            continue
        new = replay(record, saved)
        if (new.status, new.reason, new.answer) != (record["status"], record["reason"], record["answer"]):
            out.append(record["id"])
    return out


def main() -> int:
    saved, failed = Saved(store.load("v2u")), 0
    for run in DEVELOPMENT:
        ids = differences(run, saved)
        failed += len(ids)
        print(f"{run}: {len(records(run)) - len(ids)} of {len(records(run))} reproduced", *ids)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
