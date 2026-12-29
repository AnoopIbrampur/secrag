"""Ranking, fusion, filtering and tie-breaks on a tiny hand-made index."""

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from secrag import retrieve, store
from secrag.retrieve import PRESETS, RetrievalConfig, Retriever, rrf, tokenize
from secrag.scope import Scope

ROWS = [  # id, filing, text, vector
    ("b", "F1", "revenue grew", [1.0, 0.0]),
    ("a", "F1", "revenue grew", [1.0, 0.0]),
    ("c", "F1", "dividends declared", [0.6, 0.8]),
    ("d", "F2", "revenue fell", [0.8, 0.6]),
    ("e", "F2", "litigation matters", [0.0, 1.0]),
]


def _index():
    meta = [{"filing_id": f, "accession": f, "company": "Co", "ticker": "CO", "form": "10-K",
             "fiscal_year": 2024, "section": "Document"} for _, f, _, _ in ROWS]
    texts = [r[2] for r in ROWS]
    arrays = store.BM25.arrays(texts)
    return store.Index(
        "v2", [r[0] for r in ROWS], texts, meta, np.array([r[3] for r in ROWS], dtype=np.float32),
        store.BM25(arrays["terms"], arrays["indptr"], arrays["docs"], arrays["tfs"],
                   arrays["lengths"]),
        {"embed_model": "fake", "corpus_manifest_sha": "x", "counts": {"chunks": len(ROWS)}},
        Path("fixtures") / "v2")


def _retriever(reranker=None, **kwargs):
    return Retriever(RetrievalConfig("v2", **kwargs), index=_index(),
                     query_embedder=lambda q: np.array([1.0, 0.0], dtype=np.float32),
                     reranker=reranker)


def _ids(hits):
    return [h.id for h in hits]


def test_tokenizer():
    assert tokenize("The company's 10-K shows $34,550 of net sales and liabilities") == [
        "company", "10-k", "show", "34550", "net", "sale", "liability"]


def test_rrf_math():
    scores = rrf([["x", "y"], ["y", "z"]], k=60)
    assert scores == pytest.approx({"x": 1 / 61, "y": 1 / 62 + 1 / 61, "z": 1 / 62})


def test_dense_ties_break_by_id():
    hits = _retriever().search("revenue", Scope(), 3)
    assert _ids(hits) == ["a", "b", "d"]
    assert hits[0].ranks == {"dense": 1} and hits[0].score == pytest.approx(1.0)


def test_bm25_returns_only_matching_chunks():
    assert sorted(_ids(_retriever(method="bm25").search("revenue", Scope(), 5))) == ["a", "b", "d"]


def test_hybrid_scores_are_fused_ranks():
    top = _retriever(method="hybrid").search("revenue", Scope(), 1)[0]
    assert top.id == "a"
    assert top.score == pytest.approx(1 / (60 + top.ranks["dense"]) + 1 / (60 + top.ranks["bm25"]))


def test_filter_uses_scope_filings_only_when_configured():
    scope = Scope(filing_ids=["F2"])
    assert _ids(_retriever(filter=True).search("q", scope, 5)) == ["d", "e"]
    assert len(_retriever().search("q", scope, 5)) == 5
    assert len(_retriever(filter=True).search("q", Scope(), 5)) == 5


def test_per_target_splits_evenly_and_interleaves():
    scope = Scope(filing_ids=["F1", "F2"], comparison=True)
    cfg = dict(filter=True, per_target=True)
    assert _ids(_retriever(**cfg).search("q", scope, 4)) == ["a", "d", "b", "e"]
    # A filing that runs out leaves its share to the other.
    assert _ids(_retriever(**cfg).search("q", scope, 5)) == ["a", "d", "b", "e", "c"]
    scope.comparison = False
    assert _ids(_retriever(**cfg).search("q", scope, 3)) == ["a", "b", "d"]


def _with_units(**kwargs):
    """F1's chunk "c" is weak as a whole but has one row that matches exactly."""
    index = _index()
    vectors = np.array([[0.0, 1.0], [1.0, 0.0], [0.5, 0.5]], dtype=np.float16)
    owner = np.arange(5, dtype=np.int32)  # one unit per chunk, and a second one for "c"
    index.units = store.Units(vectors, np.array([0, 0, 0, 2, 0, 1], dtype=np.int32),
                              np.append(owner, 2).astype(np.int32))
    cfg = RetrievalConfig("v2", filter=True, focus=True, units=True, **kwargs)
    return Retriever(cfg, index=index, query_embedder=lambda q: np.array([1.0, 0.0], np.float32))


def test_a_passage_is_ranked_by_its_best_unit():
    scope = Scope(filing_ids=["F1"], tickers=["CO"])
    hits = _with_units().search("What did Co pay in dividends?", scope, 3)
    assert _ids(hits) == ["c", "a", "b"]
    assert hits[0].score == pytest.approx(1.0)


def test_units_are_not_used_without_a_filing_filter():
    assert _ids(_with_units().search("revenue", Scope(), 2)) == ["a", "b"]


def test_units_need_an_index_that_has_them():
    with pytest.raises(ValueError, match="no rows and sentences"):
        Retriever(RetrievalConfig("v2", filter=True, units=True), index=_index())


def test_per_filing_gives_each_side_of_a_comparison_its_own_k():
    scope = Scope(filing_ids=["F1", "F2"], comparison=True)
    hits = _retriever(filter=True, per_filing=True).search("revenue", scope, 2)
    assert _ids(hits) == ["a", "d", "b", "e"]
    scope.comparison = False
    assert len(_retriever(filter=True, per_filing=True).search("revenue", scope, 2)) == 2


def test_a_comparison_over_many_filings_is_capped_and_shared_evenly(monkeypatch):
    scope = Scope(filing_ids=["F1", "F2"], comparison=True)
    retriever = _retriever(filter=True, per_filing=True)
    monkeypatch.setattr(retrieve, "MAX_PASSAGES", 3)
    assert _ids(retriever.search("revenue", scope, 2)) == ["a", "d", "b"]
    monkeypatch.setattr(retrieve, "MAX_PASSAGES", 1)  # every filing still gets one
    assert _ids(retriever.search("revenue", scope, 2)) == ["a", "d"]


def test_rerank_reorders_and_sees_headers():
    seen = []

    def reranker(question, passages):
        seen.extend(passages)
        return [1.0 if "litigation" in p else 0.0 for p in passages]

    hits = _retriever(reranker, rerank=True).search("q", Scope(), 2)
    assert _ids(hits) == ["e", "a"]
    assert hits[0].ranks["rerank"] == 1
    assert seen[0].startswith("Co (CO) 10-K fiscal year 2024\n")


def test_presets_and_describe():
    assert PRESETS["baseline"] == RetrievalConfig("v1", name="baseline")
    assert PRESETS["hybrid_filter_rerank_per_target"].per_target
    description = _retriever().describe()
    assert description["method"] == "dense" and description["filings"]


def test_import_does_not_load_torch():
    code = "import sys, secrag.retrieve; assert 'torch' not in sys.modules"
    src = Path(__file__).resolve().parents[1] / "src"
    subprocess.run([sys.executable, "-c", code], check=True, env={"PYTHONPATH": str(src)})


def _recording(**kwargs):
    seen = {"embed": [], "rerank": []}

    def embedder(text):
        seen["embed"].append(text)
        return np.array([1.0, 0.0], dtype=np.float32)

    def reranker(question, passages):
        seen["rerank"].append((question, passages))
        return [0.0] * len(passages)

    cfg = RetrievalConfig("v2", **kwargs)
    return Retriever(cfg, index=_index(), query_embedder=embedder, reranker=reranker), seen


QUESTION = "What litigation matters did CO disclose in fiscal 2024?"


def test_focus_applies_to_embedding_and_reranker_without_header():
    retriever, seen = _recording(filter=True, focus=True, rerank=True)
    retriever.search(QUESTION, Scope(tickers=["CO"], filing_ids=["F2"]), 2)
    focused = "What litigation matters did disclose?"
    assert seen["embed"] == [focused]
    question, passages = seen["rerank"][0]
    assert question == focused and sorted(passages) == ["litigation matters", "revenue fell"]


def test_focus_applies_to_bm25():
    scope = Scope(tickers=["CO"], filing_ids=["F1", "F2"])
    question = "CO litigation matters in fiscal 2024"
    retriever, _ = _recording(method="bm25", filter=True, focus=True)
    assert _ids(retriever.search(question, scope, 5)) == ["e"]


@pytest.mark.parametrize("kwargs,filing_ids", [
    (dict(focus=True), ["F2"]),              # no filter
    (dict(filter=True, focus=True), []),     # filter has nothing to restrict to
    (dict(filter=True), ["F2"]),             # focus off
])
def test_focus_has_no_effect_unless_the_filter_is_active(kwargs, filing_ids):
    retriever, seen = _recording(rerank=True, **kwargs)
    retriever.search(QUESTION, Scope(tickers=["CO"], filing_ids=filing_ids), 2)
    assert seen["embed"] == [QUESTION]
    question, passages = seen["rerank"][0]
    assert question == QUESTION and all(p.startswith("Co (CO) 10-K") for p in passages)


def test_focus_presets():
    for name in ("dense_filter", "bm25_filter", "hybrid_filter", "baseline_filter"):
        cfg = PRESETS[f"{name}_focus"]
        assert cfg.focus and cfg.filter and cfg.variant == PRESETS[name].variant
        assert not PRESETS[name].focus
    assert PRESETS["hybrid_filter_focus_rerank"].rerank
    assert PRESETS["hybrid_filter_focus_nohdr"].variant == "v2"
    assert _retriever(focus=True).describe()["focus"] is True
