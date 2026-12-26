"""LLM abstraction over two providers: Google Gemini and a local Ollama server.

The rest of the codebase calls `generate` / `generate_structured` /
`generate_with_meta` and never touches a provider directly. The provider is
chosen by `LLM_PROVIDER` (gemini | ollama | none).

Every call has a total time budget (`LLM_TIMEOUT_S`), at most `MAX_RETRIES`
retries for transient failures only, and raises a `ProviderError` subclass whose
message never contains a credential.
"""

from __future__ import annotations

import re
import time
from functools import lru_cache

import requests
from pydantic import BaseModel, ValidationError

from . import config

MAX_RETRIES = 2
# The Gemini API refuses request deadlines shorter than this.
_GEMINI_MIN_TIMEOUT_S = 10.0


class ProviderError(RuntimeError):
    """Base class. A RuntimeError so existing `except RuntimeError` still applies."""


class ProviderUnavailable(ProviderError):
    pass


class ProviderTimeout(ProviderError):
    pass


class ProviderRateLimited(ProviderError):
    pass


class ProviderBadOutput(ProviderError):
    pass


class _Transient(Exception):
    """Internal: a failure worth retrying, carrying the error to raise if we give up."""

    def __init__(self, error: ProviderError, delay: float | None = None):
        super().__init__(str(error))
        self.error = error
        self.delay = delay


def _redact(text: object) -> str:
    out = str(text or "")
    if config.GEMINI_API_KEY:
        out = out.replace(config.GEMINI_API_KEY, "***")
    out = re.sub(r"AIza[0-9A-Za-z_\-]{10,}", "***", out)
    out = re.sub(r"(?i)((?:api[_-]?)?key=)[^&\s'\"]+", r"\1***", out)
    return out[:200]


# --- Gemini ---

@lru_cache(maxsize=1)
def _client():
    from google import genai
    from google.genai import types

    if not config.GEMINI_API_KEY:
        raise ProviderUnavailable(
            "GEMINI_API_KEY is not set. Get a free key at "
            "https://aistudio.google.com/apikey and add it to .env, or set "
            "LLM_PROVIDER=ollama."
        )
    return genai.Client(
        api_key=config.GEMINI_API_KEY,
        http_options=types.HttpOptions(
            api_version=config.GEMINI_API_VERSION,
            timeout=int(config.LLM_TIMEOUT_S * 1000),  # milliseconds
        ),
    )


def _gen_config(system: str, max_tokens: int, model: str, temperature: float,
                schema: type[BaseModel] | None, timeout_s: float):
    from google.genai import types

    kwargs: dict = {
        "system_instruction": system,
        "max_output_tokens": max_tokens,
        "temperature": temperature,
        "http_options": types.HttpOptions(
            api_version=config.GEMINI_API_VERSION, timeout=int(timeout_s * 1000)
        ),
    }
    # 2.5-era flash models "think" by default, which can eat the whole token
    # budget and return empty text. We don't need it for grounded extraction or
    # judging. The "*-latest" aliases also point at 2.5-era models.
    if model.startswith("gemini-2.5") or "latest" in model:
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    if schema is not None:
        kwargs["response_mime_type"] = "application/json"
        kwargs["response_schema"] = schema
    return types.GenerateContentConfig(**kwargs)


def _quota_info(details: object) -> tuple[bool, float | None]:
    """(is a per-day quota, server-suggested retry delay in seconds)."""
    daily, delay = False, None
    if isinstance(details, dict):
        entries = (details.get("error") or details).get("details") or []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for v in entry.get("violations") or []:
                if "perday" in str(v.get("quotaId", "")).lower():
                    daily = True
            m = re.fullmatch(r"([\d.]+)s", str(entry.get("retryDelay", "")))
            if m:
                delay = float(m.group(1))
    return daily, delay


def _classify_gemini(e: Exception) -> Exception:
    """Map an SDK/transport exception to a ProviderError or a _Transient."""
    code = getattr(e, "code", None)
    if isinstance(code, int):
        what = f"gemini HTTP {code} {getattr(e, 'status', '') or ''}: " \
               f"{_redact(getattr(e, 'message', ''))}"
        if code == 429:
            daily, delay = _quota_info(getattr(e, "details", None))
            if daily:
                return ProviderRateLimited("gemini daily quota exhausted (HTTP 429)")
            return _Transient(ProviderRateLimited(what), delay)
        if code in (408, 504):
            return _Transient(ProviderTimeout(what))
        if code >= 500:
            return _Transient(ProviderUnavailable(what))
        return ProviderUnavailable(what)

    names = {c.__name__ for c in type(e).__mro__}
    kind = type(e).__name__
    if any(n.endswith("Timeout") or n.endswith("TimeoutException") or n == "TimeoutError"
           for n in names):
        return _Transient(ProviderTimeout(f"gemini request timed out ({kind})"))
    if names & {"TransportError", "ConnectionError", "NetworkError", "OSError"}:
        return _Transient(ProviderUnavailable(f"gemini connection failed ({kind})"))
    return ProviderUnavailable(f"gemini request failed ({kind})")


def _gemini_once(system, user, max_tokens, model, temperature, schema, timeout_s):
    client = _client()
    cfg = _gen_config(system, max_tokens, model, temperature, schema,
                      max(timeout_s, _GEMINI_MIN_TIMEOUT_S))
    try:
        resp = client.models.generate_content(model=model, contents=user, config=cfg)
        text = resp.text or ""
    except Exception as e:  # noqa: BLE001 - classified by type and status code
        raise _classify_gemini(e) from None
    usage = getattr(resp, "usage_metadata", None)
    return (text,
            getattr(usage, "prompt_token_count", None),
            getattr(usage, "candidates_token_count", None))


# --- Ollama ---

def _ollama_once(system, user, max_tokens, model, temperature, schema, timeout_s):
    body: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "think": False,
        "stream": False,
        "options": {
            "num_ctx": config.OLLAMA_NUM_CTX,
            "temperature": temperature,
            "num_predict": max_tokens,
            "seed": 0,
        },
    }
    if schema is not None:
        body["format"] = schema.model_json_schema()
    try:
        r = requests.post(f"{config.OLLAMA_URL}/api/chat", json=body, timeout=timeout_s)
    except requests.exceptions.Timeout:
        raise _Transient(ProviderTimeout("ollama request timed out")) from None
    except requests.exceptions.RequestException as e:
        raise _Transient(ProviderUnavailable(
            f"cannot reach ollama ({type(e).__name__})")) from None
    if r.status_code != 200:
        what = f"ollama HTTP {r.status_code}: {_redact(r.text)}"
        if r.status_code == 429:
            raise _Transient(ProviderRateLimited(what))
        if r.status_code >= 500:
            raise _Transient(ProviderUnavailable(what))
        raise ProviderUnavailable(what)
    try:
        data = r.json()
        text = data["message"]["content"] or ""
    except (ValueError, KeyError, TypeError):
        raise ProviderBadOutput("ollama returned an unexpected response shape") from None
    return text, data.get("prompt_eval_count"), data.get("eval_count")


# --- Public API ---

def provider() -> str:
    return config.LLM_PROVIDER


def _resolve_model(model: str | None, default: str) -> str:
    if provider() == "ollama":
        # Gemini model names passed by older callers mean nothing to Ollama.
        if not model or model.startswith("gemini"):
            return config.OLLAMA_MODEL
        return model
    return model or default


def generate_with_meta(system: str, user: str, max_tokens: int = 1024,
                       model: str | None = None, temperature: float = 0.2,
                       schema: type[BaseModel] | None = None) -> tuple[str, dict]:
    """Generate text (JSON text when `schema` is given) plus model and token usage."""
    name = provider()
    once = {"gemini": _gemini_once, "ollama": _ollama_once}.get(name)
    if once is None:
        raise ProviderUnavailable(
            "no LLM provider configured (set LLM_PROVIDER=gemini or ollama)"
            if name == "none" else f"unknown LLM_PROVIDER {name!r}"
        )
    model = _resolve_model(model, config.ANSWER_MODEL)
    deadline = time.monotonic() + config.LLM_TIMEOUT_S
    min_attempt = _GEMINI_MIN_TIMEOUT_S if name == "gemini" else 1.0

    for attempt in range(MAX_RETRIES + 1):
        remaining = max(deadline - time.monotonic(), 0.001)
        try:
            text, p_tok, o_tok = once(system, user, max_tokens, model, temperature,
                                      schema, remaining)
            break
        except _Transient as t:
            delay = t.delay if t.delay is not None else 2.0 * (2 ** attempt)
            left = deadline - time.monotonic()
            if attempt == MAX_RETRIES or delay + min_attempt > left:
                raise t.error from None
            time.sleep(delay)

    text = text.strip()
    if not text:
        raise ProviderBadOutput(f"{name} returned no text")
    return text, {"model": model, "provider": name,
                  "prompt_tokens": p_tok, "output_tokens": o_tok}


def generate(system: str, user: str, max_tokens: int = 1024,
             model: str | None = None, temperature: float = 0.2) -> str:
    """Plain text generation."""
    return generate_with_meta(system, user, max_tokens, model, temperature)[0]


def generate_structured(system: str, user: str, schema: type[BaseModel],
                        max_tokens: int = 512, model: str | None = None,
                        temperature: float = 0.0) -> BaseModel:
    """Schema-constrained generation; returns a validated pydantic instance."""
    model = model or (config.JUDGE_MODEL if provider() == "gemini" else None)
    text, _ = generate_with_meta(system, user, max_tokens, model, temperature, schema)
    try:
        return schema.model_validate_json(text)
    except ValidationError:
        raise ProviderBadOutput("model output did not match the schema") from None


def has_key() -> bool:
    """True when the configured provider can be called."""
    if provider() == "ollama":
        return True
    return provider() == "gemini" and bool(config.GEMINI_API_KEY)


if __name__ == "__main__":
    print("Provider:", provider())
    print(generate("You are terse.", "Say 'hello' and nothing else.", max_tokens=50))
