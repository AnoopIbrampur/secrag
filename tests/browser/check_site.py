"""The public page in a real browser. Not part of the unit tests, since it needs Playwright and the network:

    pip install playwright axe-playwright-python && playwright install chromium
    pytest tests/browser/check_site.py
"""
import functools
import http.server
import threading
from pathlib import Path

import pytest
from axe_playwright_python.sync_playwright import Axe
from playwright.sync_api import expect, sync_playwright

SITE = Path(__file__).resolve().parents[2] / "site"
LOAD_MS = 90_000


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


@pytest.fixture(scope="module")
def address():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(SITE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def page(browser):
    page = browser.new_page()
    page.problems = []
    page.on("pageerror", lambda e: page.problems.append(str(e)))
    yield page
    page.close()


def ask(page, question):
    page.fill("#ask-q", question)
    page.press("#ask-q", "Enter")


def test_answers_verified_figures_live_and_says_when_it_cannot(page, address):
    page.goto(address)
    ask(page, "Which had higher operating income in fiscal 2023, Coca-Cola or Verizon?")
    answer = page.locator("#ask-out .answer")
    expect(answer).to_contain_text("Verified figures", timeout=LOAD_MS)
    expect(answer).to_contain_text("$22,877 million")
    assert "#f-" in answer.locator("table a").first.get_attribute("href")
    for question, state in (("Compare Exxon Mobil and Coca-Cola on operating income for fiscal 2024.", "Not enough evidence"),
                            ("How much debt did Apple have at the end of fiscal 2025?", "More than one reading"),
                            ("What are NVIDIA's main competitive risks?", "Not settled by rule")):
        ask(page, question)
        expect(answer).to_contain_text(state, timeout=15_000)
    assert not page.problems


def test_everyday_wording_gets_lines_to_choose_from(page, address):
    page.goto(address)
    ask(page, "How much did Microsoft spend on R&D in fiscal 2025?")
    answer = page.locator("#ask-out .answer")
    expect(answer).to_contain_text("Did you mean one of these", timeout=LOAD_MS)
    assert not [v for v in Axe().run(page, options={"runOnly": ["wcag2a", "wcag2aa"]}).response["violations"]]
    answer.get_by_role("button", name="Research and development").click()
    expect(answer).to_contain_text("Verified figures", timeout=15_000)
    expect(answer).to_contain_text("$32,488 million")
    ask(page, "How much did Microsoft spend on R&D in fiscal 2025?")
    answer.get_by_label("Or any other line").select_option(label="Total assets")
    answer.get_by_role("button", name="Show this figure").click()
    expect(answer).to_contain_text("total assets", timeout=15_000)
    assert not page.problems


def test_a_shared_link_fills_in_the_question_and_waits(page, address):
    page.goto(address + "#ask=What%20was%20Apple%27s%20net%20income%20in%20fiscal%202025%3F")
    expect(page.locator("#ask-q")).to_have_value("What was Apple's net income in fiscal 2025?")
    expect(page.locator("#ask-status")).to_contain_text("Press Ask")
    assert page.locator("#ask-out .answer").count() == 0


def test_a_blocked_download_leaves_the_recorded_answers(page, address):
    page.context.route("**/pyodide/**", lambda route: route.abort())
    page.goto(address)
    ask(page, "What was Apple's net income in fiscal 2025?")
    expect(page.locator("#ask-status")).to_contain_text("did not start", timeout=30_000)
    expect(page.locator("#contrast")).to_contain_text("Recorded, not live")
    expect(page.locator("#ask-go")).to_be_enabled()


@pytest.mark.parametrize("width, scheme", [(375, "light"), (375, "dark"), (1280, "light"), (1280, "dark")])
def test_layout_and_accessibility(browser, address, width, scheme):
    page = browser.new_page(viewport={"width": width, "height": 800}, color_scheme=scheme)
    page.goto(address)
    expect(page.locator("#contrast .answer").first).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    found = [(v["id"], v["impact"], [n["html"][:120] for n in v["nodes"][:3]]) for v in Axe().run(page).response["violations"]]
    page.close()
    assert not found
