"""Export of the static demo: examples, result numbers and the browser search files."""

import hashlib
import json
import re

import numpy as np
import pytest

from secrag import config, facts, factstore, site, store, verified
from secrag.retrieve import Retriever
from test_store import FakeEmbedder

TICKERS = ("NWTL", "HGRD")
HOSTILE = '</p><script>alert(1)</script><img src=x onerror=alert(2)> "quoted" \u2028 $1,234'
PRIVATE = re.compile(r"/Users/|/home/[a-z]|/private/|AIza[\w-]{10}|sk-ant-|API_KEY")


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    path = tmp_path_factory.mktemp("index")
    store.build("v2u", True, embedder=FakeEmbedder(), base=path, log=lambda *_: None)
    return path


@pytest.fixture
def index(base):
    return store.load("v2u", True, base=base, model_name=FakeEmbedder.model_name)


def fixture_facts():
    filings = store.read_manifest(store.manifest_path(True))
    return factstore.FactStore([r for f in filings for r in factstore.normalize(
        f["filing_id"], facts.extract_facts(factstore._raw(f, True)))], filings)


class Inputs:
    """A recorded run and result files for the fixture corpus."""

    def __init__(self, root, index):
        self.index, self.results = index, root / "results"
        self.results.mkdir()
        self.run = self.results / "answers_dev_final.jsonl"
        self.config = root / "examples.config.json"
        self.header = {"system": "final", "split": "dev", "variant": "v2u", "model": "m:1",
                       "preset": "units", "date": "2030-01-02",
                       "corpus_sha": index.meta["corpus_manifest_sha"]}
        source = {"n": 1, "id": index.ids[0], "sha": sha(index.texts[0])}
        common = {"claims": [], "rejected_claims": [], "assumptions": [], "sources": [],
                  "error": None, "reason": None, "calls": [{"raw": "/Users/someone"}]}
        self.records = [
            {**common, "id": "q-ok", "question": "Q1?", "status": "answered",
             "answer": "A [1].", "sources": [source],
             "claims": [{"text": "A.", "citations": [1], "notes": []}]},
            {**common, "id": "q-no", "question": "Q2?", "status": "abstained",
             "reason": "company_not_in_corpus", "answer": "No filing."},
        ]
        self.listed = [{"id": "q-ok", "note": None, "kind": "answer"},
                       {"id": "q-no", "note": None, "kind": "refusal"}]

    def write(self):
        lines = [{"header": self.header}, *self.records]
        self.run.write_text("\n".join(map(json.dumps, lines)) + "\n")
        self.config.write_text(json.dumps(self.listed))
        return self

    def export(self, out):
        out.mkdir(exist_ok=True)
        return site.export(out, run_path=self.run, index=self.index, tickers=TICKERS,
                           filings=store.read_manifest(store.manifest_path(True)),
                           config_path=self.config, results_dir=self.results, facts=fixture_facts())


@pytest.fixture
def inputs(tmp_path, index):
    return Inputs(tmp_path, index).write()


def read(out, name):
    return json.loads((out / name).read_text())


def test_quantize_keeps_ranking():
    rng = np.random.default_rng(1)
    v = rng.normal(size=(50, 16)).astype(np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    q, scale = site.quantize(v)
    assert q.dtype == np.int8 and np.abs(q).max() == 127
    assert np.argmax(q.astype(np.float32) @ v[3]) == 3
    assert np.allclose(q.astype(np.float32) * scale / 127, v, atol=scale / 127)


def test_export_is_deterministic(inputs, tmp_path):
    inputs.export(tmp_path / "a")
    inputs.export(tmp_path / "b")
    for name in site.GENERATED:
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes(), name


def test_examples_copy_the_run_and_the_passages(inputs, tmp_path):
    inputs.export(tmp_path / "out")
    data = read(tmp_path / "out", "examples.json")
    assert data["run"] == {"date": "2030-01-02", "model": "m:1", "split": "dev",
                           "preset": "units"}
    first = data["examples"][0]
    assert first["answer"] == "A [1]." and first["sources"][0]["text"] == inputs.index.texts[0]
    assert "calls" not in first


def test_search_files_hold_the_latest_filing_of_each_company(inputs, tmp_path):
    inputs.export(tmp_path / "out")
    meta, chunks = read(tmp_path / "out", "meta.json"), read(tmp_path / "out", "chunks.json")
    assert [f["key"] for f in meta["filings"]] == ["HGRD-FY2024", "NWTL-FY2024"]
    assert {c["f"] for c in chunks} == {"HGRD-FY2024", "NWTL-FY2024"}
    vectors = (tmp_path / "out" / "vectors.bin").read_bytes()
    assert len(vectors) == meta["dim"] * meta["count"] == meta["dim"] * len(chunks)


def test_unit_files_rank_passages_as_the_server_does(inputs, tmp_path):
    inputs.export(tmp_path / "out")
    meta, chunks = read(tmp_path / "out", "meta.json"), read(tmp_path / "out", "chunks.json")
    index, vector = inputs.index, np.random.default_rng(4).normal(size=32).astype(np.float32)
    vector /= np.linalg.norm(vector)
    server = Retriever("units", index=index, query_embedder=lambda q: vector)
    for f in meta["filings"]:
        data = (tmp_path / "out" / f"units-{f['ticker']}.bin").read_bytes()
        start = (f["units"] * 2 + 3) // 4 * 4  # as the page computes it
        owners = np.frombuffer(data, "<u2", f["units"])
        vectors = np.frombuffer(data, np.int8, offset=start).reshape(f["units"], meta["dim"])
        own = [c["t"] for c in chunks if c["f"] == f["key"]]
        best = np.full(len(own), -1.0)
        np.maximum.at(best, owners, vectors @ vector * f["unit_scale"] / 127)
        want = server._best_units(vector, [f["key"]])[server._filing == f["key"]]
        assert np.allclose(best, want, atol=0.02)


def test_changed_passage_fails_and_writes_nothing(inputs, tmp_path):
    inputs.index.texts[0] += " edited"
    with pytest.raises(site.ExportError, match="differs"):
        inputs.export(tmp_path / "out")
    assert not (tmp_path / "out" / "examples.json").exists()


@pytest.mark.parametrize("change, message", [
    (lambda i: i.listed.append({"id": "nope", "kind": "answer"}), "not in"),
    (lambda i: i.listed.append(dict(i.listed[0])), "twice"),
    (lambda i: i.listed[0].update(kind="refusal"), "refusal"),
    (lambda i: i.listed[1].update(kind="answer"), "answer"),
    (lambda i: i.listed[0].update(kind="failure"), "note"),
    (lambda i: i.header.update(corpus_sha="x"), "corpus"),
    (lambda i: i.header.update(system="baseline"), "final"),
    (lambda i: i.header.pop("date"), "no date"),
])
def test_bad_inputs_fail(inputs, tmp_path, change, message):
    change(inputs)
    inputs.write()
    with pytest.raises(site.ExportError, match=message):
        inputs.export(tmp_path / "out")


def test_answer_the_scorer_marked_wrong_cannot_be_shown_as_right(inputs, tmp_path):
    (inputs.results / "answers_dev_final.score.json").write_text(json.dumps(
        {"header": {"system": "final", "split": "dev"}, "rows": [{"id": "q-ok", "correct": False}],
         "skipped": {"x": "not run"}}))
    with pytest.raises(site.ExportError, match="not a correct answer"):
        inputs.export(tmp_path / "out")


def test_hostile_text_stays_data_and_nothing_private_is_written(inputs, tmp_path):
    inputs.index.texts[0] = HOSTILE
    inputs.records[0]["sources"][0]["sha"] = sha(HOSTILE)
    inputs.write()
    out = tmp_path / "out"
    inputs.export(out)
    assert read(out, "examples.json")["examples"][0]["sources"][0]["text"] == HOSTILE
    for name in ("examples.json", "results.json", "meta.json"):
        assert not PRIVATE.search((out / name).read_text()), name


def retrieval(results, name, value, split="dev"):
    (results / f"retrieval_{split}_{name}.json").write_text(json.dumps(
        {"benchmark_sha256": "b", "summary": {"n": 61, "complete@5": value},
         "questions": [{"question": "locked question"}]}))


def score(results, system, skipped=None, split="dev", **extra):
    (results / f"answers_{split}_{system}.score.json").write_text(json.dumps(
        {"header": {"system": system, "split": split}, "benchmark_sha256": "b",
         "skipped": skipped or {}, "rows": [], "metrics": {
             "accuracy (errors count as wrong)": {"value": 0.5, "n": 77},
             "accuracy, non-prose": {"value": 0.6, "n": 57},
             "abstention recall": {"value": None, "n": 0}}, **extra}))


def test_results_omit_what_is_missing(tmp_path):
    assert site.export_results(tmp_path) == {"split": "dev", "bench": "v1", "metrics": []}
    retrieval(tmp_path, "baseline", 0.25)
    assert site.export_results(tmp_path)["metrics"] == []  # no number to compare with
    retrieval(tmp_path, "dense_filter", 0.64)
    score(tmp_path, "baseline")
    (only,) = site.export_results(tmp_path)["metrics"]
    assert only["final"] == {"value": 0.64, "n": 61} and only["baseline"]["value"] == 0.25
    score(tmp_path, "final")
    metrics = site.export_results(tmp_path)["metrics"]
    assert [m["label"] for m in metrics][1:] == ["Questions handled correctly: right answer or right refusal"]  # null metric left out


def test_results_skip_partial_runs_and_say_when_prose_is_left_out(tmp_path):
    score(tmp_path, "baseline")
    score(tmp_path, "final", skipped={"q": "not run"})
    assert site.export_results(tmp_path)["metrics"] == []
    score(tmp_path, "final", headline_excludes_prose=True)
    (only,) = site.export_results(tmp_path)["metrics"]
    assert only["final"] == {"value": 0.6, "n": 57} and "left out" in only["label"]


def test_results_switch_to_the_test_split_and_never_mix(tmp_path):
    for name, value in (("baseline", 0.25), ("dense_filter", 0.64)):
        retrieval(tmp_path, name, value)
    score(tmp_path, "baseline")
    score(tmp_path, "final")
    retrieval(tmp_path, "baseline", 0.2, split="test")
    assert site.export_results(tmp_path)["split"] == "dev"  # half a comparison is not enough
    retrieval(tmp_path, "dense_filter", 0.5, split="test")
    out = site.export_results(tmp_path)
    assert out["split"] == "test" and [m["final"]["value"] for m in out["metrics"]] == [0.5]
    score(tmp_path, "baseline", split="test")
    score(tmp_path, "final", split="test")
    out = site.export_results(tmp_path)
    assert out["split"] == "test" and len(out["metrics"]) == 2
    assert "locked" not in json.dumps(out)


def second_test(folder, skipped):
    folder.mkdir(exist_ok=True)
    for preset, value in (("dense_filter", 0.4), ("units", 0.8)):
        (folder / f"retrieval_test_{preset}.json").write_text(json.dumps(
            {"benchmark_sha256": "b", "summary": {"n": 9, "complete_sent": value},
             "questions": [{"id": "p1", "type": "prose"}, {"id": "n1", "type": "numeric"}]}))
    for system in ("previous", "final"):
        metrics = {k: {"value": 0.5, "n": 8} for k in ("accuracy, non-prose", "accuracy: compare_companies",
                                                       "false refusals (answerable)", "abstention recall")}
        (folder / f"answers_test_{system}.score.json").write_text(json.dumps(
            {"header": {"system": system, "split": "test"}, "benchmark_sha256": "b",
             "skipped": skipped, "metrics": metrics}))


def test_results_show_the_second_locked_test_once_it_is_finished(tmp_path):
    second_test(tmp_path / "v2", {"p1": "not run", "n1": "not run"})
    assert site.export_results(tmp_path)["bench"] == "v1"
    second_test(tmp_path / "v2", {"p1": "not run"})  # written text is searched but never answered
    out = site.export_results(tmp_path)
    assert (out["bench"], out["split"], len(out["metrics"])) == ("v2", "test", 5)
    assert (out["metrics"][0]["baseline"]["value"], out["metrics"][0]["final"]["value"]) == (0.4, 0.8)


# --- what is committed in site/ ---


def test_committed_examples_match_the_curated_list():
    listed = json.loads((site.SITE_DIR / "examples.config.json").read_text())
    shown = json.loads((site.SITE_DIR / "examples.json").read_text())["examples"]
    assert [(e["id"], e["kind"], e["note"]) for e in shown] == \
        [(e["id"], e["kind"], e["note"]) for e in listed]


def test_committed_examples_are_rows_of_the_recorded_run():
    path = site.RUN_PATH
    if not path.exists():
        pytest.skip("the recorded run is not in this checkout")
    _, records = site.read_run(path)
    for shown in json.loads((site.SITE_DIR / "examples.json").read_text())["examples"]:
        for key in ("question", "status", "reason", "answer"):
            assert shown[key] == records[shown["id"]][key], (shown["id"], key)


def test_committed_site_is_small_and_holds_nothing_private():
    files = [p for p in site.SITE_DIR.iterdir() if p.is_file() and not p.name.startswith(".")]
    assert sum(p.stat().st_size for p in files) <= site.MAX_SITE_BYTES
    for path in files:
        if path.suffix in (".json", ".html"):
            assert not PRIVATE.search(path.read_text()), path.name


def test_live_files_answer_like_the_server_and_hold_nothing_private(inputs, tmp_path):
    out = tmp_path / "out"
    inputs.export(out)
    live = read(out, "live.json")
    data = (out / "facts.bin").read_bytes()
    assert live["facts_sha256"] == hashlib.sha256(data).hexdigest()
    assert {f"src/secrag/{n}.py" for n in site.LIVE_CODE} <= set(live["files"])
    assert not any("eval" in path or ".env" in path for path in live["files"])
    filing = live["filings"][0]
    question = f"What was {filing['company']}'s total revenue in fiscal {filing['fiscal_year']}?"
    assert verified.ask(question, verified.unpack(data, live["filings"])) == verified.ask(question, fixture_facts())


def test_published_live_code_is_the_code_in_the_repository():
    live = json.loads((config.ROOT / "site" / "live.json").read_text())
    for path, text in live["files"].items():
        assert (config.ROOT / path).read_text(encoding="utf-8") == text, f"{path} changed: run python -m secrag.site"
    data = (config.ROOT / "site" / "facts.bin").read_bytes()
    assert hashlib.sha256(data).hexdigest() == live["facts_sha256"]


def test_contrast_is_a_recorded_answer_beside_a_verified_one():
    shown = json.loads((config.ROOT / "site" / "contrast.json").read_text())
    _, records = site.read_run(config.ROOT / shown["before"]["run"])
    assert shown["before"]["answer"] == records[shown["before"]["id"]]["answer"]
    assert shown["after"]["verification"] == "verified" and shown["after"]["question"] == shown["question"]
