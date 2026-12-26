import pytest
import requests
from pydantic import BaseModel

from secrag import config, llm, rag

FAKE_KEY = "AIzaTESTKEY_not_a_real_key_0123456789"


class Out(BaseModel):
    a: int


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "ollama")
    monkeypatch.setattr(config, "GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setattr(config, "LLM_TIMEOUT_S", 60.0)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)

    def blocked(*a, **k):
        raise AssertionError("network call in a test")

    monkeypatch.setattr(requests, "post", blocked)
    monkeypatch.setattr(llm, "_client", blocked)


class Reply:
    def __init__(self, status=200, body=None, text=""):
        self.status_code, self.body, self.text = status, body, text

    def json(self):
        return self.body


def ok(content):
    return Reply(body={"message": {"content": content}, "prompt_eval_count": 11, "eval_count": 3})


def script(monkeypatch, *steps):
    calls = []

    def post(url, json=None, timeout=None):
        calls.append((url, json, timeout))
        step = steps[min(len(calls), len(steps)) - 1]
        if isinstance(step, Exception):
            raise step
        return step

    monkeypatch.setattr(requests, "post", post)
    return calls


def test_ollama_request_shape_and_usage(monkeypatch):
    calls = script(monkeypatch, ok('{"a": 1}'))
    text, meta = llm.generate_with_meta("sys", "usr", max_tokens=77, temperature=0.0, schema=Out,
                                        model="gemini-2.5-flash-lite")
    url, body, timeout = calls[0]
    assert url.endswith("/api/chat")
    assert body["model"] == config.OLLAMA_MODEL
    assert (body["think"], body["stream"]) == (False, False)
    assert body["options"] == {"num_ctx": config.OLLAMA_NUM_CTX, "temperature": 0.0,
                               "num_predict": 77, "seed": 0}
    assert body["format"] == Out.model_json_schema()
    assert 0 < timeout <= 60
    assert meta == {"model": config.OLLAMA_MODEL, "provider": "ollama",
                    "prompt_tokens": 11, "output_tokens": 3}


def test_timeouts_stop_after_two_retries(monkeypatch):
    calls = script(monkeypatch, requests.exceptions.ReadTimeout("slow"))
    with pytest.raises(llm.ProviderTimeout):
        llm.generate("s", "u")
    assert len(calls) == 3


def test_no_retry_once_the_deadline_cannot_fit_one(monkeypatch):
    monkeypatch.setattr(config, "LLM_TIMEOUT_S", 1.0)
    calls = script(monkeypatch, requests.exceptions.ConnectionError("refused"))
    with pytest.raises(llm.ProviderUnavailable):
        llm.generate("s", "u")
    assert len(calls) == 1


def test_client_error_is_not_retried_and_key_is_redacted(monkeypatch):
    calls = script(monkeypatch, Reply(404, text=f"no model ?key={FAKE_KEY}"))
    with pytest.raises(llm.ProviderUnavailable) as e:
        llm.generate("s", "u")
    assert len(calls) == 1 and FAKE_KEY not in str(e.value)


def test_server_error_then_success(monkeypatch):
    script(monkeypatch, Reply(503, text="busy"), ok(" hi "))
    assert llm.generate("s", "u") == "hi"


def test_structured_bad_output(monkeypatch):
    script(monkeypatch, ok("not json"))
    with pytest.raises(llm.ProviderBadOutput):
        llm.generate_structured("s", "u", Out)


def gemini_error(code, details=()):
    from google.genai import errors

    return errors.APIError(code, {"error": {"code": code, "status": "X",
                                            "message": f"bad key={FAKE_KEY}",
                                            "details": list(details)}})


def fake_gemini(monkeypatch, exc):
    calls = []

    class Models:
        def generate_content(self, **kwargs):
            calls.append(kwargs)
            raise exc

    class Client:
        models = Models()

    monkeypatch.setattr(config, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(llm, "_client", lambda: Client())
    return calls


def quota(quota_id, delay="1s"):
    return [{"violations": [{"quotaId": quota_id}]}, {"retryDelay": delay}]


def test_daily_quota_fails_fast(monkeypatch):
    calls = fake_gemini(monkeypatch, gemini_error(
        429, quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier")))
    with pytest.raises(llm.ProviderRateLimited, match="daily"):
        llm.generate("s", "u")
    assert len(calls) == 1
    cfg = calls[0]["config"]
    assert cfg.http_options.api_version == "v1beta"
    assert 10_000 <= cfg.http_options.timeout <= 60_000  # milliseconds


def test_minute_quota_retries_but_not_past_deadline(monkeypatch):
    calls = fake_gemini(monkeypatch, gemini_error(429, quota("RequestsPerMinute")))
    with pytest.raises(llm.ProviderRateLimited) as e:
        llm.generate("s", "u")
    assert len(calls) == 3 and FAKE_KEY not in str(e.value)

    calls = fake_gemini(monkeypatch, gemini_error(429, quota("RequestsPerMinute", "300s")))
    with pytest.raises(llm.ProviderRateLimited):
        llm.generate("s", "u")
    assert len(calls) == 1


def test_word_generate_in_a_400_is_not_a_rate_limit(monkeypatch):
    calls = fake_gemini(monkeypatch, gemini_error(400))
    with pytest.raises(llm.ProviderUnavailable):
        llm.generate("s", "u")
    assert len(calls) == 1


def test_provider_none_and_has_key(monkeypatch):
    assert llm.has_key()
    monkeypatch.setattr(config, "LLM_PROVIDER", "none")
    assert not llm.has_key()
    with pytest.raises(llm.ProviderUnavailable):
        llm.generate("s", "u")


def test_frozen_rag_baseline_still_works(monkeypatch):
    hit = {"text": "R&D was $34.55 billion.", "score": 0.9, "metadata": {
        "company": "Apple Inc.", "ticker": "AAPL", "form": "10-K", "filing_date": "2025-10-31",
        "section": "Item 7", "url": "u"}}
    monkeypatch.setattr(rag.index, "query", lambda *a, **k: [hit])
    script(monkeypatch, ok("It was $34.55 billion [1]."))
    assert rag.answer("R&D?").answer == "It was $34.55 billion [1]."
