"""FinanceBench's public sample as a second, outside test (set 2 of docs/test-protocol-v4.md).

    python -m eval.heldout.financebench fetch     --root ROOT                    # the 150 questions, from the authors' repository
    python -m eval.heldout.financebench filings   --root ROOT --contact "..."    # the 10-Ks they are about, from the SEC
    python -m eval.heldout.build checkouts --root ROOT --passages COMMIT --facts COMMIT
    python -m eval.heldout.financebench questions --root ROOT                    # ROOT/questions.jsonl, ids and questions only
    python -m eval.heldout.financebench prepare   --root ROOT --answers FILE...  # what the reader has to judge
    python -m eval.heldout.financebench score     --root ROOT --answers FILE... --out DIR

FinanceBench is by Patronus AI, CC BY-NC 4.0. Its questions, answers and passages stay in ROOT, which is outside the
repository. DIR gets ids, hashes and our own outputs.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import random
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import requests

from secrag import config, corpus
from eval.bench import score_answers as rules
from eval.heldout import build, score

HERE = Path(__file__).resolve().parent
SOURCE = "https://raw.githubusercontent.com/patronus-ai/financebench/main/data/{}"
FILES = ("financebench_open_source.jsonl", "financebench_document_information.jsonl")
COMPANIES = HERE / "financebench_companies.json"   # their name for a company -> ticker, cik, names people use
MIN_TAGS = 200
PUBLISHED = "2023-11-20"   # day of the paper: a filing made later cannot be the one a question is about
_SCALE = {"thousand": 3, "million": 6, "billion": 9}
_FIGURE = re.compile(r"^\W*?(?P<minus>-)?\s*\$?\s*(?P<open>\()?-?\$?(?P<n>\d[\d,]*(?:\.\d+)?|\.\d+)\)?\s*(?P<after>%|percent|thousand|million|billion|x\b|times|days)?", re.I)


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def fetch(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        if not (root / name).exists():
            reply = requests.get(SOURCE.format(name), timeout=60)
            reply.raise_for_status()
            (root / name).write_bytes(reply.content)
        print(name, hashlib.sha256((root / name).read_bytes()).hexdigest())


def questions(root: Path) -> list[dict]:
    """Each question with what is known about its document. The question text is not needed to decide what is eligible."""
    about = {d["doc_name"]: d for d in lines(root / FILES[1])}
    return [{**q, "doc": about[q["doc_name"]]} for q in lines(root / FILES[0])]


# --- which documents can be used ---

def candidates(submissions: dict, year: int) -> list[dict]:
    """Original 10-Ks with inline tags whose period ends in the named year or in the first half of the next one."""
    keys = ("form", "accessionNumber", "primaryDocument", "reportDate", "filingDate", "isInlineXBRL")
    found = [dict(zip(keys, v)) for v in zip(*(submissions[k] for k in keys))]
    return [f for f in found if f["form"] == "10-K" and f["isInlineXBRL"] and f["filingDate"] <= PUBLISHED and str(year) <= f["reportDate"] < f"{year + 1}-07"]


def pick(read: list[tuple[dict, dict, bytes]], year: int) -> tuple[dict, dict, bytes] | None:
    """The filing whose own fiscal year is the one named; failing that, the one whose period ends in it."""
    return next((r for r in read if r[1]["fiscal_year"] == year), None) or next((r for r in read if r[1]["period_end"][:4] == str(year)), None)


def filings(root: Path, contact: str) -> dict:
    if "@" not in (contact or "") or "example." in contact:
        raise SystemExit("filings needs --contact with a real address")
    config.SEC_USER_AGENT = contact
    known, client, meta = json.loads(COMPANIES.read_text(encoding="utf-8")), corpus.Client(), root / "data" / "raw" / "_meta"
    entries, why = {}, {}
    for doc in sorted({(q["doc"]["company"], int(q["doc"]["doc_period"]), q["doc_name"]) for q in questions(root) if q["doc"]["doc_type"].lower() == "10k"}):
        company, year, name = doc
        who = known[company]
        cik, read = str(who["cik"]).zfill(10), []
        data = corpus.cached_json(client, corpus.SUBMISSIONS_URL.format(name=f"CIK{cik}.json"), meta / f"CIK{cik}.json", False)
        pages = [data["filings"]["recent"], *(corpus.cached_json(client, corpus.SUBMISSIONS_URL.format(name=p["name"]), meta / p["name"], False)
                                              for p in data["filings"].get("files", []) if p["filingTo"] >= f"{year}")]
        for f in (f for page in pages for f in candidates(page, year)):
            path = root / corpus.raw_relpath(f["accessionNumber"])
            url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{f['accessionNumber'].replace('-', '')}/{f['primaryDocument']}"
            body = corpus.read_raw(path) or client.get(url)
            corpus.atomic_write(path, gzip.compress(body, mtime=0))
            read.append(({**f, "url": url}, corpus.filing_fields(body, f["reportDate"]), body))
        if not (best := pick(read, year)):
            why[name] = "no original 10-K with inline tags for that year"
            continue
        f, fields, body = best
        tags = body.lower().count(b"<ix:nonfraction")
        if tags < MIN_TAGS:
            why[name] = f"fewer than {MIN_TAGS} inline tags in the main document"
            continue
        why[name] = "eligible"
        entries[f["accessionNumber"]] = {
            "ticker": who["ticker"], "company": data["name"], "cik": cik, "sector": "", "form": "10-K", "accession": f["accessionNumber"], "filing_date": f["filingDate"],
            "url": f["url"], "raw_path": corpus.raw_relpath(f["accessionNumber"]), **fields, "raw_sha256": corpus.sha256(body), "raw_bytes": len(body),
            "retrieved": None, "status": "ok", "error": None, "filing_id": f"{who['ticker']}-FY{fields['fiscal_year']}"}
        print(name, "->", entries[f["accessionNumber"]]["filing_id"], fields["period_end"], tags, "tags", flush=True)
    (root / "corpus").mkdir(exist_ok=True)
    corpus.save_manifest(root, list(entries.values()), [])
    used = {e["ticker"] for e in entries.values()}
    (root / "corpus" / "companies.json").write_text(json.dumps({"forms": ["10-K"], "filings_per_company": 0, "companies": [
        {"ticker": t, "sector": ""} for t in sorted(used)]}, indent=1), encoding="utf-8")
    (root / "corpus" / "aliases.json").write_text(json.dumps({w["ticker"]: {"names": w["names"], "brands": []} for w in known.values() if w["ticker"] in used}, indent=1), encoding="utf-8")
    (root / "eligible.json").write_text(json.dumps(why, indent=1), encoding="utf-8")
    return dict(Counter(why.values()))


def funnel(root: Path) -> tuple[list[dict], dict]:
    why, counts, kept = json.loads((root / "eligible.json").read_text(encoding="utf-8")), Counter(), []
    for q in questions(root):
        kind = q["doc"]["doc_type"].lower()
        reason = why[q["doc_name"]] if kind == "10k" else f"document is a {kind}"
        counts[reason] += 1
        if reason == "eligible":
            kept.append(q)
    return kept, dict(counts.most_common())


# --- scoring ---

def published(question: str, answer: str, padded: bool = False) -> dict | None:
    """The published answer as a figure: value, the size of its last printed digit, and kind (money, share or number).
    `padded` treats zeros at the end as padding: "$1616.00" for a filing that prints 1,615.9."""
    found = _FIGURE.match(answer.strip())
    if not found or len(answer.split()) > 6:
        return None
    text, after = found.group("n"), (found.group("after") or "").lower()
    if padded and "." in text:
        text = text.rstrip("0").rstrip(".")
    value, step = Decimal(text.replace(",", "")), Decimal(1).scaleb(-len(text.partition(".")[2]))
    if found.group("minus") or found.group("open") or answer.strip().startswith("-"):
        value = -value
    if after in ("%", "percent"):
        return {"value": value / 100, "step": step / 100, "kind": "share"}
    if after in ("x", "times", "days"):
        return {"value": value, "step": step, "kind": "number"}
    scale = _SCALE.get(after) or next((p for w, p in _SCALE.items() if re.search(rf"\b{w}s?\b", question, re.I)), None)
    if "$" in answer or scale:
        return {"value": value.scaleb(scale or 0), "step": step.scaleb(scale or 0), "kind": "money"}
    return {"value": value, "step": step, "kind": "number"}


def states(answer: str, gold: dict) -> bool:
    """The answer gives the figure, to within one unit of the last digit that either side prints. Signs in words count as signs."""
    target = abs(gold["value"])
    for n in rules.amounts(rules.plain(answer)):
        value, step = n.value, Decimal(1).scaleb(-n.places)
        if gold["kind"] == "share":
            if not n.percent:
                continue
            value, step = value / 100, step / 100
        elif gold["kind"] == "money":
            if n.percent:
                continue
            value, step = value * (n.scale or 1), step * (n.scale or 1)
        elif n.percent or n.money or n.scale:
            continue
        if abs(value - target) <= (gold["step"] if step <= gold["step"] else step / 2):
            return True
    return False


def outcome(q: dict, record: dict, padded: bool = False) -> str:
    """right | wrong | refused | asked | error | pending (needs the reader)"""
    if record.get("error"):
        return "error"
    if record["status"] != "answered":
        return "asked" if record["status"] == "needs_clarification" else "refused"
    if q["question_type"] == "metrics-generated" and (gold := published(q["question"], q["answer"], padded)):
        return "right" if states(record["answer"], gold) else "wrong"
    return "pending"


def prepare(root: Path, answers: dict[str, dict]) -> int:
    kept, _ = funnel(root)
    pool = [(q, name) for q in kept for name in answers if outcome(q, answers[name][q["financebench_id"]]) == "pending"]
    random.Random(0).shuffle(pool)
    (root / "judge").mkdir(exist_ok=True)
    (root / "judge" / "tasks.jsonl").write_text("".join(json.dumps(
        {"task": i, "question": q["question"], "published": q["answer"], "reasoning": q.get("justification") or "",
         "answer": re.sub(r"\s*\[\d+\]", "", answers[name][q["financebench_id"]]["answer"])}, ensure_ascii=False) + "\n" for i, (q, name) in enumerate(pool, 1)), encoding="utf-8")
    (root / "judge" / "INSTRUCTIONS.md").write_text((HERE / "judge_financebench.md").read_text(encoding="utf-8"), encoding="utf-8")
    (root / "sealed.json").write_text(json.dumps({str(i): [q["financebench_id"], name] for i, (q, name) in enumerate(pool, 1)}), encoding="utf-8")
    return len(pool)


def results(root: Path, answers: dict[str, dict], padded: bool = False) -> tuple[dict, dict[str, dict]]:
    kept, counts = funnel(root)
    read = score.text_verdicts(root) if (root / "sealed.json").exists() else {}
    rows = {name: {q["financebench_id"]: read.get((q["financebench_id"], name)) or outcome(q, a[q["financebench_id"]], padded) for q in kept} for name, a in answers.items()}
    kinds = {q["financebench_id"]: q["question_type"] for q in kept}
    known = json.loads(COMPANIES.read_text(encoding="utf-8"))
    ours = {f["ticker"] for f in corpus.load_manifest(config.ROOT)["filings"]}
    fresh = {q["financebench_id"] for q in kept if known[q["doc"]["company"]]["ticker"] not in ours}
    out = {"funnel": counts, "eligible": len(kept), "all": sum(counts.values()), "companies_new_to_the_rules": len(fresh), "systems": {}, "compared": {}}
    for name, found in rows.items():
        given = [o for o in found.values() if o in ("right", "partly", "wrong")]
        out["systems"][name] = {"outcomes": dict(Counter(found.values())), "wrong_of_answered": rules.share(given.count("wrong"), len(given)),
                                "right_of_eligible": rules.share(given.count("right"), len(kept)), "right_of_all": rules.share(given.count("right"), out["all"]),
                                "companies_new_to_the_rules": dict(Counter(o for i, o in found.items() if i in fresh)),
                                "by_type": {k: dict(Counter(o for i, o in found.items() if kinds[i] == k)) for k in sorted(set(kinds.values()))}}
    for name in rows:
        if name != "facts" and "facts" in rows:
            pair = {kind: ([rows["facts"][i] == kind for i in kinds], [rows[name][i] == kind for i in kinds]) for kind in ("wrong", "right")}
            out["compared"][f"facts minus {name}"] = {k: {"difference": sum(a) - sum(b), "of": len(kinds), "interval": [round(x * len(kinds), 1) for x in score.interval(a, b)]}
                                                      for k, (a, b) in pair.items()}
    return out, rows


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["fetch", "filings", "questions", "prepare", "score"])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--contact")
    parser.add_argument("--answers", type=Path, nargs="+", default=[])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if build.REPO in root.parents:
        raise SystemExit("ROOT must be outside the repository: FinanceBench's text may not be published here")
    if args.step == "fetch":
        fetch(root)
    elif args.step == "filings":
        print(json.dumps(filings(root, args.contact), indent=1))
    elif args.step == "questions":
        kept, counts = funnel(root)
        (root / "questions.jsonl").write_text("".join(json.dumps({"id": q["financebench_id"], "question": q["question"]}, ensure_ascii=False) + "\n" for q in kept), encoding="utf-8")
        print(json.dumps(counts, indent=1))
    else:
        answers = {score.read(p)[0]["system"]: score.read(p)[1] for p in args.answers}
        if args.step == "prepare":
            print(prepare(root, answers), "answers to read")
            return
        out, rows = results(root, answers)
        # Added after the run, when the frozen rule had marked the filing's own figure wrong. Shown beside the score, not in its place
        again, _ = results(root, answers, padded=True)
        out["after_the_run"] = {"why": "zeros at the end of a published figure count as padding", "systems": again["systems"], "compared": again["compared"]}
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "results.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
        text = {q["financebench_id"]: q for q in questions(root)}
        for path in args.answers:
            header, records = score.read(path)
            keep = [{**{k: v for k, v in r.items() if k not in ("question", "sources", "calls")}, "outcome": rows[header["system"]].get(i),
                     "question_sha256": hashlib.sha256(text[i]["question"].encode()).hexdigest()} for i, r in records.items()]
            (args.out / f"{header['system']}.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in [{"header": header}, *keep]), encoding="utf-8")
        print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
