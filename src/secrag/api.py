"""HTTP service: cited answers over the indexed 10-K filings.

    uvicorn secrag.api:app --app-dir src --no-proxy-headers --port 8123

`/` serves the single-page UI, `/api/query` answers, `/api/corpus` lists what is
indexed, `/health` is liveness and `/ready` says whether queries can be served.
The index loads in a background thread, so the process is live at once.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import threading
import time
import uuid
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from typing import Literal, get_args

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException

from . import answering, config, factstore, llm, obs, retrieve, store

MAX_BODY_BYTES = 8 * 1024
FRONTEND_DIR = config.ROOT / "frontend"
DEFAULT_PRESET = "units"
# Selectable per request, if the server's index can run it.
Method = Literal["units", "dense_filter", "hybrid_filter", "bm25_filter", "hybrid_filter_rerank"]
PUBLIC_METHODS = get_args(Method)


# --- schemas ---

class QueryRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)
    ticker: str | None = Field(None, pattern=r"^[A-Za-z.]{1,6}$", description="e.g. AAPL")
    top_k: int = Field(config.TOP_K, ge=1, le=10)
    method: Method | None = Field(None, description="Retrieval preset; default is the server's")


class SourceView(answering.SourceOut):
    ticker: str = ""
    company: str = ""
    fiscal_year: int | None = None
    section: str = ""
    filing_date: str = ""
    url: str = ""


class QueryResponse(answering.AnswerResult):
    question: str
    sources: list[SourceView] = Field(default_factory=list)


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorBody
    sources: list[SourceView] | None = None


def _views(sources: list[answering.SourceOut]) -> list[SourceView]:
    flat = ("ticker", "company", "fiscal_year", "section", "filing_date", "url")
    return [SourceView(**s.model_dump(),
                       **{k: s.metadata[k] for k in flat if s.metadata.get(k) is not None})
            for s in sources]


# --- errors ---

class Busy(llm.ProviderError):
    pass


# class -> (status, code, public message, Retry-After seconds)
_PROVIDER_ERRORS = {
    Busy: (503, "busy", "The model is busy. Try again shortly.", 10),
    llm.ProviderRateLimited: (429, "provider_rate_limited",
                              "The model provider's rate limit was reached.", 60),
    llm.ProviderTimeout: (504, "provider_timeout", "The model did not answer in time.", None),
    llm.ProviderBadOutput: (502, "provider_bad_output",
                            "The model returned an unusable reply.", None),
    llm.ProviderUnavailable: (503, "provider_unavailable", "The model is unavailable.", None),
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, retry_after: int | None = None,
                 sources: list | None = None):
        super().__init__(code)
        self.status, self.code, self.message = status, code, message
        self.retry_after, self.sources = retry_after, sources


def _error_response(request_id: str, error: ApiError) -> JSONResponse:
    body: dict = {"error": {"code": error.code, "message": error.message,
                            "request_id": request_id}}
    if error.sources is not None:
        body["sources"] = [s.model_dump() for s in error.sources]
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after else None
    return JSONResponse(body, status_code=error.status, headers=headers)


# --- rate limit ---

class RateLimiter:
    """Sliding one-minute window per client, holding at most `max_clients`."""

    def __init__(self, per_minute: int, max_clients: int = 10_000, clock=time.monotonic):
        self.per_minute, self.max_clients, self.clock = per_minute, max_clients, clock
        self.hits: OrderedDict[str, deque] = OrderedDict()
        self.lock = threading.Lock()

    def retry_after(self, client: str) -> int | None:
        """None if the request is allowed (and counted), else seconds to wait."""
        if self.per_minute <= 0:
            return None
        with self.lock:
            now = self.clock()
            seen = self.hits.setdefault(client, deque())
            self.hits.move_to_end(client)
            while len(self.hits) > self.max_clients:
                self.hits.popitem(last=False)
            while seen and now - seen[0] >= 60:
                seen.popleft()
            if len(seen) >= self.per_minute:
                return max(1, math.ceil(60 - (now - seen[0])))
            seen.append(now)
            return None


# --- index loading ---

def _preset() -> str:
    return os.getenv("RETRIEVAL_PRESET") or DEFAULT_PRESET


def _load_retriever(preset: str):
    cfg = retrieve.PRESETS[preset]
    fixtures = os.getenv("SECRAG_FIXTURES") == "1"
    retriever = retrieve.Retriever(cfg, index=store.load(cfg.variant, fixtures))
    # The models load on first use; do it now so that "ready" means usable.
    retriever.search("warm up", None, 1)
    return retriever


def _load_facts():
    return factstore.load(os.getenv("SECRAG_FIXTURES") == "1")


class State:
    def __init__(self, preset: str, loader, facts_loader):
        self.preset, self.loader, self.facts_loader = preset, loader, facts_loader
        self.retriever = self.facts = None
        self.problem = "index is still loading"
        self.others: dict = {}
        self.lock = threading.Lock()

    def load(self) -> None:
        if self.preset not in retrieve.PRESETS:
            self.problem = f"unknown RETRIEVAL_PRESET {self.preset!r}"
            return
        try:
            self.facts = self.facts_loader() if self.facts_loader else None
        except (store.IndexMissing, store.IndexStale) as error:
            self.problem = "fact store is missing or stale; run python -m secrag.factstore build"
            obs.emit("fact_store_load_failed", **obs.where(error))
            return
        try:
            self.retriever = self.loader(self.preset)
            self.problem = None
        except (store.IndexMissing, store.IndexStale) as error:
            kind = "missing" if isinstance(error, store.IndexMissing) else "stale"
            variant = retrieve.PRESETS[self.preset].variant
            self.problem = (f"index is {kind}; run python -m secrag.store build "
                            f"--variant {variant}")
            obs.emit("index_load_failed", **obs.where(error))
        except Exception as error:  # noqa: BLE001 - reported through /ready
            self.problem = "index or retrieval model failed to load"
            obs.emit("index_load_failed", **obs.where(error))

    def can_run(self, method: str) -> bool:
        index = getattr(self.retriever, "index", None)
        return method == self.preset or index is not None and retrieve.PRESETS[method].variant in (
            index.variant, *store.ALSO_SERVES.get(index.variant, ()))

    def methods(self) -> list[str]:
        return [m for m in PUBLIC_METHODS if self.can_run(m)]

    def for_method(self, method: str | None):
        if self.retriever is None:
            raise ApiError(503, "index_not_ready", "The search index is not ready.", 10)
        if method is None or method == self.preset:
            return self.retriever
        if not self.can_run(method):
            raise ApiError(422, "invalid_request", "That method is not available on this server.")
        with self.lock:
            if method not in self.others:
                self.others[method] = retrieve.Retriever(method, index=self.retriever.index)
            return self.others[method]


def _manifest_problem(retriever) -> str | None:
    """The corpus manifest changed after the index was loaded."""
    index = getattr(retriever, "index", None)
    if index is None:
        return None
    path = store.manifest_path(index.path.parent.name == "fixtures")
    try:
        current = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "corpus manifest is missing"
    if current != retriever.describe()["corpus_manifest_sha"]:
        return "index does not match the corpus manifest"
    return None


def _provider_problem() -> str | None:
    name = llm.provider()
    if name == "none":
        return None  # offline: passages are returned without generated prose
    if name not in ("gemini", "ollama"):
        return "unknown LLM_PROVIDER"
    return None if llm.has_key() else "LLM provider is not configured"


def _model_name() -> str | None:
    return {"gemini": config.ANSWER_MODEL, "ollama": config.OLLAMA_MODEL}.get(llm.provider())


# --- middleware ---

_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")


def _inline_hashes(tag: str) -> str:
    """CSP hashes for the inline blocks of the UI page, if it has any."""
    page = FRONTEND_DIR / "index.html"
    if not page.exists():
        return ""
    blocks = re.findall(rf"<{tag}>(.*?)</{tag}>", page.read_text(encoding="utf-8"), re.S)
    return "".join(
        f" 'sha256-{base64.b64encode(hashlib.sha256(b.encode()).digest()).decode()}'"
        for b in blocks)


def _csp() -> str:
    return ("default-src 'self'; "
            f"script-src 'self'{_inline_hashes('script')}; "
            f"style-src 'self'{_inline_hashes('style')}; "
            "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


# FastAPI's interactive docs load from a CDN and use an inline script.
_DOCS_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
             "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
             "img-src 'self' data: https://fastapi.tiangolo.com; frame-ancestors 'none'")


class Gateway:
    """Request id, body limit, security headers, catch-all 500 and the request log."""

    def __init__(self, app):
        self.app = app
        self.csp = _csp()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = time.perf_counter()
        headers = Headers(scope=scope)
        given = headers.get("x-request-id", "")
        request_id = given if _REQUEST_ID.fullmatch(given) else uuid.uuid4().hex
        record: dict = {}
        state = scope.setdefault("state", {})
        state["request_id"], state["log"] = request_id, record
        path = scope["path"]
        status = 500
        sent = False

        async def send_with_headers(message):
            nonlocal status, sent
            if message["type"] == "http.response.start":
                status, sent = message["status"], True
                out = MutableHeaders(scope=message)
                out["X-Request-ID"] = request_id
                out["X-Content-Type-Options"] = "nosniff"
                out["X-Frame-Options"] = "DENY"
                out["Referrer-Policy"] = "no-referrer"
                out["Content-Security-Policy"] = (
                    _DOCS_CSP if path in ("/docs", "/redoc") else self.csp)
                if path.startswith("/api/"):
                    out["Cache-Control"] = "no-store"
            await send(message)

        try:
            body = await self._read(headers, receive)
            if body is None:
                record["reason"] = "body_too_large"
                error = ApiError(413, "body_too_large", "The request body is too large.")
                await _error_response(request_id, error)(scope, receive, send_with_headers)
                return
            delivered = False

            async def replay():
                nonlocal delivered
                if delivered:
                    return await receive()
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}

            await self.app(scope, replay, send_with_headers)
        except Exception as error:  # noqa: BLE001 - nothing internal reaches the client
            record.update(obs.where(error), reason="internal")
            if sent:
                raise
            failure = ApiError(500, "internal", "Something went wrong.")
            await _error_response(request_id, failure)(scope, receive, send_with_headers)
        finally:
            record["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
            obs.emit("request", request_id=request_id, method=scope["method"], path=path,
                     status=status, **record)

    @staticmethod
    async def _read(headers, receive) -> bytes | None:
        """The request body, or None once it passes the limit."""
        declared = headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            return None
        body = b""
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return body
            body += message.get("body", b"")
            if len(body) > MAX_BODY_BYTES:
                return None
            if not message.get("more_body"):
                return body


# --- app ---

def create_app(*, loader=_load_retriever, facts_loader=None, generator=None, preset: str | None = None,
               rate_per_minute: int | None = None, concurrency: int | None = None,
               busy_wait_s: float | None = None) -> FastAPI:
    """`loader(preset)` returns a retriever; `generator` replaces the model in tests.
    Tagged facts are loaded with the real index, or by `facts_loader`."""
    if facts_loader is None and loader is _load_retriever:
        facts_loader = _load_facts
    state = State(preset or _preset(), loader, facts_loader)
    limiter = RateLimiter(rate_per_minute if rate_per_minute is not None
                          else int(os.getenv("RATE_LIMIT_PER_MIN", "20")))
    slots = threading.BoundedSemaphore(
        concurrency or int(os.getenv("GENERATION_CONCURRENCY", "1")))
    wait_s = busy_wait_s if busy_wait_s is not None \
        else float(os.getenv("GENERATION_WAIT_S", "30"))

    def in_slot(call):
        def guarded(system, user, schema):
            if not slots.acquire(timeout=wait_s):
                raise Busy("no generation slot free")
            try:
                return call(system, user, schema)
            finally:
                slots.release()
        return guarded

    guarded = in_slot(generator or answering._default_generator)
    chooser = in_slot(generator or answering._default_chooser)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.loading = threading.Thread(target=state.load, daemon=True)
        app.state.loading.start()
        yield

    app = FastAPI(title="secrag", description="Cited answers over SEC 10-K filings",
                  lifespan=lifespan)
    app.state.service = state
    app.add_middleware(Gateway)

    def fail(request: Request, error: ApiError) -> JSONResponse:
        request.state.log["reason"] = error.code
        return _error_response(request.state.request_id, error)

    @app.exception_handler(ApiError)
    async def api_error(request: Request, error: ApiError):
        return fail(request, error)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError):
        # name the fields, never echo the values
        fields = sorted({str(e["loc"][-1]) for e in error.errors()})
        return fail(request, ApiError(422, "invalid_request",
                                      f"Invalid request: {', '.join(fields)}."))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(error.status_code, "http_error")
        if error.status_code == 400:
            code = "invalid_request"
        return fail(request, ApiError(error.status_code, code, str(error.detail)))

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/ready")
    def ready() -> JSONResponse:
        reasons = [r for r in (
            state.problem,
            state.retriever and _manifest_problem(state.retriever),
            _provider_problem(),
        ) if r]
        return JSONResponse({"ready": not reasons, "reasons": reasons},
                            status_code=503 if reasons else 200)

    @app.get("/api/corpus")
    def corpus() -> dict:
        description = state.retriever.describe() if state.retriever else {}
        filings = description.get("filings")
        if filings is None:
            try:
                filings = store.read_manifest(
                    store.manifest_path(os.getenv("SECRAG_FIXTURES") == "1"))
            except (OSError, ValueError):
                raise ApiError(503, "index_not_ready", "The corpus is not available.", 10)
        companies: dict[str, dict] = {}
        for f in sorted(filings, key=lambda f: (f["ticker"], f["fiscal_year"])):
            entry = companies.setdefault(f["ticker"], {
                "ticker": f["ticker"], "company": f["company"], "sector": f.get("sector"),
                "fiscal_years": [], "filings": []})
            entry["fiscal_years"].append(f["fiscal_year"])
            entry["filings"].append({k: f.get(k) for k in (
                "filing_id", "fiscal_year", "period_end", "filing_date", "form", "url")})
        dates = {name: max((f[key] for f in filings if f.get(key)), default=None)
                 for name, key in (("latest_filing", "filing_date"), ("downloaded", "retrieved"))}
        return {
            "updated": dates,
            "companies": list(companies.values()),
            "counts": {"companies": len(companies), "filings": len(filings),
                       "chunks": description.get("chunks")},
            "retrieval": {k: v for k, v in description.items() if k != "filings"} or None,
            "methods": state.methods(),
            "provider": llm.provider(),
            "model": _model_name(),
            "mode": "extractive" if llm.provider() == "none" else "generated",
        }

    errors = {code: {"model": ErrorResponse} for code in (413, 422, 429, 500, 502, 503, 504)}

    @app.post("/api/query", response_model=QueryResponse, responses=errors)
    def query(body: QueryRequest, request: Request) -> QueryResponse:
        log = request.state.log
        log["question_length"] = len(body.question)
        if obs.log_questions():
            log["question"] = body.question
        client = request.client.host if request.client else "unknown"
        # a client can send its own header line ahead of the proxy's
        forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
        if forwarded and os.getenv("TRUST_PROXY") == "1":
            client = forwarded.split(",")[-1].strip()  # the hop our proxy appended
        wait = limiter.retry_after(client)
        if wait:
            raise ApiError(429, "rate_limited", "Too many requests.", wait)

        retriever = state.for_method(body.method)
        log["preset"] = body.method or state.preset
        offline = generator is None and llm.provider() == "none"
        try:
            result = answering.answer(
                body.question, retriever, k=body.top_k,
                forced_ticker=body.ticker.upper() if body.ticker else None,
                generator=None if offline else guarded,
                facts=state.facts, chooser=None if offline else chooser)
        except llm.ProviderError as error:
            status, code, message, retry = next(
                v for kind, v in _PROVIDER_ERRORS.items() if isinstance(error, kind)) \
                if isinstance(error, tuple(_PROVIDER_ERRORS)) \
                else _PROVIDER_ERRORS[llm.ProviderUnavailable]
            partial = getattr(error, "partial", None)
            if partial is not None:
                log.update(latency_ms=partial.latency_ms, sources=len(partial.sources))
            raise ApiError(status, code, message, retry,
                           _views(partial.sources) if partial else None) from None

        result.request_id = request.state.request_id
        log.update(reason=result.reason, latency_ms=result.latency_ms,
                   model=(result.model or {}).get("model"), sources=len(result.sources),
                   rejected_claims=len(result.rejected_claims), answer_status=result.status,
                   verification=result.verification)
        data = result.model_dump()
        data["sources"] = _views(result.sources)
        return QueryResponse(question=body.question, **data)

    if (FRONTEND_DIR / "static").is_dir():
        app.mount("/static", StaticFiles(directory=FRONTEND_DIR / "static"), name="static")

    @app.get("/", include_in_schema=False)
    def index_page() -> FileResponse:
        page = FRONTEND_DIR / "index.html"
        if not page.exists():
            raise HTTPException(status_code=404, detail="frontend not found")
        return FileResponse(page)

    return app


app = create_app()
