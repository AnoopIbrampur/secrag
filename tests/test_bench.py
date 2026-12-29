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
build_v2 = load("build_v2")
build_v3 = load("build_v3")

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


merge = load("merge")
freeze = load("freeze")


def draft(split, n, quote):
    return {"id": f"{split}-prose-{n:03d}", "split": split, "type": "prose", "tags": [],
            "tickers": ["AAPL"], "evidence": [[{"accession": "a", "quote": quote}]],
            "verification": {"checks": []}}


def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


@pytest.fixture
def v1(tmp_path):
    directory = tmp_path / "v1"
    directory.mkdir()
    for split in ("dev", "test"):
        write_jsonl(directory / f"{split}.jsonl",
                    [{"id": f"{split}-num-001", "type": "numeric", "tags": ["table"],
                      "tickers": ["AAPL"]}])
    write_jsonl(directory / "prose_drafts.jsonl",
                [draft("dev", 2, "b"), draft("dev", 1, "a"), draft("test", 1, "c")])
    (tmp_path / "corpus.json").write_text("{}")
    return directory


def ids(directory, split):
    return [json.loads(line)["id"] for line in (directory / f"{split}.jsonl").read_text().splitlines()]


def check_file(directory, **entries):
    write_jsonl(directory / "prose_check.jsonl",
                [{"id": k.replace("_", "-"), "verdict": v} for k, v in entries.items()])


def test_merge_takes_accepted_rows_only_and_is_idempotent(v1):
    check_file(v1, dev_prose_002="accept", dev_prose_001="accept", test_prose_001="reject")
    assert merge.merge(v1) == {"accepted": 2, "rejected": 1, "unchecked": 0}
    assert ids(v1, "dev") == ["dev-num-001", "dev-prose-001", "dev-prose-002"]
    assert ids(v1, "test") == ["test-num-001"]
    before = [(v1 / f"{s}.jsonl").read_bytes() for s in ("dev", "test")]
    merge.merge(v1)
    assert [(v1 / f"{s}.jsonl").read_bytes() for s in ("dev", "test")] == before
    # A verdict that changes to reject removes the row again.
    check_file(v1, dev_prose_001="reject")
    assert merge.merge(v1)["unchecked"] == 2
    assert ids(v1, "dev") == ["dev-num-001"]


@pytest.mark.parametrize("entries, error", [
    ({}, FileNotFoundError),
    ({"dev_prose_009": "accept"}, ValueError),
    ({"dev_prose_001": "maybe"}, ValueError),
])
def test_merge_changes_nothing_on_bad_input(v1, entries, error):
    if entries:
        check_file(v1, **entries)
    before = (v1 / "dev.jsonl").read_bytes()
    with pytest.raises(error):
        merge.merge(v1)
    assert (v1 / "dev.jsonl").read_bytes() == before


def test_overlapping_quotes_across_splits_are_reported():
    passage = "the company depends on a small number of outside manufacturing partners in Asia"
    rows = {"dev": [draft("dev", 1, passage)],
            "test": [draft("test", 1, "We note that " + passage[:70]), draft("test", 2, "unrelated text")]}
    assert validate.quote_overlaps(rows) == [
        "quoted passage in both splits: dev-prose-001 and test-prose-001"]


def test_freeze_check_detects_any_difference(v1):
    corpus = v1.parent / "corpus.json"
    assert freeze.check(v1, corpus)  # not frozen yet
    first = freeze.freeze(v1, corpus, 1, "2026-01-01")
    assert first["splits"]["dev"]["by_type"] == {"numeric": 1}
    assert first["splits"]["dev"]["by_company"] == {"AAPL": 1}
    assert freeze.check(v1, corpus) == []
    assert freeze.freeze(v1, corpus, 1, "2027-01-01")["frozen"] == "2026-01-01"
    (v1 / "test.jsonl").write_bytes((v1 / "test.jsonl").read_bytes() + b"\n")
    assert freeze.check(v1, corpus) == ["test: sha256 differs from the frozen manifest"]
    corpus.write_text("[]")
    assert len(freeze.check(v1, corpus)) == 2


def test_a_version_with_only_a_locked_split_can_be_frozen(v1):
    corpus, v2 = v1.parent / "corpus.json", v1.parent / "v2"
    v2.mkdir()
    (v2 / "test.jsonl").write_bytes((v1 / "test.jsonl").read_bytes())
    assert list(freeze.freeze(v2, corpus, 2, "2026-01-01")["splits"]) == ["test"]
    assert freeze.check(v2, corpus) == []


def test_v2_shares_no_fact_question_or_evidence_with_v1():
    old, new = build_v2.v1_rows(), build_v2.rows_of(build_v2.OUT / "test.jsonl")

    def facts(rows):
        return {(g["ticker"], g["metric"]) for r in rows for g in r.get("gold_values", [])}

    def cells(rows):
        return {c for r in rows for c in validate.evidence_cells(r)}

    assert facts(new) and not facts(old) & facts(new)
    assert not cells(old) & cells(new)
    assert not {r["question"].lower() for r in old} & {r["question"].lower() for r in new}
    assert len({r["id"] for r in new}) == len(new)


def test_v2_comparison_evidence_follows_the_order_of_its_values():
    for row in build_v2.rows_of(build_v2.OUT / "test.jsonl"):
        if row["type"] == "compare_companies":
            for gold, group in zip(row["gold_values"], row["evidence"], strict=True):
                assert {i["filing_id"].split("-")[0] for i in group} == {gold["ticker"]}


def test_shared_run_finds_copied_wording():
    assert build_v2.shared_run("How much cash did we give to owners?", "In May how much cash did we give?")
    assert not build_v2.shared_run("How much cash went to owners?", "We return cash to our owners")


def test_v3_rewording_must_keep_the_company_year_and_item():
    build_v3.build.METRICS.update(build_v3.NEW)
    manifest = json.loads((ROOT / "corpus" / "manifest.json").read_text(encoding="utf-8"))
    row = {"question": "What was Verizon's cash paid for interest in fiscal 2024, and what was it in fiscal 2025?",
           "gold_values": [{"metric": "interest_paid"}]}
    assert build_v3.must_keep(row) == ["cash paid for interest", "Verizon", "fiscal 2024", "fiscal 2025"]
    ok = "For fiscal 2024 and fiscal 2025, how much was Verizon's cash paid for interest?"
    assert build_v3.acceptable(row, ok, manifest)
    for bad in (ok.replace("Verizon", "Walmart"), ok.replace("fiscal 2024", "fiscal 2023"), row["question"],
                ok.replace("cash paid for interest", "interest expense"), ok.replace("fiscal 2024 and ", ""),
                ok + "\nHere is why."):
        assert not build_v3.acceptable(row, bad, manifest), bad


def test_v3_shares_no_fact_question_or_evidence_with_v1_or_v2():
    old = build_v2.v1_rows() + build_v2.rows_of(build_v2.OUT / "test.jsonl")
    new = build_v2.rows_of(build_v3.OUT / "test.jsonl")

    def facts(rows):
        return [(g["ticker"], g["metric"]) for r in rows for g in {g["ticker"]: g for g in r.get("gold_values", [])}.values()]

    def cells(rows):
        return {(i["accession"], match.normalize(i["label"]), i["value"])
                for r in rows for g in r["evidence"] for i in g if i.get("label")}

    assert facts(new) and not set(facts(old)) & set(facts(new))
    assert len(facts(new)) == len(set(facts(new)))  # one question per company and line item
    assert not cells(old) & cells(new)
    assert not {r["question"].lower() for r in old} & {r["question"].lower() for r in new}
    assert len({r["id"] for r in new}) == len(new) == sum(build_v3.QUOTA.values())
