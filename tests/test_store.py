"""Index build and load, on the fixture corpus with a fake embedder."""

import hashlib

import numpy as np
import pytest

from secrag import store


class FakeEmbedder:
    """Deterministic vectors from a hash of the text."""

    model_name = "fake-hash"

    def __init__(self):
        self.seen = 0

    def __call__(self, texts):
        self.seen += len(texts)
        return np.stack([
            np.frombuffer(hashlib.sha256(t.encode()).digest(), dtype=np.uint8) - 127.5
            for t in texts
        ]).astype(np.float32)


def _build(variant, base, embedder=None):
    return store.build(variant, True, embedder=embedder or FakeEmbedder(), base=base,
                       log=lambda *_: None)


def _load(variant, base):
    return store.load(variant, True, base=base, model_name=FakeEmbedder.model_name)


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    path = tmp_path_factory.mktemp("index")
    for variant in store.VARIANTS:
        _build(variant, path)
    return path


def test_units_point_at_their_chunks(base):
    index = _load("v2u", base)
    parts = index.units
    assert len(parts.owner) == len(parts.text) == index.meta["counts"]["units"]
    assert set(parts.owner.tolist()) == set(range(len(index.ids)))  # every chunk has one
    assert len(parts.vectors) == index.meta["counts"]["distinct_units"] == parts.text.max() + 1
    assert index.ids == _load("v2h", base).ids and _load("v2h", base).units is None


@pytest.mark.parametrize("variant", store.VARIANTS)
def test_load_round_trip(base, variant):
    index = _load(variant, base)
    n = index.meta["counts"]["chunks"]
    assert n == len(index.ids) == len(index.texts) == len(index.vectors) > 0
    assert index.vectors.dtype == np.float32
    assert np.allclose(np.linalg.norm(index.vectors, axis=1), 1, atol=1e-5)
    for key in ("filing_id", "fiscal_year", "accession", "ticker", "section"):
        assert key in index.metadata[0]
    assert index.path == base / "fixtures" / variant


def test_v1_text_is_exactly_the_legacy_output(base):
    from secrag import chunk, ingest

    entry = store.read_manifest(store.manifest_path(True))[0]
    html = (store.FIXTURES_DIR / f"{entry['accession']}.htm").read_text()
    legacy = chunk.chunk_filing(entry, ingest.extract_text(html))
    index = _load("v1", base)
    mine = [(t, m["section"]) for t, m in zip(index.texts, index.metadata)
            if m["accession"] == entry["accession"]]
    assert mine == [(c.text, c.metadata["section"]) for c in legacy]


def test_second_build_embeds_nothing_and_is_identical(base):
    before = _load("v2h", base)
    embedder = FakeEmbedder()
    meta = _build("v2h", base, embedder)
    after = _load("v2h", base)
    assert embedder.seen == 0 and meta["counts"]["embedded_new"] == 0
    assert after.ids == before.ids
    assert np.array_equal(after.vectors, before.vectors)


def test_header_variant_embeds_header_but_stores_plain_text(base):
    plain, headed = _load("v2", base), _load("v2h", base)
    assert plain.texts == headed.texts
    assert not np.array_equal(plain.vectors, headed.vectors)
    assert "northwind" in headed.bm25.vocab


def test_missing_and_stale(base, tmp_path):
    with pytest.raises(store.IndexMissing):
        store.load("v2", True, base=tmp_path)
    with pytest.raises(store.IndexStale):
        store.load("v2", True, base=base, model_name="another-model")
