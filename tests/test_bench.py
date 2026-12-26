"""Offline tests: matching rule and the static rules on the committed rows."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(f"bench_{name}", ROOT / "eval" / "bench" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


match = load("match")
validate = load("validate")

ROW = {"accession": "a", "label": "Research and development", "value": "34550"}


def hit(chunk, evidence=ROW, accession="a"):
    return match.satisfies(evidence, chunk, accession)


def test_table_rule_matches_both_layouts_and_only_the_filing():
    assert hit("Research and development $ 34,550 $ 31,370")
    assert hit("Research and development\n$\n34,550\xa0\n5\xa0\n%")
    assert not hit("Research and development $ 34,550", accession="b")
    assert not hit("$ 34,550 Research and development")  # value before the label
    assert not hit("Selling expense $ 34,550")


@pytest.mark.parametrize("printed", ["134,550", "34,5501", "3,455", "34.550", "34,550.5"])
def test_value_is_never_part_of_another_number(printed):
    assert not hit(f"Research and development $ {printed}")


def test_decimal_point_is_significant():
    eps = {"accession": "a", "label": "Diluted", "value": "7.46"}
    assert hit("Diluted $ 7.46", eps)
    assert not hit("Diluted $ 746", eps)


def test_window_is_200_normalized_characters_after_the_label():
    assert hit("Research and development " + "x" * 199 + " 34,550")
    assert not hit("Research and development " + "x" * 200 + " 34,550")
    # Any occurrence of the label may carry the value.
    assert hit("Research and development " + "x" * 300 + " Research and development 34,550")


def test_quote_needs_a_60_percent_contiguous_run():
    quote = {"accession": "a", "quote": "abcdefghij"}
    assert hit("zz ABC-def zz", quote)
    assert not hit("abcde zz fghij", quote)


def test_visible_text_keeps_cells_apart_and_drops_hidden():
    html = (b"<html><body><div style='display:none'>secret</div><table><tr><td>Net</td>"
            b"<td>1,2<span>34</span></td><td>56</td></tr></table></body></html>")
    text = match.visible_text(html)
    assert "secret" not in text
    assert [n for n, _ in match.number_tokens(text)] == ["1234", "56"]


@pytest.fixture(scope="module")
def bench():
    manifest = json.loads((ROOT / "corpus" / "manifest.json").read_text())
    return validate.load(), manifest


def test_committed_rows_pass_the_static_rules(bench):
    assert validate.static_problems(*bench) == []


@pytest.mark.parametrize("breakage, message", [
    (lambda r: r["dev"].append(copy.deepcopy(r["test"][-1])), "duplicate id"),
    (lambda r: r["dev"].extend(copy.deepcopy([x for x in r["test"] if x["type"] == "numeric"])),
     "in both splits"),
    (lambda r: r["dev"].clear(), "quota"),
    (lambda r: [x["tickers"].append("KO") for x in r["dev"]], "test-only company"),
    (lambda r: [x.update(tags=[]) for x in r["test"]], "near_miss"),
])
def test_static_rules_catch_breakage(bench, breakage, message):
    rows, manifest = copy.deepcopy(bench[0]), bench[1]
    breakage(rows)
    assert any(message in p for p in validate.static_problems(rows, manifest))


def test_negative_controls_hold_for_every_committed_item(bench):
    items = [i for split in bench[0].values() for r in split for g in r["evidence"] for i in g]
    assert items
    assert [f for i in items for f in validate.negative_controls(i)] == []
