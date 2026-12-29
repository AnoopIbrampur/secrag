"""Answer benchmark questions with the original, the previous or the current system.

    python -m eval.bench.run_answers --system baseline|previous|final --split dev [--preset NAME]
        [--limit N] [--ids ...] [--out-dir DIR] [--retry-errors]

`previous` is the system as shipped before round 3: the same answer pipeline on the
`dense_filter` search. All systems use the same local model at temperature 0 and seed 0 with k=5, and
each question is retrieved once. One JSON line per question is appended to
answers_{split}_{system}.jsonl; a rerun skips the ids already there and refuses
to mix runs made under different settings. No answer is scored here.

Note: llm.py does not report why generation stopped, so a reply that reaches the
output limit is only flagged (`hit_output_limit`), not detected for certain.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from eval.bench import metrics, run_retrieval  # noqa: E402
from secrag import answering, config, llm, retrieve, store  # noqa: E402
from secrag import scope as scope_mod  # noqa: E402

K = 5
DEPTH = 20
PRESET_OF = {"baseline": "baseline", "previous": "dense_filter", "final": "units"}
BASELINE_MAX_TOKENS = 1024
MUST_MATCH = ("system", "split", "benchmark_sha256", "corpus_sha", "preset", "code_sha",
              "provider", "model", "k", "num_ctx", "prompt_sha")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def read_run(path: Path) -> tuple[dict | None, dict[str, dict]]:
    """(header, record by id). A later line for an id replaces an earlier one."""
    header, records = None, {}
    if not path.exists():
        return header, records
    lines = path.read_text(encoding="utf-8").split("\n")
    for number, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            if number == len(lines) - 1:  # torn by an interrupted write
                continue
            raise
        if "header" in data:
            header = data["header"]
        else:
            records[data["id"]] = data
    return header, records


def _drop_torn_line(path: Path) -> None:
    data = path.read_bytes()
    if data and not data.endswith(b"\n"):
        path.write_bytes(data[: data.rfind(b"\n") + 1])


def check_prompt(system: str, user: str, max_tokens: int) -> None:
    """Ollama drops the start of an over-long prompt silently, so refuse first.
    Two characters per token is a low bound for filing text."""
    needed = (len(system) + len(user)) // 2 + max_tokens
    if needed > config.OLLAMA_NUM_CTX:
        raise ValueError(f"prompt may need {needed} tokens; num_ctx is {config.OLLAMA_NUM_CTX}")


def _source(n: int, hit) -> dict:
    return {"n": n, "id": hit.id, "filing_id": hit.metadata.get("filing_id"),
            "sha": sha(hit.text)}


class Once:
    """Retrieves once per question, and once more, deeper, for the retrieval metrics."""

    def __init__(self, retriever):
        self.retriever = retriever
        self.hits: list | None = None  # deep ranking, for the metrics only
        self.passages: list = []  # what the model is given
        self.ms = 0.0

    def describe(self) -> dict:
        return self.retriever.describe()

    def search(self, question, scope, k):
        if self.hits is None:
            started = time.perf_counter()
            self.passages = self.retriever.search(question, scope, k)
            self.ms = (time.perf_counter() - started) * 1000
            self.hits = self.retriever.search(question, scope, max(k, DEPTH))
        return self.passages


def run_baseline(question: str, once: Once, record: dict) -> None:
    from secrag import rag

    started = time.perf_counter()
    hits = once.search(question, None, K)
    record["latency_ms"] = {"retrieval_ms": round(once.ms, 1)}
    context, _ = rag._format_context(
        [{"text": h.text, "metadata": h.metadata, "score": h.score} for h in hits])
    record["sources"] = [_source(n, h) for n, h in enumerate(hits, 1)]
    user = f"Sources:\n\n{context}\n\nQuestion: {question}"
    check_prompt(rag._SYSTEM, user, BASELINE_MAX_TOKENS)
    before = time.perf_counter()
    text, meta = llm.generate_with_meta(rag._SYSTEM, user, max_tokens=BASELINE_MAX_TOKENS,
                                        temperature=0.0)
    now = time.perf_counter()
    record["latency_ms"].update(generation_ms=round((now - before) * 1000, 1),
                                total_ms=round((now - started) * 1000, 1))
    record.update(status="answered", answer=text)
    record["calls"].append({**meta, "max_tokens": BASELINE_MAX_TOKENS})


def run_final(question: str, once: Once, record: dict) -> None:
    def generator(system, user, schema):
        check_prompt(system, user, answering._MAX_OUTPUT_TOKENS)
        text, meta = answering._default_generator(system, user, schema)
        record["calls"].append({**meta, "max_tokens": answering._MAX_OUTPUT_TOKENS, "raw": text})
        return text, meta

    def keep(result) -> None:
        record.update(
            status=result.status, reason=result.reason, answer=result.answer,
            claims=[c.model_dump() for c in result.claims],
            rejected_claims=[c.model_dump() for c in result.rejected_claims],
            assumptions=result.assumptions, latency_ms=result.latency_ms,
            sources=[{"n": s.n, "id": s.id, "filing_id": s.metadata.get("filing_id"),
                      "sha": sha(s.text)} for s in result.sources])

    try:
        keep(answering.answer(question, once, k=K, generator=generator))
    except llm.ProviderError as error:
        partial = getattr(error, "partial", None)
        if partial is not None:
            keep(partial)
            record.update(status=None, reason=None)
        raise


def answer_row(row: dict, system: str, retriever, corpus) -> dict:
    once = Once(retriever)
    record = {"id": row["id"], "question": row["question"], "system": system, "status": None,
              "reason": None, "answer": "", "claims": [], "rejected_claims": [],
              "assumptions": [], "sources": [], "latency_ms": {}, "calls": [], "error": None}
    try:
        (run_baseline if system == "baseline" else run_final)(row["question"], once, record)
    except Exception as error:  # noqa: BLE001 - recorded, never dropped
        record["error"] = {"type": type(error).__name__, "message": str(error)[:300]}

    for call in record["calls"]:
        call["hit_output_limit"] = (call.get("output_tokens") or 0) >= call["max_tokens"]
    record["tokens"] = {
        key: sum(c.get(key) or 0 for c in record["calls"])
        for key in ("prompt_tokens", "output_tokens")}

    record["retrieved"] = [h.id for h in once.hits or []]
    record["retrieval_metrics"] = None
    if row.get("expected") == "answered" and row.get("evidence"):
        record["retrieval_metrics"] = (
            metrics.failed(row["evidence"], K) if once.hits is None
            else {**metrics.evaluate(row["evidence"], once.hits, corpus, K),
                  **metrics.sent(row["evidence"], once.passages, corpus)})
    return record


def header_for(system: str, split: str, bench_sha: str, preset: str, retriever) -> dict:
    if system == "baseline":
        from secrag import rag

        prompt = rag._SYSTEM
    else:
        prompt = answering._SYSTEM
    meta = retriever.index.meta
    return {
        "system": system, "split": split, "benchmark_sha256": bench_sha,
        "corpus_sha": meta["corpus_manifest_sha"], "preset": preset,
        "variant": retriever.index.variant, "code_sha": meta.get("code_sha"),
        "provider": llm.provider(), "model": config.OLLAMA_MODEL, "k": K, "temperature": 0.0,
        "seed": 0, "num_ctx": config.OLLAMA_NUM_CTX, "prompt_sha": sha(prompt),
        "git_commit": run_retrieval._git_commit(), "date": time.strftime("%Y-%m-%d"),
    }


def run(rows: list[dict], system: str, retriever, header: dict, path: Path,
        retry_errors: bool = False, log=print) -> int:
    """Answer the rows not yet in `path`; returns how many were run."""
    previous, done = read_run(path)
    if previous is not None:
        differs = [k for k in MUST_MATCH if previous.get(k) != header.get(k)]
        if differs:
            raise SystemExit(f"refusing to resume {path}: {', '.join(differs)} changed")
        _drop_torn_line(path)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"header": header}) + "\n", encoding="utf-8")

    todo = [r for r in rows
            if r["id"] not in done or (retry_errors and done[r["id"]]["error"])]
    index = retriever.index
    corpus = metrics.Corpus(index.texts, index.metadata)
    for row in todo:
        record = answer_row(row, system, retriever, corpus)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")
        latency = record["latency_ms"]
        outcome = record["error"]["type"] if record["error"] else record["status"]
        log(f"{row['id']}: {outcome} total={latency.get('total_ms')}ms "
            f"generation={latency.get('generation_ms')}ms tokens={record['tokens']}")
    return len(todo)


def warm_up(retriever) -> None:
    """Load the embedder and the model so that timings exclude loading."""
    retriever.search("warm up", None, 1)
    try:
        llm.generate_with_meta("Reply with ok.", "ok", max_tokens=4, temperature=0.0)
    except llm.ProviderError as error:
        print(f"warm-up failed: {type(error).__name__}: {error}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="run_answers")
    parser.add_argument("--system", choices=list(PRESET_OF), required=True)
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--preset", help="retrieval preset for `final`, default "
                                         f"{PRESET_OF['final']}")
    parser.add_argument("--types", nargs="+", help="only these question types")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--ids", nargs="+")
    parser.add_argument("--bench", choices=run_retrieval.BENCHES, default="v1")
    parser.add_argument("--out-dir", type=Path, help="default: the results folder of --bench")
    parser.add_argument("--retry-errors", action="store_true")
    parser.add_argument("--unlock-test", action="store_true")
    args = parser.parse_args(argv)
    preset = PRESET_OF[args.system]
    if args.preset and args.system == "final":
        preset = args.preset
    if preset not in retrieve.PRESETS:
        parser.error(f"unknown preset {preset!r}")

    config.LLM_PROVIDER = "ollama"
    if not os.getenv("LLM_TIMEOUT_S"):
        config.LLM_TIMEOUT_S = 120.0

    bench_dir, results_dir = run_retrieval.places(args.bench)
    out_dir = args.out_dir or results_dir
    rows, bench_sha = run_retrieval.read_benchmark(
        args.split, args.unlock_test, bench_dir, results_dir,
        note=f"answers system={args.system} preset={preset} ids={args.ids} limit={args.limit}")
    if args.ids:
        missing = set(args.ids) - {r["id"] for r in rows}
        if missing:
            parser.error(f"unknown ids {sorted(missing)}")
        rows = [r for r in rows if r["id"] in set(args.ids)]
    if args.types:
        rows = [r for r in rows if r["type"] in args.types]
    rows = rows[: args.limit]

    retriever = retrieve.Retriever(preset)
    header = header_for(args.system, args.split, bench_sha, preset, retriever)
    warm_up(retriever)
    path = out_dir / f"answers_{args.split}_{args.system}.jsonl"
    count = run(rows, args.system, retriever, header, path, args.retry_errors)
    print(f"ran {count} of {len(rows)} questions -> {path}")


if __name__ == "__main__":
    main()
