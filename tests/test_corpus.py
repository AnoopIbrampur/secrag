import gzip
import json

import pytest
import requests

from secrag import corpus

CIK = "0000000001"
OLD_PAGE = f"CIK{CIK}-submissions-001.json"


def doc(year, extra=""):
    return f"""<html><body><div style="display:none"><ix:header><ix:hidden>
    <ix:nonNumeric name="dei:DocumentFiscalYearFocus">{year}</ix:nonNumeric>
    </ix:hidden></ix:header></div>
    <p><ix:nonNumeric name="dei:DocumentPeriodEndDate">December&#160;31,
    <span>{year}</span></ix:nonNumeric>{extra}</p></body></html>""".encode()


def columns(*rows):
    keys = ("form", "filingDate", "accessionNumber", "primaryDocument", "reportDate")
    return {k: [r[i] for r in rows] for i, k in enumerate(keys)}


def filing(year, form="10-K"):
    return (form, f"{year + 1}-02-01", f"0000000001-{year % 100}-{form[-1]}", f"d{year}.htm",
            f"{year}-12-31")


class Response:
    def __init__(self, status, content=b""):
        self.status_code, self.content = status, content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class Session:
    """Serves canned bodies by URL suffix; ``fail`` queues status codes first."""

    def __init__(self, routes, fail=None):
        self.routes, self.fail, self.calls = routes, fail or {}, []

    def get(self, url, headers=None, timeout=None):
        assert headers["User-Agent"] and timeout == 30
        self.calls.append(url)
        name = url.rsplit("/", 1)[1]
        if self.fail.get(name):
            return Response(self.fail[name].pop(0))
        return Response(200, self.routes[name])


def routes(recent, older=None):
    subs = {"name": "Test Co", "filings": {"recent": columns(*recent), "files": []}}
    out = {"company_tickers.json": json.dumps(
        {"0": {"cik_str": 1, "ticker": "TST", "title": "Test Co"}}).encode()}
    if older:
        subs["filings"]["files"] = [{"name": OLD_PAGE, "filingTo": "2022-12-31"}]
        out[OLD_PAGE] = json.dumps(columns(*older)).encode()
    out[f"CIK{CIK}.json"] = json.dumps(subs).encode()
    for row in list(recent) + list(older or []):
        year = int(row[4][:4])
        out[row[3]] = doc(year)
    return out


@pytest.fixture
def root(tmp_path):
    (tmp_path / "corpus").mkdir()
    (tmp_path / "corpus" / "companies.json").write_text(json.dumps({
        "forms": ["10-K"], "filings_per_company": 3,
        "companies": [{"ticker": "TST", "sector": "Test"}]}))
    return tmp_path


def run(root, session, today="2026-01-01"):
    client = corpus.Client(session=session, sleep=lambda s: None)
    return corpus.update(root=root, client=client, today=today)


def manifest_bytes(root):
    return (root / "corpus" / "manifest.json").read_bytes()


THREE = [filing(2025), filing(2024), filing(2023)]


def test_update_then_second_update_makes_no_http_calls(root):
    first = Session(routes([filing(2025, "10-K/A"), *THREE]))
    assert run(root, first)["downloaded"] == 3
    before = manifest_bytes(root)
    second = Session({})
    counts = run(root, second, today="2027-01-01")
    assert second.calls == [] and counts["requests"] == 0
    assert (counts["downloaded"], counts["skipped"], counts["failed"]) == (0, 3, 0)
    assert manifest_bytes(root) == before
    entries = json.loads(before)["filings"]
    assert [e["filing_id"] for e in entries] == ["TST-FY2023", "TST-FY2024", "TST-FY2025"]
    assert entries[0]["period_end"] == "2023-12-31"
    assert entries[0]["raw_path"].startswith("data/raw/")
    assert corpus.verify(root) == 0


def test_changed_bytes_are_detected_and_redownloaded(root):
    run(root, Session(routes(THREE)))
    path = root / corpus.raw_relpath(THREE[0][2])
    path.write_bytes(gzip.compress(b"tampered", mtime=0))
    assert corpus.verify(root) == 1
    session = Session(routes(THREE))
    assert run(root, session, today="2027-01-01")["downloaded"] == 1
    assert len(session.calls) == 1
    assert corpus.verify(root) == 0
    assert {e["retrieved"] for e in corpus.load_manifest(root)["filings"]} == {"2026-01-01"}
    path.write_bytes(b"not gzip")
    assert corpus.verify(root) == 1


def test_pages_into_older_filings(root):
    session = Session(routes([filing(2025)], older=[filing(2024), filing(2023), filing(2022)]))
    assert run(root, session)["downloaded"] == 3
    assert any(url.endswith(OLD_PAGE) for url in session.calls)
    again = Session({})
    run(root, again)
    assert again.calls == []


def test_retries_503_then_succeeds(root):
    session = Session(routes(THREE), fail={"d2025.htm": [503, 429]})
    counts = run(root, session)
    assert counts["failed"] == 0 and counts["downloaded"] == 3
    assert sum(url.endswith("d2025.htm") for url in session.calls) == 3


def test_retries_are_bounded(root):
    session = Session(routes(THREE), fail={"d2025.htm": [503] * 10})
    assert run(root, session)["failed"] == 1
    assert sum(url.endswith("d2025.htm") for url in session.calls) == 4
    bad = [e for e in corpus.load_manifest(root)["filings"] if e["status"] == "error"]
    assert bad[0]["filing_id"] == "TST-FY2025" and bad[0]["raw_sha256"] is None


def test_failed_redownload_keeps_the_pinned_record(root):
    run(root, Session(routes(THREE)))
    before = manifest_bytes(root)
    (root / corpus.raw_relpath(THREE[0][2])).unlink()
    counts = run(root, Session(routes(THREE), fail={"d2025.htm": [503] * 10}), today="2027-01-01")
    assert counts["failed"] == 1
    assert manifest_bytes(root) == before
    assert corpus.verify(root) == 1


def test_403_aborts_without_retry_and_keeps_progress(root):
    session = Session(routes(THREE), fail={"d2024.htm": [403]})
    with pytest.raises(corpus.Forbidden):
        run(root, session)
    assert session.calls[-1].endswith("d2024.htm")
    assert [e["filing_id"] for e in corpus.load_manifest(root)["filings"]] == ["TST-FY2025"]


def test_omission_recorded_for_successor_registrant(root):
    session = Session(routes([filing(2025), ("8-K12B", "2025-07-01", "x", "x.htm", "2025-07-01")]))
    session.routes["x.htm"] = b""
    run(root, session)
    [omission] = corpus.load_manifest(root)["omissions"]
    assert omission["found"] == 1 and "8-K12B" in omission["reason"]


def test_fiscal_year_comes_from_dei_and_odd_values_are_noted():
    fields = corpus.filing_fields(doc(2025).replace(b">2025<", b">2024<", 1), "2025-12-31")
    assert fields["fiscal_year"] == 2024 and "fiscal_year_note" in fields
    missing = corpus.filing_fields(b"<html><body></body></html>", "2025-12-31")
    assert missing["fiscal_year"] == 2025
    assert "fiscal_year_note" in missing and "period_end_note" in missing


def pinned(root, session):
    return corpus.sync(root=root, client=corpus.Client(session=session, sleep=lambda s: None))


def test_cik_override_is_used(root):
    spec = json.loads((root / "corpus" / "companies.json").read_text())
    spec["companies"][0].update(cik="0000000009", note="predecessor")
    (root / "corpus" / "companies.json").write_text(json.dumps(spec))
    served = routes(THREE)
    served["CIK0000000009.json"] = served.pop(f"CIK{CIK}.json")
    session = Session(served)
    assert run(root, session)["downloaded"] == 3
    assert not any(url.endswith(f"CIK{CIK}.json") for url in session.calls)
    assert {e["cik"] for e in corpus.load_manifest(root)["filings"]} == {"0000000009"}


def test_pinned_sync_downloads_exactly_the_manifest(root):
    run(root, Session(routes(THREE)))
    before = manifest_bytes(root)
    for row in THREE:
        (root / corpus.raw_relpath(row[2])).unlink()
    # A newer filing exists upstream, but sync never looks at listings.
    session = Session(routes([filing(2026), *THREE]))
    assert pinned(root, session)["downloaded"] == 3
    assert sorted(u.rsplit("/", 1)[1] for u in session.calls) == ["d2023.htm", "d2024.htm", "d2025.htm"]
    assert manifest_bytes(root) == before and corpus.verify(root) == 0
    again = Session({})
    assert pinned(root, again)["skipped"] == 3 and again.calls == []


def test_pinned_sync_fails_on_changed_upstream_bytes(root, capsys):
    run(root, Session(routes(THREE)))
    before = manifest_bytes(root)
    path = root / corpus.raw_relpath(THREE[0][2])
    path.unlink()
    served = routes(THREE)
    served["d2025.htm"] = b"<html>changed</html>"
    assert pinned(root, Session(served))["failed"] == 1
    assert "SHA256 MISMATCH" in capsys.readouterr().out
    assert not path.exists() and manifest_bytes(root) == before
