"""Metric definitions on hand-computed cases, and one offline end-to-end run."""

import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from eval.bench import metrics, run_retrieval  # noqa: E402
from secrag import store  # noqa: E402
from secrag.retrieve import Retriever  # noqa: E402
from tests.test_store import FakeEmbedder  # noqa: E402

TEXTS = [
    "Revenue 100 million in the year",   # a: group 0
    "Nothing relevant here",             # a
    "Revenue 90 million the year before",  # b: group 1
    "Revenue 100 million restated",      # a: group 0 again
    "Revenue 100 million in the year",   # c: right words, wrong filing
]
META = [
    {"accession": "a", "item": "7"},
    {"accession": "a", "item": "1"},
    {"accession": "b", "section": "Item 7 \u2014 Discussion"},  # legacy label
    {"accession": "a", "item": "8"},
    {"accession": "c", "item": "7"},
]
COMPARE = [  # a compare question: both filings are needed
    [{"accession": "a", "label": "Revenue", "value": "100", "item": "7"}],
    [{"accession": "b", "label": "Revenue", "value": "90", "item": "7"}],
]


def _hits(*rows):
    return [SimpleNamespace(text=TEXTS[r], metadata=META[r]) for r in rows]


def test_compare_question_by_hand():
    out = metrics.evaluate(COMPARE, _hits(4, 0, 1, 2), metrics.Corpus(TEXTS, META), k=2)
    assert out["relevant_in_index"] == 3 and out["unsatisfiable_groups"] == 0
    assert out["hit@2"] == 1 and out["recall@2"] == 0.5 and out["complete@2"] == 0
    assert out["precision@2"] == 0.5
    assert out["mrr@10"] == 0.5
    dcg = 1 / math.log2(3) + 1 / math.log2(5)
    ideal = 1 + 1 / math.log2(3) + 1 / math.log2(4)
    assert out["ndcg@10"] == pytest.approx(dcg / ideal)
    assert out["budget_recall"] == 1
    assert out["section_recall@2"] == 0.5
    assert out["wrong_filing@2"] == 0.5


def test_sent_looks_at_every_passage_the_model_was_given():
    corpus = metrics.Corpus(TEXTS, META)
    assert metrics.sent(COMPARE, _hits(1, 1, 1, 1, 0, 2), corpus) == {
        "complete_sent": 1.0, "passages_sent": 6}
    assert metrics.sent(COMPARE, _hits(0, 3), corpus)["complete_sent"] == 0.0
    assert metrics.sent(COMPARE, [], corpus) == {"complete_sent": 0.0, "passages_sent": 0}


def test_legacy_item_label_and_budget():
    assert metrics.item_number(META[2]) == "7"
    assert metrics.item_number({"section": "Cover"}) == ""
    long = SimpleNamespace(text="x" * 5990, metadata=META[1])
    out = metrics.evaluate(COMPARE, [long, *_hits(0, 2)], metrics.Corpus(TEXTS, META), k=5)
    assert out["budget_recall"] == 0 and out["recall@5"] == 1 and out["complete@5"] == 1


def test_unlabelled_items_and_unsatisfiable_groups():
    groups = [[{"accession": "a", "label": "Revenue", "value": "100", "item": ""}],
              [{"accession": "a", "label": "Goodwill", "value": "7"}]]
    out = metrics.evaluate(groups, _hits(0), metrics.Corpus(TEXTS, META), k=5)
    assert out["section_recall@5"] is None
    assert out["unsatisfiable_groups"] == 1
    assert metrics.failed(groups)["recall@5"] == 0
    assert metrics.failed(groups)["wrong_filing@5"] is None


def test_paired_bootstrap_is_seeded():
    a, b = [1, 1, 1, 0, 1, None], [0, 1, 0, 0, 1, 1]
    first = metrics.paired_bootstrap(a, b)
    assert first == metrics.paired_bootstrap(a, b)
    assert first["diff"] == pytest.approx(0.4) and first["n"] == 5
    assert first["low"] <= 0.4 <= first["high"]


def test_end_to_end_counts_scope_failures(tmp_path):
    store.build("v2h", True, embedder=FakeEmbedder(), base=tmp_path, log=lambda *_: None)
    index = store.load("v2h", True, base=tmp_path, model_name="fake-hash")
    retriever = Retriever("bm25_filter", index=index)
    entry = next(f for f in store.read_manifest(store.manifest_path(True))
                 if f["filing_id"] == "NWTL-FY2024")
    group = [[{"accession": entry["accession"], "filing_id": entry["filing_id"], "item": "7",
               "label": "Research and development", "value": "51"}]]
    rows = [
        {"id": "q1", "type": "numeric", "expected": "answered", "evidence": group,
         "question": "What was Northwind Tools research and development expense in fiscal 2024?"},
        {"id": "q2", "type": "numeric", "expected": "answered", "evidence": group,
         "question": "What was research and development expense?"},
        {"id": "q3", "type": "unanswerable", "expected": "abstained", "evidence": [],
         "question": "?"},
    ]
    out = run_retrieval.run(retriever, rows, k=5)
    assert out["scope_failures"] == ["q2"] and out["skipped_without_evidence"] == 1
    assert out["summary"]["n"] == 2
    assert out["questions"][0]["metrics"]["recall@5"] == 1
    assert out["summary"]["recall@5"] == 0.5
    json.dumps(out)


def test_test_split_is_locked(tmp_path):
    with pytest.raises(SystemExit):
        run_retrieval.read_benchmark("test", False, tmp_path, tmp_path)
    assert not (tmp_path / "test_runs.log").exists()
    (tmp_path / "test.jsonl").write_text('{"id": "x"}\n')
    rows, sha = run_retrieval.read_benchmark("test", True, tmp_path, tmp_path, note="n")
    assert rows == [{"id": "x"}] and len(sha) == 64
    assert (tmp_path / "test_runs.log").read_text().strip().endswith(" n")
