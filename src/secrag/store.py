"""Versioned on-disk retrieval indexes: chunks, exact vectors and BM25 postings.

    python -m secrag.store build --variant v1|v2|v2h|v2u [--fixtures]

v1  legacy text extraction and chunking (the frozen baseline)
v2  structured parsing and chunking, embedding the chunk text
v2h the v2 chunks, embedded behind their context header
v2u v2h, plus a vector for every row and sentence (see units.py)

Search is exact cosine over a numpy matrix: a few milliseconds at this size, so
there is no approximate index to tune or to make runs differ.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import chunk as chunking
from . import config, units
from .parse import PARSER_VERSION, parse_filing

VARIANTS = ("v1", "v2", "v2h", "v2u")
# v2u holds everything v2h does, so presets made for v2h can run on it.
ALSO_SERVES = {"v2u": ("v2h",)}
INDEX_DIR = config.DATA_DIR / "index"
FIXTURES_DIR = config.ROOT / "tests" / "fixtures"
TOKENIZER_VERSION = 1
_V2_SIZE, _V2_OVERLAP = 1400, 200
_SHARD = 2048


class IndexMissing(RuntimeError):
    """No index has been built for this variant."""


class IndexStale(RuntimeError):
    """The index no longer matches the corpus, code or embedding model."""


# ----------------------------------------------------------------------- lexical

_WORD = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|[a-z0-9]+(?:[-.&'][a-z0-9]+)*")
_STOPWORDS = frozenset(
    "a an and are as at be been by did do does for from had has have how in is it its "
    "of on or our that the their this to was we were what which with".split()
)


def _singular(word: str) -> str:
    if len(word) <= 3 or not word.isalpha():
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith("sses"):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    out = []
    for word in _WORD.findall(text.lower().replace("\u2019", "'")):
        if word[0].isdigit():
            word = word.replace(",", "")
        elif word.endswith("'s"):
            word = word[:-2]
        if word and word not in _STOPWORDS:
            out.append(_singular(word))
    return out


class BM25:
    def __init__(self, terms, indptr, docs, tfs, lengths, k1: float = 1.2, b: float = 0.75):
        self.vocab = {str(term): i for i, term in enumerate(terms)}
        self.indptr, self.docs, self.tfs, self.lengths = indptr, docs, tfs, lengths
        self.k1, self.b = k1, b
        average = float(lengths.mean()) if len(lengths) else 1.0
        self._norm = k1 * (1 - b + b * lengths / max(average, 1.0))

    @staticmethod
    def arrays(texts: list[str]) -> dict[str, np.ndarray]:
        postings: dict[str, list[tuple[int, int]]] = {}
        lengths = np.zeros(len(texts), dtype=np.int32)
        for doc, text in enumerate(texts):
            counts = Counter(tokenize(text))
            lengths[doc] = sum(counts.values())
            for term, tf in counts.items():
                postings.setdefault(term, []).append((doc, tf))
        terms = sorted(postings)
        indptr = np.zeros(len(terms) + 1, dtype=np.int64)
        for i, term in enumerate(terms):
            indptr[i + 1] = indptr[i] + len(postings[term])
        flat = [pair for term in terms for pair in postings[term]]
        pairs = np.array(flat, dtype=np.int32).reshape(-1, 2)
        return {"terms": np.array(terms, dtype=str), "indptr": indptr,
                "docs": pairs[:, 0], "tfs": pairs[:, 1], "lengths": lengths}

    def scores(self, query: str) -> np.ndarray:
        total = np.zeros(len(self.lengths), dtype=np.float64)
        n = len(self.lengths)
        for term in sorted(set(tokenize(query))):
            i = self.vocab.get(term)
            if i is None:
                continue
            a, b = self.indptr[i], self.indptr[i + 1]
            docs, tf = self.docs[a:b], self.tfs[a:b]
            idf = np.log1p((n - len(docs) + 0.5) / (len(docs) + 0.5))
            total[docs] += idf * tf * (self.k1 + 1) / (tf + self._norm[docs])
        return total


# -------------------------------------------------------------------------- corpus


def manifest_path(fixtures: bool = False) -> Path:
    return FIXTURES_DIR / "manifest.json" if fixtures else config.MANIFEST_PATH


def read_manifest(path: Path) -> list[dict]:
    """Indexable filings, from either manifest shape (list or {"filings": [...]})."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    filings = data["filings"] if isinstance(data, dict) else data
    return [f for f in filings if f.get("status", "ok") == "ok"]


def _read_html(entry: dict, fixtures: bool) -> str:
    if fixtures:
        return (FIXTURES_DIR / f"{entry['accession']}.htm").read_text(encoding="utf-8")
    from . import corpus

    data = corpus.read_raw(config.ROOT / corpus.raw_relpath(entry["accession"]))
    if data is None:
        raise FileNotFoundError(
            f"raw filing {entry['accession']} missing; run `python -m secrag.corpus sync`")
    return data.decode("utf-8", "replace")


def _chunks(variant: str, entry: dict, html: str) -> list[chunking.Chunk]:
    if variant != "v1":
        return chunking.chunk_filing_v2(entry, parse_filing(html), _V2_SIZE, _V2_OVERLAP)
    from . import ingest

    chunks = chunking.chunk_filing(entry, ingest.extract_text(html))
    for c in chunks:
        c.metadata.update(filing_id=entry["filing_id"], fiscal_year=int(entry["fiscal_year"]),
                          accession=entry["accession"])
    return chunks


def index_text(variant: str, text: str, metadata: dict) -> str:
    """What is embedded and lexically indexed for a chunk."""
    return f"{chunking.context_header(metadata)}\n{text}" if variant in ("v2h", "v2u") else text


def _chunk_params(variant: str) -> dict:
    if variant == "v1":
        return {"size": config.CHUNK_SIZE, "overlap": config.CHUNK_OVERLAP}
    return {"size": _V2_SIZE, "overlap": _V2_OVERLAP}


def _code_sha(variant: str) -> str:
    names = ["chunk.py", "ingest.py" if variant == "v1" else "parse.py"]
    if variant == "v2u":
        names.append("units.py")
    here = Path(__file__).parent
    return hashlib.sha256(b"".join((here / n).read_bytes() for n in names)).hexdigest()[:12]


def _file_sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def index_dir(variant: str, fixtures: bool = False, base: Path | None = None) -> Path:
    root = Path(base or INDEX_DIR)
    return root / "fixtures" / variant if fixtures else root / variant


# ---------------------------------------------------------------------- embedding


class Embedder:
    """The local bge model, loaded on first use."""

    model_name = config.EMBED_MODEL

    def __init__(self):
        self._model = None

    def __call__(self, texts: list[str]) -> np.ndarray:
        if self._model is None:
            import torch
            from sentence_transformers import SentenceTransformer

            device = "mps" if torch.backends.mps.is_available() else "cpu"
            self._model = SentenceTransformer(config.EMBED_MODEL, device=device)
        return self._model.encode(texts, batch_size=64, normalize_embeddings=True,
                                  show_progress_bar=False, convert_to_numpy=True)


def _atomic(path: Path, write) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "wb") as handle:
        write(handle)
    os.replace(tmp, path)


def _embed_cached(texts: list[str], embedder, cache: Path, log=print) -> tuple[np.ndarray, int]:
    """Vectors for ``texts``; only unseen (model, text) pairs are computed."""
    cache.mkdir(parents=True, exist_ok=True)
    keys = [hashlib.sha256(f"{embedder.model_name}\0{t}".encode("utf-8")).hexdigest()
            for t in texts]
    known: dict[str, np.ndarray] = {}
    for shard in sorted(cache.glob("*.npz")):
        with np.load(shard) as data:
            known.update(zip(data["keys"].tolist(), data["vectors"]))
    todo = {k: t for k, t in zip(keys, texts) if k not in known}
    # Similar lengths together keeps padding, and so time, low.
    order = sorted(todo, key=lambda k: (len(todo[k]), k))
    started = time.perf_counter()
    for start in range(0, len(order), _SHARD):
        batch = order[start : start + _SHARD]
        vectors = np.asarray(embedder([todo[k] for k in batch]), dtype=np.float32)
        _atomic(cache / f"{uuid.uuid4().hex}.npz",
                lambda f: np.savez(f, keys=np.array(batch), vectors=vectors))
        known.update(zip(batch, vectors))
        done = start + len(batch)
        log(f"  embedded {done}/{len(order)} "
            f"({done / (time.perf_counter() - started):.0f} chunks/s)")
    return np.stack([known[k] for k in keys]).astype(np.float32), len(order)


# ------------------------------------------------------------------- build / load


@dataclass
class Units:
    """Unit ``i`` belongs to chunk ``owner[i]`` and has vector ``vectors[text[i]]``.
    Rows repeat from filing to filing, so each distinct text is embedded once."""

    vectors: np.ndarray  # float16
    text: np.ndarray
    owner: np.ndarray


@dataclass
class Index:
    variant: str
    ids: list[str]
    texts: list[str]
    metadata: list[dict]
    vectors: np.ndarray
    bm25: BM25
    meta: dict
    path: Path
    units: Units | None = None


def _build_units(chunks: list[chunking.Chunk], embedder, cache: Path, log) -> Units:
    made = [units.split(c.text, c.metadata) for c in chunks]
    distinct = sorted({u for parts in made for u in parts})
    position = {u: i for i, u in enumerate(distinct)}
    vectors, _ = _embed_cached(distinct, embedder, cache, log)
    vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)
    return Units(vectors.astype(np.float16),
                 np.array([position[u] for parts in made for u in parts], dtype=np.int32),
                 np.repeat(np.arange(len(chunks), dtype=np.int32), [len(p) for p in made]))


def build(variant: str, fixtures: bool = False, *, embedder=None, base: Path | None = None,
          log=print) -> dict:
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}")
    embedder = embedder or Embedder()
    source = manifest_path(fixtures)
    filings = read_manifest(source)
    sha = _file_sha(source)
    target = index_dir(variant, fixtures, base)
    cache = Path(base or INDEX_DIR) / "_cache"

    chunks: list[chunking.Chunk] = []
    for entry in sorted(filings, key=lambda f: f["filing_id"]):
        made = _chunks(variant, entry, _read_html(entry, fixtures))
        chunks.extend(made)
        log(f"  {entry['filing_id']}: {len(made)} chunks")
    if len({c.id for c in chunks}) != len(chunks):
        raise RuntimeError("chunk ids are not unique")

    texts = [index_text(variant, c.text, c.metadata) for c in chunks]
    started = time.perf_counter()
    vectors, embedded = _embed_cached(texts, embedder, cache, log)
    vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)
    parts = _build_units(chunks, embedder, cache, log) if variant == "v2u" else None
    meta = {
        "variant": variant,
        "corpus_manifest_sha": sha,
        "parser_version": None if variant == "v1" else PARSER_VERSION,
        "code_sha": _code_sha(variant),
        "tokenizer_version": TOKENIZER_VERSION,
        "chunk_params": _chunk_params(variant),
        "embed_model": embedder.model_name,
        "counts": {"filings": len(filings), "chunks": len(chunks), "embedded_new": embedded},
        "dim": int(vectors.shape[1]),
        "embed_seconds": round(time.perf_counter() - started, 1),
    }
    if parts:
        meta["counts"].update(units=len(parts.owner), distinct_units=len(parts.vectors))

    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=target.parent, prefix=f".{variant}-"))
    with gzip.open(staging / "chunks.jsonl.gz", "wt", encoding="utf-8") as handle:
        for c in chunks:
            handle.write(json.dumps({"id": c.id, "text": c.text, "metadata": c.metadata}) + "\n")
    np.save(staging / "vectors.npy", vectors)
    np.savez(staging / "bm25.npz", **BM25.arrays(texts))
    if parts:
        np.savez(staging / "units.npz", vectors=parts.vectors, text=parts.text, owner=parts.owner)
    (staging / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    if target.exists():
        old = target.with_name(f".{variant}-old-{uuid.uuid4().hex}")
        os.replace(target, old)
        os.replace(staging, target)
        shutil.rmtree(old)
    else:
        os.replace(staging, target)
    return meta


def load(variant: str, fixtures: bool = False, *, base: Path | None = None,
         model_name: str | None = None) -> Index:
    path = index_dir(variant, fixtures, base)
    command = f"python -m secrag.store build --variant {variant}{' --fixtures' if fixtures else ''}"
    needed = [path / n for n in ("meta.json", "chunks.jsonl.gz", "vectors.npy", "bm25.npz")]
    if variant == "v2u":
        needed.append(path / "units.npz")
    if not all(p.exists() for p in needed):
        raise IndexMissing(f"no {variant} index at {path}; run `{command}`")
    meta = json.loads(needed[0].read_text(encoding="utf-8"))
    expected = {
        "corpus_manifest_sha": _file_sha(manifest_path(fixtures)),
        "parser_version": None if variant == "v1" else PARSER_VERSION,
        "code_sha": _code_sha(variant),
        "tokenizer_version": TOKENIZER_VERSION,
        "chunk_params": _chunk_params(variant),
        "embed_model": model_name or config.EMBED_MODEL,
    }
    stale = [key for key, value in expected.items() if meta.get(key) != value]
    if stale:
        raise IndexStale(f"{variant} index is stale ({', '.join(stale)} changed); run `{command}`")
    with gzip.open(needed[1], "rt", encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle]
    vectors = np.load(needed[2])
    with np.load(needed[3]) as data:
        bm25 = BM25(data["terms"], data["indptr"], data["docs"], data["tfs"], data["lengths"])
    parts = None
    if variant == "v2u":
        with np.load(needed[4]) as data:
            parts = Units(data["vectors"], data["text"], data["owner"])
    if not len(rows) == len(vectors) == len(bm25.lengths) == meta["counts"]["chunks"] or (
            parts and len(parts.owner) != meta["counts"]["units"]):
        raise IndexStale(f"{variant} index files disagree on size; run `{command}`")
    return Index(variant, [r["id"] for r in rows], [r["text"] for r in rows],
                 [r["metadata"] for r in rows], vectors, bm25, meta, path, parts)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="secrag.store")
    parser.add_argument("command", choices=["build"])
    parser.add_argument("--variant", choices=VARIANTS, required=True)
    parser.add_argument("--fixtures", action="store_true")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    meta = build(args.variant, args.fixtures)
    print(json.dumps(meta, indent=2))
    print(f"built in {time.perf_counter() - started:.0f}s")


if __name__ == "__main__":
    main()
