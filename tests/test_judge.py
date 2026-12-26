import json
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eval.bench import judge, run_answers  # noqa: E402
from secrag import config, llm  # noqa: E402


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(config, "GEMINI_API_KEY", "not-a-key")

    def blocked(*a, **k):
        raise AssertionError("network call in a test")

    monkeypatch.setattr(requests, "post", blocked)
    monkeypatch.setattr(llm, "_client", blocked)
    monkeypatch.setattr(llm, "generate_with_meta", blocked)


CHUNKS = {f"c{i}": (f"passage {i}", "acc") for i in range(12)}


def run_of(system, n, prose=False, answer="It grew [1]."):
    records = {}
    for i in range(n):
        records[f"q{i}"] = {
            "id": f"q{i}", "question": f"question {i}", "status": "answered", "error": None,
            "answer": f"{system}: {answer}",
            "sources": [{"n": 1, "id": f"c{i}", "filing_id": "AAPL-FY2025",
                         "sha": run_answers.sha(f"passage {i}")}]}
    return {"variant": "v"}, records


def rows(n, kind="numeric"):
    return [{"id": f"q{i}", "question": f"question {i}", "type": kind, "gold_answer": f"gold {i}"}
            for i in range(n)]


def items_for(n=10, kind="prose"):
    runs = {s: run_of(s, n) for s in ("baseline", "final")}
    return judge.build_items(rows(n, kind), runs, {s: CHUNKS for s in runs}, "gemini-2.5-flash")


def fake(monkeypatch, fail_after=None, error=None, drop=0, seen=None):
    def generate(system, user, max_tokens, model, temperature, schema):
        seen.append((system, user, max_tokens))
        if fail_after is not None and len(seen) > fail_after:
            raise error
        items = json.loads(user)[drop:]
        verdicts = [{"id": i["id"], "verdict": True, "reason": "ok"} for i in items]
        verdicts.append({"id": "item-unknown", "verdict": True, "reason": "?"})
        if schema is judge._CheckedAll:
            return json.dumps({"items": [{"id": v["id"], "statements": [
                {"statement": "s", "source_row": "r", "comparison": "same", "supported": True}]}
                for v in verdicts]}), {"provider": "gemini", "model": model}
        return json.dumps({"verdicts": verdicts}), {"provider": "gemini", "model": model}

    monkeypatch.setattr(llm, "generate_with_meta", generate)


def test_batches_are_blind_separated_and_gold_free_for_faithfulness(monkeypatch, tmp_path):
    items, uncited = items_for()
    assert len(items) == 40 and not uncited
    seen = []
    fake(monkeypatch, seen=seen)
    out = judge.judge(items, tmp_path / "c.jsonl", "gemini-2.5-flash")
    assert out == {"items": 40, "pending": 0, "calls": len(seen), "stopped": None}
    for batch in judge.batches(items):
        questions = [i["content"]["question"] for i in batch]
        assert len(batch) <= judge.BATCH and len(set(questions)) == len(questions)
        assert len({i["kind"] for i in batch}) == 1
    for system, user, max_tokens in seen:
        payload = json.loads(user)
        assert max_tokens >= 2000 and all(i["id"].startswith("item-") for i in payload)
        assert all("q0" != i["id"] and "system" not in i and "refs" not in i for i in payload)
        if "cited sources" in system:
            assert "gold" not in user
    by_row = judge.verdicts_by_row(items, judge.read_cache(tmp_path / "c.jsonl"))
    assert by_row["final"]["q0"] == {"correctness": True, "faithfulness": True}

    seen.clear()  # a rerun costs nothing
    assert judge.judge(items, tmp_path / "c.jsonl", "gemini-2.5-flash")["calls"] == 0


def test_quota_keeps_progress_and_reports_pending(monkeypatch, tmp_path):
    items, _ = items_for()
    fake(monkeypatch, fail_after=2, error=llm.ProviderRateLimited("daily quota"), seen=[])
    out = judge.judge(items, tmp_path / "c.jsonl", "gemini-2.5-flash")
    assert "daily quota" in out["stopped"] and 0 < out["pending"] < len(items)
    assert len(judge.read_cache(tmp_path / "c.jsonl")) == len(items) - out["pending"]


def test_missing_ids_stay_pending_and_call_budget_holds(monkeypatch, tmp_path):
    items, _ = items_for()
    fake(monkeypatch, drop=1, seen=[])
    out = judge.judge(items, tmp_path / "c.jsonl", "gemini-2.5-flash", max_calls=1)
    assert out["calls"] == 1 and "max-calls" in out["stopped"]
    assert len(judge.read_cache(tmp_path / "c.jsonl")) == len(judge.batches(items)[0]) - 1


def test_judge_models_never_mix(monkeypatch, tmp_path):
    items, _ = items_for()
    fake(monkeypatch, seen=[])
    judge.judge(items, tmp_path / "c.jsonl", "gemini-2.5-flash")
    runs = {s: run_of(s, 10) for s in ("baseline", "final")}
    lite, _ = judge.build_items(rows(10, "prose"), runs, {s: CHUNKS for s in runs},
                                "gemini-2.5-flash-lite")
    cache = judge.read_cache(tmp_path / "c.jsonl")
    assert not {i["key"] for i in lite} & set(cache)


def test_refuses_any_other_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "LLM_PROVIDER", "ollama")
    with pytest.raises(SystemExit):
        judge.judge(items_for()[0], tmp_path / "c.jsonl", "gemini-2.5-flash")


def test_uncited_refused_and_errored_answers_are_not_sent():
    header, records = run_of("baseline", 3, answer="No marker here.")
    records["q1"]["answer"] = "The sources do not contain this."
    records["q2"]["error"] = {"type": "ProviderTimeout"}
    items, uncited = judge.build_items(rows(3), {"baseline": (header, records)},
                                       {"baseline": CHUNKS}, "gemini-2.5-flash")
    assert items == [] and uncited == [("baseline", "q0")]


def test_one_unsupported_statement_makes_an_answer_unfaithful():
    def one(supported):
        return {"statement": "s", "source_row": "r", "comparison": "c", "supported": supported}
    reply = json.dumps({"items": [{"id": "a", "statements": [one(True), one(False)]},
                                  {"id": "b", "statements": [one(True)]},
                                  {"id": "c", "statements": []}]})
    assert {v.id: v.verdict for v in judge._parse("faithfulness", reply)} == {"a": False, "b": True}
