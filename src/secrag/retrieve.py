"""Dense, lexical and hybrid retrieval over a built index, with optional reranking.

Importing this module does not import torch; models load on first use.
"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass, field, replace

import numpy as np

from . import chunk as chunking
from . import config, store
from .scope import focus_query
from .store import tokenize  # noqa: F401  (the lexical tokenizer, re-exported)

RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
RERANK_DEPTH = 30


# Most passages a comparison may send, shared evenly between its filings. A question over many
# filings would otherwise overflow the model. 15 is the most any evaluated question used.
MAX_PASSAGES = 15


@dataclass(frozen=True)
class RetrievalConfig:
    variant: str
    method: str = "dense"  # dense | bm25 | hybrid
    filter: bool = False
    rerank: bool = False
    per_target: bool = False
    focus: bool = False  # search on the question minus company and period words
    units: bool = False  # rank a passage by its best row or sentence
    per_filing: bool = False  # comparisons: k passages from each filing, not k in all
    pool: int = 50
    rrf_k: int = 60
    name: str = ""


def _presets() -> dict[str, RetrievalConfig]:
    base = {
        "baseline": RetrievalConfig("v1"),
        "parse": RetrievalConfig("v2"),
        "header": RetrievalConfig("v2h"),
        "bm25": RetrievalConfig("v2h", "bm25"),
        "hybrid": RetrievalConfig("v2h", "hybrid"),
        "hybrid_filter": RetrievalConfig("v2h", "hybrid", filter=True),
        "hybrid_filter_rerank": RetrievalConfig("v2h", "hybrid", filter=True, rerank=True),
        "dense_filter": RetrievalConfig("v2h", filter=True),
        "bm25_filter": RetrievalConfig("v2h", "bm25", filter=True),
        "baseline_filter": RetrievalConfig("v1", filter=True),
    }
    for name, cfg in list(base.items()):
        if cfg.filter:
            base[f"{name}_per_target"] = replace(cfg, per_target=True)
    for name in ("dense_filter", "bm25_filter", "hybrid_filter", "baseline_filter"):
        base[f"{name}_focus"] = replace(base[name], focus=True)
    base["hybrid_filter_focus_rerank"] = replace(base["hybrid_filter_focus"], rerank=True)
    base["units"] = RetrievalConfig("v2u", filter=True, focus=True, units=True, per_filing=True)
    base["hybrid_filter_focus_nohdr"] = replace(base["hybrid_filter_focus"], variant="v2")
    return {name: replace(cfg, name=name) for name, cfg in base.items()}


PRESETS = _presets()


@dataclass
class Hit:
    id: str
    text: str
    metadata: dict
    score: float
    ranks: dict = field(default_factory=dict)


def rrf(rankings: list[list], k: int = 60) -> dict:
    """Reciprocal rank fusion: item -> sum of 1 / (k + rank), ranks from 1."""
    scores: dict = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, 1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return scores


_load_lock = threading.Lock()
_models: dict = {}


def _default_query_embedder(question: str) -> np.ndarray:
    from . import embed

    if "embed" not in _models:
        with _load_lock:
            if "embed" not in _models:
                embed._model()
                _models["embed"] = True
    return np.asarray(embed.embed_query(question), dtype=np.float32)


def _default_reranker(question: str, passages: list[str]) -> list[float]:
    if "rerank" not in _models:
        with _load_lock:
            if "rerank" not in _models:
                from sentence_transformers import CrossEncoder

                _models["rerank"] = CrossEncoder(RERANK_MODEL)
    scores = _models["rerank"].predict([(question, p) for p in passages],
                                       show_progress_bar=False)
    return [float(s) for s in scores]


class Retriever:
    def __init__(self, cfg: RetrievalConfig | str, *, index: store.Index | None = None,
                 query_embedder=None, reranker=None):
        self.cfg = PRESETS[cfg] if isinstance(cfg, str) else cfg
        self.index = index or store.load(self.cfg.variant)
        self._embed = query_embedder or _default_query_embedder
        self._rerank = reranker or _default_reranker
        self._local = threading.local()
        self._ids = np.array(self.index.ids)
        self._id_rank = np.argsort(np.argsort(self._ids, kind="stable"))
        self._filing = np.array([m["filing_id"] for m in self.index.metadata])
        if self.cfg.units and self.index.units is None:
            raise ValueError(f"index {self.index.variant!r} has no rows and sentences to search")
        fixtures = self.index.path.parent.name == "fixtures"
        self._filings = store.read_manifest(store.manifest_path(fixtures))

    @property
    def timings(self) -> dict:
        """Milliseconds spent by this thread's last search, per stage."""
        return dict(getattr(self._local, "timings", {}))

    def describe(self) -> dict:
        meta = self.index.meta
        return {
            **asdict(self.cfg),
            "embed_model": meta["embed_model"],
            "rerank_model": RERANK_MODEL if self.cfg.rerank else None,
            "corpus_manifest_sha": meta["corpus_manifest_sha"],
            "chunks": meta["counts"]["chunks"],
            "filings": self._filings,
        }

    def _top(self, scores: np.ndarray, candidates: np.ndarray, n: int) -> list[int]:
        order = np.lexsort((self._id_rank[candidates], -scores[candidates]))
        return candidates[order[:n]].tolist()

    def _best_units(self, vector: np.ndarray, filing_ids: list[str]) -> np.ndarray:
        """Each chunk's highest similarity over its rows and sentences."""
        parts = self.index.units
        rows = np.flatnonzero(np.isin(self._filing, filing_ids)[parts.owner])
        texts, back = np.unique(parts.text[rows], return_inverse=True)
        best = np.full(len(self.index.ids), -1.0, dtype=np.float32)
        np.maximum.at(best, parts.owner[rows],
                      (parts.vectors[texts].astype(np.float32) @ vector)[back])
        return best

    def _ranked(self, question: str, dense, lexical, allowed: np.ndarray, n: int,
                timings: dict, header: bool = True) -> list[tuple[int, float, dict]]:
        """(row, score, ranks) for the best ``n`` allowed chunks."""
        cfg = self.cfg
        started = time.perf_counter()
        depth = max(cfg.pool, n)
        lists: dict[str, list[int]] = {}
        if dense is not None:
            lists["dense"] = self._top(dense, np.flatnonzero(allowed), depth)
        if lexical is not None:
            lists["bm25"] = self._top(lexical, np.flatnonzero(allowed & (lexical > 0)), depth)
        ranks: dict[int, dict] = {}
        for name, rows in lists.items():
            for rank, row in enumerate(rows, 1):
                ranks.setdefault(row, {})[name] = rank
        if cfg.method == "hybrid":
            fused = rrf(list(lists.values()), cfg.rrf_k)
            ordered = sorted(fused, key=lambda r: (-fused[r], self.index.ids[r]))
            scored = [(r, fused[r], ranks[r]) for r in ordered]
            for rank, (_, _, r) in enumerate(scored, 1):
                r["fused"] = rank
        else:
            raw = dense if cfg.method == "dense" else lexical
            scored = [(r, float(raw[r]), ranks[r]) for r in lists[cfg.method]]
        timings["search_ms"] += (time.perf_counter() - started) * 1000

        if cfg.rerank and scored:
            started = time.perf_counter()
            head = scored[:RERANK_DEPTH]
            passages = [self.index.texts[r] for r, _, _ in head]
            if header:
                passages = [f"{chunking.context_header(self.index.metadata[r])}\n{text}"
                            for (r, _, _), text in zip(head, passages)]
            marks = self._rerank(question, passages)
            head = sorted(((r, float(s), info) for (r, _, info), s in zip(head, marks)),
                          key=lambda h: (-h[1], self.index.ids[h[0]]))
            for rank, (_, _, info) in enumerate(head, 1):
                info["rerank"] = rank
            # Anything below the rerank depth keeps its first-stage order.
            scored = head + scored[RERANK_DEPTH:]
            timings["rerank_ms"] += (time.perf_counter() - started) * 1000
        return scored[:n]

    def search(self, question: str, scope=None, k: int | None = None) -> list[Hit]:
        k = k or config.TOP_K
        cfg = self.cfg
        if cfg.method not in ("dense", "bm25", "hybrid"):
            raise ValueError(f"unknown method {cfg.method!r}")
        timings = {"embed_ms": 0.0, "search_ms": 0.0, "rerank_ms": 0.0}
        filing_ids = list(getattr(scope, "filing_ids", None) or [])
        focused = bool(cfg.focus and cfg.filter and filing_ids)
        if focused:
            names = {f["ticker"]: f["company"] for f in self._filings}
            question = focus_query(question, scope, names)
        dense = lexical = None
        if cfg.method != "bm25":
            started = time.perf_counter()
            vector = np.asarray(self._embed(question), dtype=np.float32)
            timings["embed_ms"] = (time.perf_counter() - started) * 1000
        started = time.perf_counter()
        if cfg.method != "bm25":
            # Units leave out the company, so they only rank inside chosen filings.
            dense = (self._best_units(vector, filing_ids) if cfg.units and focused
                     else self.index.vectors @ vector)
        if cfg.method != "dense":
            lexical = self.index.bm25.scores(question)
        timings["search_ms"] = (time.perf_counter() - started) * 1000

        everything = np.ones(len(self.index.ids), dtype=bool)
        if (cfg.per_target or cfg.per_filing) and len(filing_ids) > 1 \
                and getattr(scope, "comparison", False):
            per = [self._ranked(question, dense, lexical, self._filing == f, k, timings,
                                not focused)
                   for f in filing_ids]
            # Round robin by rank: an even split, with shortfalls filled by the others.
            chosen = [ranking[i] for i in range(k) for ranking in per if i < len(ranking)]
            chosen = chosen[:max(MAX_PASSAGES, len(filing_ids)) if cfg.per_filing else k]
        else:
            allowed = np.isin(self._filing, filing_ids) if cfg.filter and filing_ids \
                else everything
            chosen = self._ranked(question, dense, lexical, allowed, k, timings, not focused)
        self._local.timings = timings
        return [Hit(self.index.ids[r], self.index.texts[r], dict(self.index.metadata[r]),
                    float(score), dict(ranks)) for r, score, ranks in chosen]
