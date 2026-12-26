"""The two pages: nothing untrusted is parsed as HTML, and the API's policy allows the UI."""

import json
import re
import shutil
import subprocess

import pytest

from secrag import config

PAGES = {"ui": config.ROOT / "frontend" / "index.html", "site": config.ROOT / "site" / "index.html"}


@pytest.mark.parametrize("name", PAGES)
def test_no_html_parsing_sinks(name):
    page = PAGES[name].read_text()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in page, sink


def test_ui_works_under_the_api_policy():
    page = PAGES["ui"].read_text()
    # only bare tags are hashed into the policy
    assert page.count("<script") == page.count("<script>") == 1
    assert page.count("<style") == page.count("<style>") == 1
    markup = re.sub(r"<(script|style)>.*?</\1>", "", page, flags=re.S)
    assert not re.search(r"<[^>]*\s(style|on[a-z]+)\s*=", markup)
    assert '"style"' not in page and "https://fonts" not in page
    assert not re.search(r"<(link|script)[^>]+(href|src)=\"https?:", markup)


HELPER_CHECKS = r"""
const out = {
  urls: ["https://www.sec.gov/a", "http://sec.gov/a", "https://sec.gov.evil.com/a",
         "https://evilsec.gov/a", "javascript:alert(1)", "data:text/html,x", "", "/a"].map(safeSecUrl),
  inside: findSpans("rate of 11.6% and 1.65 and 1.6.", needles("It was 1.6% in fiscal 2024.")),
  money: findSpans("Cash | $118,548 | 2024", needles("Cash was $118,548 million in 2024.")),
  years: needles("In fiscal 2024 the 10-K listed 5 items."),
};
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("name", PAGES)
def test_link_and_highlight_helpers(name):
    page = PAGES[name].read_text()
    helpers = page.split("// helpers:start")[1].split("// helpers:end")[0]
    run = subprocess.run(["node", "-e", helpers + HELPER_CHECKS], capture_output=True,
                         text=True, check=True, timeout=30)
    out = json.loads(run.stdout)
    assert out["urls"] == ["https://www.sec.gov/a", "http://sec.gov/a"] + [None] * 6
    assert out["inside"] == [[27, 30]]
    assert out["money"] == [[8, 15]]
    assert out["years"] == []


def block(name, tag):
    return PAGES[name].read_text().split(f"// {tag}:start")[1].split(f"// {tag}:end")[0]


@pytest.mark.parametrize("tag", ["evidence"])
def test_both_pages_draw_evidence_the_same_way(tag):
    assert block("ui", tag) == block("site", tag)


def node(script, data):
    run = subprocess.run(["node", "-e", block("site", "helpers") + script], input=json.dumps(data),
                         capture_output=True, text=True, check=True, timeout=30)
    return json.loads(run.stdout)


LAYOUT = r"""
const texts = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(texts.map(splitPassage)));
"""


def real_passages():
    data = json.loads((config.ROOT / "site" / "examples.json").read_text())
    return {(e["id"], s["n"]): s["text"] for e in data["examples"] for s in e["sources"]}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_real_passages_keep_every_cell_in_its_column():
    passages = real_passages()
    layouts = dict(zip(passages, node(LAYOUT, list(passages.values()))))
    tables = 0
    for key, parts in layouts.items():
        lines = []
        for part in parts:
            if part["type"] != "table":
                lines += part["lines"]
                continue
            tables += 1
            rows = part["head"] + part["rows"]
            assert len({len(r["cells"]) for r in rows}) == 1, key
            for row in rows:
                lines.append(row["line"])
                raw = [c.strip() for c in row["line"].split("|")]
                # cells stay where the text put them; short rows are only padded on the right
                assert row["cells"][:len(raw)] == raw, (key, row["line"])
                assert not any(row["cells"][len(raw):]), (key, row["line"])
                if len(raw) not in (1, len(row["cells"])):
                    assert raw[0] == "", (key, row["line"])  # only header rows come up short
        assert "\n".join(lines) == passages[key], key  # nothing lost or reordered
    assert tables


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_figures_sit_under_the_right_year():
    cases = {("dev-num-006", "14,806"): "2024", ("dev-num-013", "527,854"): "2023",
             ("dev-cmpy-005", "12,863"): "2025", ("dev-cmpy-005", "11,688"): "2024"}
    passages = real_passages()
    # the curated list can change; check every case whose passages are still exported
    cases = {k: year for k, year in cases.items()
             if any(key[0] == k[0] and k[1] in text for key, text in passages.items())}
    checked = set()
    for (ident, n), parts in zip(passages, node(LAYOUT, list(passages.values()))):
        for part in (p for p in parts if p["type"] == "table"):
            for row in part["rows"]:
                for i, cell in enumerate(row["cells"]):
                    for (wanted, figure), year in cases.items():
                        if wanted == ident and figure in cell:
                            years = [h["cells"][i] for h in part["head"] if h["cells"][i][:2] == "20"]
                            if years:
                                assert years == [year], (ident, n, figure)
                                checked.add(figure)
    assert checked == {figure for _, figure in cases}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_rows_that_cannot_be_aligned_stay_text():
    head = "| 2025 | 2024 | 2023"
    good, short_figures, short_years, omitted_label = node(LAYOUT, [
        f"{head}\nSales | 3 | 2 | 1\nAssets:\nCash | 6 | 5 | 4",
        f"{head}\nSales | 3 | 2",
        "| 2025 | 2024\nSales | 3 | 2 | 1",
        "2025 | 2024\nSales | 3 | 2",
    ])
    assert [p["type"] for p in good] == ["table"]
    assert good[0]["rows"][1]["cells"] == ["Assets:", "", "", ""]
    assert [p["type"] for p in short_figures] == ["plain"]
    assert [p["type"] for p in short_years] == ["plain"]
    assert omitted_label[0]["head"][0]["cells"] == ["", "2025", "2024"]


FOCUS = r"""
const [text, figure] = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(focusOn(splitPassage(text), l => findSpans(l, needles(figure)).length > 0)));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_focus_shows_the_cited_row_with_its_header():
    text = "(In millions)\n| 2025 | 2024\nSales | 30 | 20\nOther:\nRent | 12 | 11\nTax | 9 | 8"
    caption, table = node(FOCUS, [text, "12"])
    assert caption["lines"] == ["(In millions)"]
    assert [r["line"] for r in table["head"]] == ["| 2025 | 2024"]
    assert [r["line"] for r in table["rows"]] == ["Other:", "Rent | 12 | 11"]
    prose = "One here. Two here. It was 45 there. Four here. Five here."
    assert node(FOCUS, [prose, "45"])[0]["lines"] == ["Two here.", "It was 45 there.", "Four here."]
    assert node(FOCUS, [prose, "99"]) is None
