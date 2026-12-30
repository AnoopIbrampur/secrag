"""The facts-only path that the public demo runs in the browser."""
import subprocess
import sys

import pytest

from secrag import compute, resolve, scope as scope_mod, verified
from test_verified import FILINGS, LEASES, STORE, printed_store

QUESTIONS = ["Which had higher operating income in fiscal 2023, Coca-Cola or Verizon?", "What was Coca-Cola's EPS in fiscal 2023?",
             "What was Walmart's accounts payable at the end of fiscal 2023?", "How did Coca-Cola's operating income change from fiscal 2022 to fiscal 2023?",
             "What were NVIDIA's inventories at the end of fiscal 2023?"]


def test_it_needs_nothing_but_pydantic():
    code = """
import sys
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in {"numpy", "lxml", "requests", "dotenv", "fastapi", "sentence_transformers", "torch"}:
            raise ImportError(name)
sys.meta_path.insert(0, Block())
import secrag.verified
"""
    subprocess.run([sys.executable, "-c", code], check=True, env={"PYTHONPATH": "src"})


@pytest.mark.parametrize("question", QUESTIONS)
def test_packed_facts_give_the_same_answer(question):
    packed = verified.unpack(verified.pack(STORE), FILINGS)
    scope = scope_mod.resolve(question, {"filings": FILINGS})
    full = compute.run(resolve.plan(question, scope, STORE), STORE, scope.filing_ids)
    out = verified.ask(question, packed)
    assert (out["answer"], out["verification"]) == (full.text, full.verification)
    assert [f["id"] for f in out["facts"]] == [f.id for f in full.facts]


def test_states_without_a_model():
    ask = lambda q: verified.ask(q, STORE)  # noqa: E731
    assert ask("  ")["reason"] == "empty_question"
    assert ask("What was Tesla's revenue in fiscal 2023?")["status"] == "abstained"
    text = ask("Why did Coca-Cola's margins improve in fiscal 2023?")
    assert (text["reason"], text["verification"], text["facts"]) == ("needs_model", None, [])


def test_unmatched_wording_gets_reported_lines_to_choose_from():
    store = printed_store(LEASES)
    out = verified.ask("What are the long-dated lease promises of Coca-Cola worth in fiscal 2023?", store)
    assert (out["status"], out["verification"], out["facts"]) == ("abstained", None, [])  # an offer is not an answer
    offer = out["offer"]
    assert "Long-term operating lease liabilities" in [o["label"] for o in offer["likely"]] and len(offer["likely"]) <= 4
    chosen = verified.ask(next(o["question"] for o in offer["lines"] if o["label"] == "Long-term operating lease liabilities"), store)
    assert (chosen["verification"], chosen["facts"][0]["display"]) == ("verified", "$7 million")


def test_a_comparison_keeps_its_companies_and_year_in_the_offer():
    out = verified.ask("Who banked more from running its operating business in fiscal 2023, Coca-Cola or Verizon?", STORE)
    question = next(o["question"] for o in out["offer"]["likely"] if o["label"] == "operating income")
    assert question == "Which had higher operating income in fiscal 2023, Coca-Cola or Verizon, and what were the figures?"


def test_no_offer_for_a_question_that_is_not_about_a_figure():
    assert not verified.ask("Why did Coca-Cola's margins improve in fiscal 2023?", STORE).get("offer")
