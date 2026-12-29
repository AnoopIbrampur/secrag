import json
import logging
from dataclasses import dataclass, field

import pytest
import requests
from fastapi.testclient import TestClient

from secrag import answering, api, config, llm, obs, retrieve, store
from test_store import FakeEmbedder

FAKE_KEY = "AIzaTEST_fake_key_000"
TABLE = "(In millions)\n| 2025 | 2024\nResearch and development | $34,550 | $31,370"
QUESTION = "What was Apple's R&D in fiscal 2025?"
GOOD = json.dumps({"status": "answered", "claims": [
    {"text": "Apple spent $34,550 million on R&D in fiscal 2025.", "citations": [1]}]})


@dataclass
class Hit:
    id: str = "c1"
    text: str = TABLE
    score: float = 0.9
    ranks: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=lambda: {
        "ticker": "AAPL", "company": "Apple Inc.", "fiscal_year": 2025, "section": "Item 7",
        "filing_date": "2025-10-31", "url": "https://example.test/a"})


class Stub:
    def __init__(self, error=None):
        self.error = error

    def search(self, question, scope, k):
        if self.error:
            raise self.error
        return [Hit()]

    def describe(self):
        return {"name": "hybrid_filter", "chunks": 1, "filings": [
            {"filing_id": "AAPL-FY2025", "ticker": "AAPL", "company": "Apple Inc.",
             "fiscal_year": 2025, "period_end": "2025-09-27"}]}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "none")
    monkeypatch.setattr(config, "GEMINI_API_KEY", FAKE_KEY)
    for name in ("TRUST_PROXY", "LOG_QUESTIONS", "SECRAG_FIXTURES", "RETRIEVAL_PRESET"):
        monkeypatch.delenv(name, raising=False)

    def blocked(*a, **k):
        raise AssertionError("network call in a test")

    monkeypatch.setattr(requests, "post", blocked)


@pytest.fixture
def logs():
    lines = []

    class Capture(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = Capture()
    obs.logger.addHandler(handler)
    yield lines
    obs.logger.removeHandler(handler)


def client(retriever=None, loader=None, **kwargs):
    app = api.create_app(loader=loader or (lambda preset: retriever or Stub()), **kwargs)
    test = TestClient(app, raise_server_exceptions=False)
    test.__enter__()
    app.state.loading.join(5)
    return test


def ask(test, question=QUESTION, headers=None, **body):
    return test.post("/api/query", json={"question": question, **body}, headers=headers)


def fails(error):
    def generator(system, user, schema):
        raise error

    return generator


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code
    assert error["request_id"] == response.headers["x-request-id"]


def test_answer_keeps_old_fields_and_flat_sources(logs):
    response = ask(client(generator=lambda *a: GOOD), headers={"X-Request-ID": "abc-123"})
    body = response.json()
    assert response.status_code == 200, body
    assert body["question"] == QUESTION and "[1]" in body["answer"]
    assert body["latency_ms"]["total_ms"] >= 0
    source = body["sources"][0]
    assert (source["n"], source["ticker"], source["fiscal_year"], source["section"]) == \
        (1, "AAPL", 2025, "Item 7")
    assert source["url"] and source["filing_date"] and source["text"] and "$34,550" in source["excerpt"]
    assert body["request_id"] == response.headers["x-request-id"] == "abc-123"
    record = json.loads(logs[-1])
    assert record["request_id"] == "abc-123" and record["sources"] == 1
    assert record["question_length"] == len(QUESTION) and record["preset"] == "units"
    assert record["rejected_claims"] == 0 and record["status"] == 200


def test_offline_mode_returns_extracts():
    body = ask(client()).json()
    assert body["mode"] == "extractive" and body["sources"] and not body["claims"]


def test_bad_request_id_is_replaced():
    response = ask(client(), headers={"X-Request-ID": "bad id\twith spaces"})
    assert response.headers["x-request-id"] != "bad id\twith spaces"


@pytest.mark.parametrize("body", [
    {"question": "hi"}, {"question": "x" * 1001}, {"question": QUESTION, "ticker": "A1"},
    {"question": QUESTION, "top_k": 11}, {"question": QUESTION, "method": "baseline"}, {},
])
def test_invalid_requests(body):
    response = client().post("/api/query", json=body)
    assert_error(response, 422, "invalid_request")
    assert "x" * 50 not in response.text


def test_malformed_json_and_unknown_route():
    test = client()
    assert_error(test.post("/api/query", content=b"{", headers={"content-type": "application/json"}),
                 422, "invalid_request")
    assert_error(test.get("/nope"), 404, "not_found")
    assert_error(test.get("/api/query"), 405, "method_not_allowed")


@pytest.mark.parametrize("content", [b"x" * 9000, iter([b"x" * 5000, b"x" * 5000])],
                         ids=["declared", "chunked"])
def test_oversized_body(content):
    response = client().post("/api/query", content=content,
                             headers={"content-type": "application/json"})
    assert_error(response, 413, "body_too_large")


@pytest.mark.parametrize("error,status,code", [
    (llm.ProviderUnavailable("boom"), 503, "provider_unavailable"),
    (llm.ProviderTimeout("boom"), 504, "provider_timeout"),
    (llm.ProviderRateLimited("boom"), 429, "provider_rate_limited"),
    (llm.ProviderError("boom"), 503, "provider_unavailable"),
])
def test_provider_failure_keeps_the_evidence(error, status, code, logs):
    response = ask(client(generator=fails(error)))
    assert_error(response, status, code)
    assert "boom" not in response.text
    source = response.json()["sources"][0]
    assert "$34,550" in source["excerpt"]
    assert json.loads(logs[-1])["sources"] == 1


def test_bad_provider_output(monkeypatch):
    def answer(*a, **k):
        raise llm.ProviderBadOutput("raw")

    monkeypatch.setattr(answering, "answer", answer)
    response = ask(client())
    assert_error(response, 502, "provider_bad_output")
    assert "sources" not in response.json()


def test_busy_model():
    held = []

    def slow(system, user, schema):
        held.append(ask(test))  # a second request while the only slot is taken
        return GOOD

    test = client(generator=slow, concurrency=1, busy_wait_s=0.01)
    assert ask(test).status_code == 200
    assert_error(held[0], 503, "busy")
    assert held[0].json()["sources"]
    assert ask(test).status_code == 200  # the slot was released


def test_internal_error_leaks_nothing(logs):
    response = ask(client(Stub(error=ValueError(f"secret {QUESTION} /Users/x"))))
    assert_error(response, 500, "internal")
    assert "secret" not in response.text and "/Users" not in response.text
    record = json.loads(logs[-1])
    assert record["error_type"] == "ValueError" and "secret" not in logs[-1]


def test_rate_limit_and_forwarded_header(monkeypatch):
    test = client(rate_per_minute=2)
    assert [ask(test).status_code for _ in range(2)] == [200, 200]
    response = ask(test, headers={"X-Forwarded-For": "9.9.9.9"})
    assert_error(response, 429, "rate_limited")
    assert 1 <= int(response.headers["retry-after"]) <= 60
    assert test.get("/health").status_code == 200
    monkeypatch.setenv("TRUST_PROXY", "1")
    assert ask(test, headers={"X-Forwarded-For": "1.1.1.1, 9.9.9.9"}).status_code == 200


def test_only_the_last_forwarded_hop_counts(monkeypatch):
    monkeypatch.setenv("TRUST_PROXY", "1")
    test = client(rate_per_minute=1)

    def send(spoofed):
        return test.post("/api/query", json={"question": QUESTION}, headers=[
            ("X-Forwarded-For", spoofed), ("X-Forwarded-For", "9.9.9.9")]).status_code

    assert [send("1.1.1.1"), send("2.2.2.2")] == [200, 429]


def test_rate_limiter_is_bounded_and_recovers():
    now = [0.0]
    limiter = api.RateLimiter(1, max_clients=3, clock=lambda: now[0])
    for i in range(10):
        limiter.retry_after(str(i))
    assert len(limiter.hits) == 3 and limiter.retry_after("9") == 60
    now[0] = 61
    assert limiter.retry_after("9") is None


def raising(error):
    def loader(preset):
        raise error

    return loader


@pytest.mark.parametrize("error,word", [
    (store.IndexMissing("no index at /Users/someone"), "missing"),
    (store.IndexStale("stale /Users/someone"), "stale"),
    (ImportError("torch at /Users/someone"), "failed to load"),
])
def test_not_ready_when_the_index_cannot_load(error, word):
    test = client(loader=raising(error))
    response = test.get("/ready")
    assert response.status_code == 503 and word in response.json()["reasons"][0]
    assert "/Users" not in response.text
    assert test.get("/health").json() == {"status": "ok"}
    assert_error(ask(test), 503, "index_not_ready")


def test_health_answers_while_loading():
    release = __import__("threading").Event()
    app = api.create_app(loader=lambda preset: release.wait(5) and Stub())
    with TestClient(app) as test:
        assert test.get("/health").status_code == 200
        assert test.get("/ready").json()["reasons"] == ["index is still loading"]
        release.set()
        app.state.loading.join(5)
        assert test.get("/ready").json() == {"ready": True, "reasons": []}


def test_ready_needs_a_configured_provider_and_known_preset(monkeypatch):
    assert client(preset="nope").get("/ready").status_code == 503
    monkeypatch.setattr(config, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(config, "GEMINI_API_KEY", None)
    assert "provider" in client().get("/ready").json()["reasons"][0]


def test_ready_notices_a_changed_manifest(tmp_path, monkeypatch):
    class Indexed(Stub):
        class index:
            path = tmp_path / "v2h"
            variant = "v2h"

        def describe(self):
            return {**super().describe(), "corpus_manifest_sha": "old"}

    manifest = tmp_path / "manifest.json"
    manifest.write_text("[]")
    monkeypatch.setattr(store, "manifest_path", lambda fixtures=False: manifest)
    assert client(Indexed()).get("/ready").json()["reasons"] == \
        ["index does not match the corpus manifest"]


def test_corpus_listing():
    body = client().get("/api/corpus").json()
    assert body["companies"][0]["fiscal_years"] == [2025]
    assert body["counts"] == {"companies": 1, "filings": 1, "chunks": 1}
    assert set(body["updated"]) == {"latest_filing", "downloaded"}
    assert (body["mode"], body["provider"], body["retrieval"]["name"]) == \
        ("extractive", "none", "hybrid_filter")


def test_logs_hold_no_question_or_key_unless_asked(monkeypatch, logs):
    question = f"Apple R&D zebra-token {FAKE_KEY}"
    ask(client(), question)
    assert "zebra-token" not in "".join(logs) and FAKE_KEY not in "".join(logs)
    monkeypatch.setenv("LOG_QUESTIONS", "1")
    ask(client(), question)
    assert "zebra-token" in logs[-1] and FAKE_KEY not in logs[-1]


def test_html_in_the_question_comes_back_as_json_only():
    question = "What is Apple's <script>alert(1)</script> spend?"
    response = ask(client(), question)
    assert response.headers["content-type"] == "application/json"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.json()["question"] == question


def test_page_headers_allow_only_its_own_inline_blocks():
    response = client().get("/")
    policy = response.headers["content-security-policy"]
    script = policy.split("script-src")[1].split(";")[0]
    assert "'sha256-" in script and "unsafe-inline" not in script
    assert response.headers["x-frame-options"] == "DENY"
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize("variant, preset, expected", [
    ("v2h", "dense_filter", ["dense_filter", "hybrid_filter", "bm25_filter", "hybrid_filter_rerank"]),
    ("v2u", "units", ["units", "dense_filter", "hybrid_filter", "bm25_filter", "hybrid_filter_rerank"]),
])
def test_only_methods_the_index_can_run_are_offered(tmp_path, variant, preset, expected):
    store.build(variant, True, embedder=FakeEmbedder(), base=tmp_path, log=lambda *_: None)
    index = store.load(variant, True, base=tmp_path, model_name=FakeEmbedder.model_name)
    retriever = retrieve.Retriever(preset, index=index, query_embedder=lambda q: FakeEmbedder()([q])[0])
    test = client(retriever, preset=preset)
    assert test.get("/api/corpus").json()["methods"] == expected
    body = {"question": "What was Northwind Tools revenue?", "method": "units"}
    assert test.post("/api/query", json=body).status_code == (200 if variant == "v2u" else 422)
