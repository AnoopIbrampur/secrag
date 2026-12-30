"""Answers from tagged facts alone: no search index, no model, no network.

The API uses these pieces for its verified answers. The public demo runs `ask` in the visitor's browser,
with the same code and the facts written by `python -m secrag.site`.
"""

from __future__ import annotations

import gzip
import json
from decimal import Decimal

from . import compute, offer, resolve, scope as scope_mod
from .factstore import Fact, FactStore

STATES = {"verified": ("answered", None), "ambiguous": ("needs_clarification", "ambiguous_metric"),
          "insufficient": ("abstained", "missing_facts")}
MAX_QUESTION = 1000
PACKED = ("filing_id", "element", "concept", "value", "displayed", "unit", "start", "end", "label", "decimals", "scale", "table", "bracketed")


def reading(plan: resolve.Plan) -> dict:
    """How the question was understood, for the reader to check."""
    return {"metrics": [{"key": m.key, "name": m.name, "definition": m.definition} for m in plan.options or plan.metrics],
            "calculated": plan.ratio.name if plan.ratio else None, "operation": plan.operation,
            "tickers": plan.tickers, "years": plan.years, "read_by": plan.read_by}


def pack(store: FactStore) -> bytes:
    """The whole-company facts for a year or a day. Nothing else is ever used to answer."""
    rows = [f for fid in sorted(store.by_filing) for f in store.by_filing[fid] if f.consolidated and f.span in ("instant", "year")]
    lines = [json.dumps([str(f.value) if k == "value" else getattr(f, k) for k in PACKED], ensure_ascii=False) for f in rows]
    return gzip.compress(("\n".join(lines) + "\n").encode("utf-8"), mtime=0)


def unpack(data: bytes, filings: list[dict]) -> FactStore:
    records = []
    for line in filter(None, gzip.decompress(data).decode("utf-8").split("\n")):  # labels may hold other line breaks
        row = dict(zip(PACKED, json.loads(line)))
        records.append(Fact(**{**row, "value": Decimal(row["value"])}, dimensions=()))
    return FactStore(records, filings)


def ask(question: str, store: FactStore) -> dict:
    """The API's fields for one question. `needs_model` when the wording cannot be settled by rules."""
    question = " ".join((question or "").split())[:MAX_QUESTION]
    scope = scope_mod.resolve(question, {"filings": list(store.filings.values())}) if question else None
    out = {"question": question, "mode": "facts", "facts": [], "claims": [], "calculations": [], "missing": [], "sources": [],
           "assumptions": list(scope.assumptions) if scope else [], "reading": None}
    if scope is None or scope.decision != "ok":
        asks = scope is None or scope.decision == "clarify"
        return {**out, "status": "needs_clarification" if asks else "abstained", "verification": "ambiguous" if asks else "insufficient",
                "reason": scope.reason if scope else "empty_question", "answer": scope.message if scope else "Please enter a question."}
    plan = resolve.plan(question, scope, store)
    if isinstance(plan, resolve.Unresolved):
        return {**out, "status": "abstained", "verification": None, "reason": "needs_model", "detail": plan.reason,
                "answer": "The wording does not match a reported line closely enough to answer by rule.",
                "offer": offer.offers(question, scope, store) if plan.reason == "unknown_metric" else None}
    result = compute.run(plan, store, scope.filing_ids)
    status, reason = STATES[result.verification]
    return {**out, "status": status, "reason": reason, "verification": result.verification, "answer": result.text,
            "assumptions": out["assumptions"] + plan.assumed + result.assumptions, "reading": reading(plan),
            "facts": [f.model_dump() for f in result.facts], "calculations": [c.model_dump() for c in result.calculations],
            "missing": [m.model_dump() for m in result.missing],
            "claims": [{"text": text, "facts": ids, "citations": [], "verification": "verified"} for text, ids in result.claims]}
