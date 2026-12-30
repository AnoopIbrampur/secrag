"""Export the static demo in site/ (GitHub Pages: no server, no key).

    python -m secrag.site                 # needs the v2u index and the recorded answer run

Writes
    examples.json   curated answers copied from a recorded evaluation run, with the exact
                    passages that run saw (checked against the hashes it recorded)
    results.json    a few baseline and final numbers from eval/results/
    chunks.json, vectors.bin, meta.json
                    the latest filing of six companies, for search in the browser
    units-*.bin     one file per company: a vector for every row and sentence, fetched only
                    when that company is searched
    live.json, facts.bin
                    the code and the tagged facts behind verified answers. The page runs them
                    in the visitor's browser, so nothing is sent to a server
    contrast.json   one recorded wrong answer beside the verified answer to the same question

The output depends only on its inputs, so running it twice gives identical bytes.
Answer text is copied from the run, never written here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

import numpy as np

from . import config, factstore, scope, store, verified

SITE_DIR = config.ROOT / "site"
RESULTS_DIR = config.ROOT / "eval" / "results"
RUN_PATH = RESULTS_DIR / "round3" / "answers_dev_final.jsonl"  # the current system on development questions
ALIASES_PATH = config.ROOT / "corpus" / "aliases.json"

TICKERS = ("AAPL", "AMZN", "JPM", "MSFT", "NVDA", "XOM")
VARIANT = "v2u"
SHIPPED_PRESET = "units"
V1_FINAL_PRESET = "dense_filter"  # what v1's locked test compared with the original
MAX_SITE_BYTES = 20_000_000
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
KINDS = ("answer", "refusal", "failure")
GENERATED = ("chunks.json", "vectors.bin", "meta.json", "examples.json", "results.json", "live.json", "facts.bin", "contrast.json")
# What the browser needs to answer from tagged facts. `verified` imports nothing else.
LIVE_CODE = ("__init__", "paths", "words", "scope", "fit", "factstore", "resolve", "compute", "offer", "verified")
LIVE_DATA = ("concepts.json", "aliases.json", "known_companies.json")
_LIVE_FILING = ("filing_id", "ticker", "company", "fiscal_year", "period_end", "filing_date", "url")
_FILING_FIELDS = ("ticker", "company", "fiscal_year", "filing_date", "form", "url")


class ExportError(RuntimeError):
    """The inputs disagree; nothing should be published from them."""


def quantize(vectors: np.ndarray) -> tuple[np.ndarray, float]:
    scale = float(np.abs(vectors).max()) or 1.0
    return np.round(vectors * (127.0 / scale)).astype(np.int8), scale


def _dumps(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode("utf-8")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ------------------------------------------------------------------ recorded runs


def read_run(path: Path) -> tuple[dict, dict[str, dict]]:
    """(header, record by id). A later line for an id replaces an earlier one, and a
    last line cut off by a run still in progress is ignored."""
    header, records = None, {}
    lines = Path(path).read_text(encoding="utf-8").split("\n")
    for number, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            if number == len(lines) - 1:
                continue
            raise
        if "header" in data:
            header = data["header"]
        else:
            records[data["id"]] = data
    if header is None:
        raise ExportError(f"{Path(path).name} has no run header")
    return header, records


def _run_date(header: dict) -> str:
    if not header.get("date"):
        raise ExportError("the run header has no date; answer the questions again")
    return str(header["date"])[:10]


def _score_rows(run_path: Path) -> dict[str, dict]:
    path = run_path.with_name(run_path.stem + ".score.json")
    return {r["id"]: r for r in _json(path).get("rows", [])} if path.exists() else {}


def _check_kind(item: dict, record: dict, score: dict | None) -> None:
    ident, kind = item["id"], item["kind"]
    if kind not in KINDS:
        raise ExportError(f"{ident}: unknown kind {kind!r}")
    if record.get("error"):
        raise ExportError(f"{ident}: the run recorded an error for this question")
    correct = None if score is None else score.get("correct")
    if kind == "answer" and (record["status"] != "answered" or correct is False):
        raise ExportError(f"{ident}: listed as an answer but it is not a correct answer")
    if kind == "refusal" and (record["status"] == "answered" or correct is False):
        raise ExportError(f"{ident}: listed as a refusal but it is not a correct refusal")
    if kind == "failure" and not item.get("note"):
        raise ExportError(f"{ident}: a failure needs a note saying what went wrong")


def export_examples(run_path: Path, config_path: Path, index, split: str = "dev") -> dict:
    header, records = read_run(run_path)
    if header.get("system") != "final" or header.get("split") != split:
        raise ExportError(f"expected a final run on the {split} split")
    if header.get("variant") != index.variant:
        raise ExportError("the run used a different index variant")
    if header.get("corpus_sha") != index.meta["corpus_manifest_sha"]:
        raise ExportError("the run used a different corpus than the index")
    rows = dict(zip(index.ids, zip(index.texts, index.metadata)))
    scores = _score_rows(run_path)
    wanted = _json(config_path)
    if len({w["id"] for w in wanted}) != len(wanted):
        raise ExportError("an example id is listed twice")

    examples = []
    for item in wanted:
        record = records.get(item["id"])
        if record is None:
            raise ExportError(f"{item['id']} is not in {run_path.name}")
        _check_kind(item, record, scores.get(item["id"]))
        sources = []
        for source in record["sources"]:
            if source["id"] not in rows:
                raise ExportError(f"{item['id']}: passage {source['id']} is not in the index")
            text, meta = rows[source["id"]]
            if _sha(text) != source["sha"]:
                raise ExportError(
                    f"{item['id']}: passage {source['id']} differs from the one the run saw")
            sources.append({"n": source["n"], "id": source["id"], "text": text,
                            "section": meta.get("section", ""),
                            **{k: meta.get(k) for k in _FILING_FIELDS}})
        examples.append({
            "id": item["id"], "kind": item["kind"], "note": item.get("note"),
            "question": record["question"], "status": record["status"],
            "reason": record["reason"], "answer": record["answer"],
            "claims": [{"text": c["text"], "citations": c["citations"],
                        "notes": c.get("notes", [])} for c in record["claims"]],
            "rejected_claims": [{"text": c["text"], "reason": c["reason"]}
                                for c in record["rejected_claims"]],
            "assumptions": record["assumptions"],
            "sources": sources,
        })
    return {
        "run": {"date": _run_date(header), "model": header["model"],
                "split": split, "preset": header.get("preset")},
        "examples": examples,
    }


# ------------------------------------------------------------------ result numbers


def _number(value, n) -> dict | None:
    return None if value is None or not n else {"value": value, "n": n}


def _retrieval_numbers(results_dir: Path, split: str) -> list[dict]:
    paths = [results_dir / f"retrieval_{split}_{name}.json"
             for name in ("baseline", V1_FINAL_PRESET)]
    if not all(p.exists() for p in paths):
        return []
    base, final = (_json(p) for p in paths)
    if base["benchmark_sha256"] != final["benchmark_sha256"]:
        return []
    out = []
    for key, label, better in (
            ("complete@5", "Questions where every needed passage was in the top 5", "higher"),
            ("wrong_filing@5", "Share of top-5 passages from the wrong filing, averaged per question", "lower")):
        a, b = (_number(d["summary"].get(key), d["summary"].get("n")) for d in (base, final))
        if a and b:
            out.append({"label": label, "better": better, "baseline": a, "final": b})
    return out


def _answer_score(results_dir: Path, split: str, system: str, left_out=frozenset()) -> dict | None:
    """A finished, current score file for one system, or None. ``left_out``: ids never meant to run."""
    path = results_dir / f"answers_{split}_{system}.score.json"
    if not path.exists():
        return None
    data = _json(path)
    header = data.get("header", {})
    if header.get("system") != system or header.get("split") != split:
        raise ExportError(f"{path.name} does not describe a {system} run on {split}")
    unfinished = [i for i, why in data.get("skipped", {}).items() if why == "not run" and i not in left_out]
    if data.get("benchmark_changed_since_run") or unfinished:
        return None
    return data


def _answer_numbers(results_dir: Path, split: str) -> list[dict]:
    base = _answer_score(results_dir, split, "baseline")
    final = _answer_score(results_dir, split, "final")
    if not base or not final or base["benchmark_sha256"] != final["benchmark_sha256"]:
        return []
    no_prose = bool(base.get("headline_excludes_prose") or final.get("headline_excludes_prose"))
    wanted = (
        ("accuracy (errors count as wrong)",
         "Questions handled correctly: right answer or right refusal" + (", written-text questions left out" if no_prose else "")),
        ("abstention recall", "Questions that should be refused, and were"),
        ("false refusals (answerable)", "Answerable questions wrongly refused"),
    )
    out = []
    for key, label in wanted:
        if no_prose and key.startswith("accuracy"):
            key = "accuracy, non-prose"
        a, b = (_number(m.get("value"), m.get("n")) if m else None
                for m in (d["metrics"].get(key) for d in (base, final)))
        if a and b:
            better = "lower" if key.startswith("false") else "higher"
            out.append({"label": label, "better": better, "baseline": a, "final": b})
    return out


def _second_test(results_dir: Path) -> list[dict]:
    """The second locked test: the version published before it against the current one."""
    paths = [results_dir / f"retrieval_test_{p}.json" for p in (V1_FINAL_PRESET, SHIPPED_PRESET)]
    if not all(p.exists() for p in paths):
        return []
    found = [_json(p) for p in paths]
    prose = {q["id"] for q in found[0]["questions"] if q["type"] == "prose"}  # searched, not answered
    before, after = (_answer_score(results_dir, "test", s, prose) for s in ("previous", "final"))
    if not before or not after:
        return []
    if len({d["benchmark_sha256"] for d in (*found, before, after)}) != 1:
        return []
    pairs = [("Questions where every needed passage reached the model", "higher",
              *(_number(d["summary"]["complete_sent"], d["summary"]["n"]) for d in found))]
    for key, label, better in (
            ("accuracy, non-prose", "Questions handled correctly: right answer or right refusal", "higher"),
            ("accuracy: compare_companies", "Comparisons of two companies answered correctly", "higher"),
            ("false refusals (answerable)", "Answerable questions wrongly refused", "lower"),
            ("abstention recall", "Questions that should be refused, and were", "higher")):
        a, b = (d["metrics"][key] for d in (before, after))
        pairs.append((label, better, _number(a["value"], a["n"]), _number(b["value"], b["n"])))
    return [{"label": label, "better": better, "baseline": a, "final": b}
            for label, better, a, b in pairs if a and b]


def export_results(results_dir: Path) -> dict:
    """Numbers for one test only: the second locked test, else the first, else development."""
    second = _second_test(results_dir / "v2")
    if second:
        return {"split": "test", "bench": "v2", "metrics": second}
    for split in ("test", "dev"):
        metrics = _retrieval_numbers(results_dir, split) + _answer_numbers(results_dir, split)
        if metrics:
            break
    return {"split": split, "bench": "v1", "metrics": metrics[:5]}


# ------------------------------------------------------------------ browser search


def latest_filings(filings: list[dict], tickers) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for f in filings:
        t = f["ticker"]
        if t in tickers and (t not in latest or f["fiscal_year"] > latest[t]["fiscal_year"]):
            latest[t] = f
    missing = set(tickers) - set(latest)
    if missing:
        raise ExportError(f"no filing for {', '.join(sorted(missing))}")
    return latest


def _unit_file(index, chunks: list[int]) -> tuple[bytes, dict]:
    """Owners (uint16 position in ``chunks``), padded to 4 bytes, then int8 vectors."""
    parts = index.units
    place = {chunk: i for i, chunk in enumerate(chunks)}
    rows = np.flatnonzero(np.isin(parts.owner, chunks))
    if len(chunks) > 65535:
        raise ExportError("too many passages in one filing for the unit file")
    owners = np.array([place[o] for o in parts.owner[rows].tolist()], dtype="<u2").tobytes()
    vectors, scale = quantize(parts.vectors[parts.text[rows]].astype(np.float32))
    owners += b"\0" * (-len(owners) % 4)
    return owners + vectors.tobytes(), {"units": len(rows), "unit_scale": scale}


def export_search(index, filings: list[dict], tickers) -> dict[str, bytes]:
    latest = latest_filings(filings, tickers)
    wanted = {f["filing_id"] for f in latest.values()}
    keep = sorted((i for i, m in enumerate(index.metadata) if m["filing_id"] in wanted),
                  key=lambda i: index.ids[i])
    vectors = np.asarray(index.vectors[keep], dtype=np.float32)
    quantized, scale = quantize(vectors)
    chunks = [{"f": index.metadata[i]["filing_id"], "s": index.metadata[i].get("section", ""),
               "t": index.texts[i]} for i in keep]
    units, described = {}, {}
    if index.units is not None:
        for t, f in latest.items():
            own = [i for i in keep if index.metadata[i]["filing_id"] == f["filing_id"]]
            units[f"units-{t}.bin"], described[t] = _unit_file(index, own)
    aliases = _json(ALIASES_PATH) if ALIASES_PATH.exists() else {}
    retrieved = [f["retrieved"] for f in latest.values() if f.get("retrieved")]
    meta = {
        "model": index.meta["embed_model"], "dim": int(vectors.shape[1]), "count": len(chunks),
        "scale": scale, "query_instruction": QUERY_INSTRUCTION,
        "downloaded": max(retrieved) if retrieved else None,
        "filings": [{"key": f["filing_id"],
                     **{k: f.get(k) for k in _FILING_FIELDS}, **described.get(t, {}),
                     "names": aliases.get(t, {}).get("names", []),
                     "brands": aliases.get(t, {}).get("brands", [])}
                    for t, f in sorted(latest.items())],
        # companies a visitor might name that this page has no filing for
        "others": sorted(n for t, v in aliases.items() if t not in latest for n in v["names"]),
        # the server's own patterns for words the filing filter already settles
        "focus": {"filing": scope._FILING_RE.pattern, "period": scope._PERIOD_RE.pattern,
                  "dangling": scope._DANGLING_RE.pattern},
    }
    return {"chunks.json": _dumps(chunks), "vectors.bin": quantized.tobytes(),
            "meta.json": _dumps(meta), **units}


# ------------------------------------------------------------------ all of it


def export_live(facts: factstore.FactStore) -> dict[str, bytes]:
    packed = verified.pack(facts)
    here = Path(__file__).parent
    files = {f"src/secrag/{name}.py": (here / f"{name}.py").read_text(encoding="utf-8") for name in LIVE_CODE}
    files |= {f"corpus/{name}": (config.ROOT / "corpus" / name).read_text(encoding="utf-8") for name in LIVE_DATA}
    filings = sorted(facts.filings.values(), key=lambda f: f["filing_id"])
    return {"facts.bin": packed, "live.json": _dumps({
        "files": files, "facts_sha256": hashlib.sha256(packed).hexdigest(),
        "filings": [{k: f.get(k) for k in _LIVE_FILING} for f in filings],
        "updated": {"latest_filing": max(f["filing_date"] for f in filings),
                    "downloaded": max((f["retrieved"] for f in filings if f.get("retrieved")), default=None)}})}


def export_contrast(spec: dict, index, facts: factstore.FactStore) -> dict:
    """A recorded answer copied from its run, with the passages it cited, beside the verified answer."""
    path = config.ROOT / spec["run"]
    header, records = read_run(path)
    record = records[spec["id"]]
    row = {i: n for n, i in enumerate(index.ids)}
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", record["answer"])}
    passages = []
    for source in record["sources"]:
        if source["n"] in cited:
            text = index.texts[row[source["id"]]]
            if _sha(text) != source["sha"]:
                raise ExportError(f"{spec['id']}: passage {source['id']} differs from the one the run used")
            meta = index.metadata[row[source["id"]]]
            passages.append({"n": source["n"], "text": text, **{k: meta.get(k) for k in ("company", "fiscal_year", "section", "url")}})
    after = verified.ask(record["question"], facts)
    if after["verification"] != "verified":
        raise ExportError(f"{spec['id']}: no verified answer to show")
    return {"question": record["question"], "before": {"answer": record["answer"], "date": _run_date(header), "model": header.get("model"),
                                                       "run": spec["run"], "id": spec["id"], "passages": passages, "problem": spec["problem"]}, "after": after}


def export(out: Path = SITE_DIR, *, run_path: Path | None = None, index=None,
           filings: list[dict] | None = None, tickers=TICKERS, config_path: Path | None = None,
           results_dir: Path = RESULTS_DIR, split: str = "dev", facts: factstore.FactStore | None = None) -> dict:
    """Everything is built in memory first, so a failure leaves `out` untouched."""
    out = Path(out)
    run_path = Path(run_path or RUN_PATH)
    index = index or store.load(VARIANT)
    filings = filings or store.read_manifest(config.MANIFEST_PATH)
    examples = export_examples(run_path, Path(config_path or out / "examples.config.json"),
                               index, split)
    files = export_search(index, filings, tickers)
    files["examples.json"] = _dumps(examples)
    files["results.json"] = _dumps(export_results(results_dir))
    facts = facts or factstore.load()
    files |= export_live(facts)
    listed = Path(config_path or out / "examples.config.json").with_name("contrast.config.json")
    files["contrast.json"] = _dumps(export_contrast(_json(listed), index, facts) if listed.exists() else None)

    page = out / "index.html"
    total = sum(map(len, files.values())) + (page.stat().st_size if page.exists() else 0)
    if total > MAX_SITE_BYTES:
        raise ExportError(f"site would be {total:,} bytes, over {MAX_SITE_BYTES:,}")
    out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (out / name).write_bytes(data)
    return {"bytes": total, "examples": len(examples["examples"]),
            "chunks": json.loads(files["meta.json"])["count"],
            "metrics": len(json.loads(files["results.json"])["metrics"]),
            "preset": examples["run"]["preset"]}


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="secrag.site")
    parser.add_argument("--run", type=Path, help="answer run to copy examples from")
    parser.add_argument("--out", type=Path, default=SITE_DIR)
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    args = parser.parse_args(argv)
    r = export(args.out, run_path=args.run, split=args.split)
    print(f"{args.out.name}/: {r['examples']} examples, {r['metrics']} result numbers, "
          f"{r['chunks']} passages, {r['bytes']:,} bytes")
    if r["preset"] != SHIPPED_PRESET:
        print(f"warning: the run used preset {r['preset']}, not {SHIPPED_PRESET}")


if __name__ == "__main__":
    main()
