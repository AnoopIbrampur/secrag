"""Ask one system every question once and keep everything it said.

    PYTHONPATH=<checkout>/src python <this repo>/eval/heldout/run.py --system passages|tags|facts \\
        --questions FILE --out FILE

`passages` must be run with the baseline checkout on the path, `tags` and `facts` with this one. The header
records which code answered. Questions are the only input: gold answers live in another file that this script
never opens. A rerun continues where it stopped and refuses to mix settings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

import secrag
from secrag import answering, config, llm

K = 5


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _commit(folder: Path) -> str:
    def git(*args):
        return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True).stdout.strip()

    return git("rev-parse", "HEAD") + ("+changes" if git("status", "--porcelain", "--untracked-files=no", "--", "src") else "")


def passages_or_facts(system: str):
    from secrag import retrieve

    retriever = retrieve.Retriever("units")
    more = {}
    if system == "facts":
        from secrag import factstore

        more["facts"] = factstore.load()

    def ask(question: str) -> dict:
        calls: list[dict] = []

        def recorded(call):
            def inner(prompt, user, schema):
                text, meta = call(prompt, user, schema)
                calls.append({**meta, "raw": text})
                return text, meta
            return inner

        extra = dict(more)
        if system == "facts":
            extra["chooser"] = recorded(answering._default_chooser)
        try:
            out = answering.answer(question, retriever, k=K, generator=recorded(answering._default_generator), **extra)
        except llm.ProviderError as error:
            return {"error": type(error).__name__, "calls": calls}
        data = out.model_dump(mode="json")
        data["sources"] = [{"n": s.n, "id": s.id, "filing_id": s.metadata.get("filing_id"), "sha256": _sha(s.text.encode())} for s in out.sources]
        return {**data, "error": None, "calls": calls}

    return ask


def tags():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from eval.heldout import tag_lookup
    from secrag import factstore

    store = factstore.load()
    manifest = json.loads(config.MANIFEST_PATH.read_text(encoding="utf-8"))

    def ask(question: str) -> dict:
        started = time.perf_counter()
        out = tag_lookup.answer(question, store, manifest)
        return {**out, "error": None, "calls": [], "latency_ms": {"total_ms": round((time.perf_counter() - started) * 1000, 1)}}

    return ask


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--system", choices=["passages", "tags", "facts"], required=True)
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    checkout = Path(secrag.__file__).resolve().parents[2]
    questions = [json.loads(line) for line in args.questions.read_text(encoding="utf-8").splitlines()]
    assert all(set(q) == {"id", "question"} for q in questions), "the question file must hold nothing but ids and questions"
    header = {"system": args.system, "commit": _commit(checkout), "questions_sha256": _sha(args.questions.read_bytes()),
              "manifest_sha256": _sha(config.MANIFEST_PATH.read_bytes()), "provider": llm.provider(), "model": config.OLLAMA_MODEL,
              "k": K, "temperature": 0.0, "seed": 0, "num_ctx": config.OLLAMA_NUM_CTX}
    done: set[str] = set()
    if args.out.exists():
        lines = [json.loads(x) for x in args.out.read_text(encoding="utf-8").splitlines()]
        assert lines[0]["header"] == header, "the file was written under other settings"
        done = {x["id"] for x in lines[1:]}
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"header": header}) + "\n", encoding="utf-8")
    ask = tags() if args.system == "tags" else passages_or_facts(args.system)
    with args.out.open("a", encoding="utf-8") as out:
        for i, q in enumerate(questions):
            if q["id"] not in done:
                out.write(json.dumps({"id": q["id"], "question": q["question"], **ask(q["question"])}, ensure_ascii=False) + "\n")
                out.flush()
                print(f"{i + 1}/{len(questions)} {q['id']}", flush=True)


if __name__ == "__main__":
    main()
