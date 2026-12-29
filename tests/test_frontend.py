"""The two pages: nothing untrusted is parsed as HTML, and the API's policy allows the UI."""

import json
import re
import shutil
import subprocess

import pytest

from secrag import config, scope, site, store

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
  dates: needles("Cash was $10,605 million on January 25, 2026 and Jan 28, 2024.").map(n => n.text),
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
    assert out["dates"] == ["10,605"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_demo_trims_a_question_exactly_as_the_server_does():
    filings = store.read_manifest(store.manifest_path())
    latest = site.latest_filings(filings, site.TICKERS)
    names = {f["ticker"]: f["company"] for f in filings}
    aliases = json.loads(site.ALIASES_PATH.read_text())
    listed = [{"ticker": t, "company": f["company"], "names": aliases[t]["names"]}
              for t, f in latest.items()]
    cases = []
    for split in ("dev", "test"):
        path = config.ROOT / "eval" / "bench" / "v1" / f"{split}.jsonl"
        for row in map(json.loads, path.read_text().splitlines()):
            if row["expected"] == "answered" and set(row["tickers"]) <= set(latest):
                resolved = scope.resolve(row["question"], {"filings": filings})
                cases.append([row["question"], row["tickers"],
                              scope.focus_query(row["question"], resolved, names)])
    patterns = {"filing": scope._FILING_RE.pattern, "period": scope._PERIOD_RE.pattern,
                "dangling": scope._DANGLING_RE.pattern}
    helpers = PAGES["site"].read_text().split("// helpers:start")[1].split("// helpers:end")[0]
    script = f"""{helpers}
const F = {json.dumps(listed)}, P = {json.dumps(patterns)}, Q = {json.dumps(cases)};
console.log(JSON.stringify(Q.map(q => focusQuestion(q[0], F.filter(f => q[1].includes(f.ticker)), P))));"""
    run = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30)
    assert len(cases) > 50
    assert json.loads(run.stdout) == [want for _, _, want in cases]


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


MATCHING = r"""
const [text, question] = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(matchingPart(splitPassage(text), question)));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_search_result_opens_on_the_row_that_was_asked_about():
    question = "How large were total current liabilities?"
    rows = "Total current assets | 9 | 8\nTotal current liabilities | 7 | 6\nTotal liabilities | 5 | 4"
    table = node(MATCHING, [f"BALANCE SHEETS\n| 2026 | 2025\n{rows}", question])
    assert [r["cells"][0] for r in table[-1]["rows"]] == ["Total current liabilities"]
    assert table[-1]["head"][0]["cells"] == ["", "2026", "2025"]
    # columns that cannot be lined up: the heading row stays with the match
    plain = node(MATCHING, [f"BALANCE SHEETS\n| 2026 | 2025 | June 30,\n{rows}", question])
    assert plain[-1]["lines"][0].startswith("| 2026 | 2025")
    assert plain[-1]["lines"][-2:] == ["…", "Total current liabilities | 7 | 6"]
    assert node(MATCHING, ["Nothing to see here.", "Which banks?"]) is None


LEFT_OUT = r"""
const el = (tag, attrs, ...kids) => kids.flat(Infinity).filter(k => k != null).join("");
const rejected = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(leftOut(rejected).filter(Boolean)));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("name", PAGES)
def test_a_refusal_shows_found_figures_but_never_an_unsupported_comparison(name):
    page = PAGES[name].read_text()
    start = page.index("function leftOut(")
    source = page[start:page.index("\n}\n", start) + 3]
    rejected = [{"reason": "does_not_answer", "text": "Verizon had $19,048 million in cash."},
                {"reason": "incomplete_basis", "text": "Verizon reported the higher amount."},
                {"reason": "unsupported_number", "text": "UnitedHealth had $1 million."}]

    def shown(claims):
        run = subprocess.run(["node", "-e", source + LEFT_OUT], input=json.dumps(claims), capture_output=True,
                             text=True, check=True, timeout=30)
        return json.loads(run.stdout)

    assert shown(rejected) == ["Closest thing found: Verizon had $19,048 million in cash.",
                               "Left out 1 statement(s) that could not be matched to the passages."]
    assert shown(rejected[1:2]) == []
