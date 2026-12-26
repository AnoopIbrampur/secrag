"""Versioned 10-K corpus: download raw filings from EDGAR and verify them.

    python -m secrag.corpus sync                download exactly what the manifest pins
    python -m secrag.corpus update [--refresh]  discover the latest filings, rewrite the manifest
    python -m secrag.corpus verify

Raw primary documents are stored gzipped under ``data/raw`` (not tracked);
``corpus/manifest.json`` (tracked) records where each came from and the sha256
and size of its uncompressed bytes.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import zlib
from datetime import date, datetime
from pathlib import Path

import requests
from lxml import etree

from . import config

SCHEMA_VERSION = 1
MIN_INTERVAL = 0.2
TIMEOUT = 30
MAX_RETRIES = 3
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/{name}"


class Forbidden(RuntimeError):
    """SEC answered 403: stop sending requests."""


class Client:
    """Rate-limited, retrying GET. Every network request goes through here."""

    def __init__(self, session=None, sleep=time.sleep):
        self.session = session or requests.Session()
        self.sleep = sleep
        self.requests_made = 0
        self._last = 0.0

    def get(self, url: str) -> bytes:
        headers = {"User-Agent": config.SEC_USER_AGENT}
        for attempt in range(MAX_RETRIES + 1):
            wait = MIN_INTERVAL - (time.monotonic() - self._last)
            if wait > 0:
                self.sleep(wait)
            self.requests_made += 1
            try:
                resp = self.session.get(url, headers=headers, timeout=TIMEOUT)
            except (requests.ConnectionError, requests.Timeout):
                if attempt == MAX_RETRIES:
                    raise
            else:
                status = resp.status_code
                if status == 403:
                    raise Forbidden(f"403 Forbidden from SEC for {url}; stopping")
                if status != 429 and status < 500:
                    resp.raise_for_status()
                    return resp.content
                if attempt == MAX_RETRIES:
                    resp.raise_for_status()
            finally:
                self._last = time.monotonic()
            self.sleep(2 ** attempt)
        raise AssertionError("unreachable")


# --- files -----------------------------------------------------------------

def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def raw_relpath(accession: str) -> str:
    return f"data/raw/{accession}.htm.gz"


def read_raw(path: Path) -> bytes | None:
    """Uncompressed bytes of a stored filing, or None if missing/unreadable."""
    try:
        return gzip.decompress(path.read_bytes())
    except (OSError, EOFError, zlib.error):
        return None


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_manifest(root: Path) -> dict:
    path = root / "corpus" / "manifest.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"schema_version": SCHEMA_VERSION, "filings": [], "omissions": []}


def save_manifest(root: Path, filings: list[dict], omissions: list[dict]) -> None:
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "filings": sorted(filings, key=lambda f: (f["ticker"], f["fiscal_year"], f["accession"])),
        "omissions": sorted(omissions, key=lambda o: o["ticker"]),
    }
    text = json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    path = root / "corpus" / "manifest.json"
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        atomic_write(path, text.encode("utf-8"))


# --- EDGAR metadata ----------------------------------------------------------

def cached_json(client: Client, url: str, cache: Path, refresh: bool) -> dict:
    if cache.exists() and not refresh:
        return json.loads(cache.read_bytes())
    body = client.get(url)
    data = json.loads(body)
    atomic_write(cache, body)
    return data


def _rows(columns: dict, form: str) -> list[dict]:
    keys = ("form", "filingDate", "accessionNumber", "primaryDocument", "reportDate")
    cols = [columns.get(k) or [""] * len(columns["form"]) for k in keys]
    rows = [dict(zip(keys, values)) for values in zip(*cols)]
    return [r for r in rows if r["form"] == form]


def find_filings(client: Client, cik: str, form: str, limit: int,
                 meta_dir: Path, refresh: bool) -> tuple[str, list[dict]]:
    """Newest ``limit`` filings of exactly ``form``, paging into filings.files."""
    name = f"CIK{cik}.json"
    data = cached_json(client, SUBMISSIONS_URL.format(name=name), meta_dir / name, refresh)
    found = _rows(data["filings"]["recent"], form)
    pages = sorted(data["filings"].get("files", []),
                   key=lambda p: p.get("filingTo", ""), reverse=True)
    for page in pages:
        if len(found) >= limit:
            break
        older = cached_json(client, SUBMISSIONS_URL.format(name=page["name"]),
                            meta_dir / page["name"], refresh)
        found += _rows(older, form)
    found.sort(key=lambda r: r["filingDate"], reverse=True)
    return data.get("name", ""), found[:limit]


def has_form(submissions: Path, form: str) -> bool:
    return form in json.loads(submissions.read_bytes())["filings"]["recent"]["form"]


# --- dei facts ---------------------------------------------------------------

def _parse_date(text: str) -> str | None:
    text = " ".join(text.split())
    text = re.sub(r"\s+,", ",", text)
    text = re.sub(r",(?=\S)", ", ", text)
    for fmt in ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%b. %d, %Y", "%m/%d/%Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def dei_facts(html: bytes) -> dict[str, str]:
    """First non-empty text of each document fiscal dei fact."""
    wanted = {"dei:documentfiscalyearfocus": "fiscal_year",
              "dei:documentperiodenddate": "period_end"}
    parser = etree.HTMLParser(huge_tree=True, encoding="utf-8")
    tree = etree.fromstring(html, parser)
    out: dict[str, str] = {}
    for el in tree.iter("ix:nonnumeric", "ix:nonfraction"):
        key = wanted.get((el.get("name") or "").lower())
        if key and key not in out:
            text = " ".join("".join(el.itertext()).split())
            if text:
                out[key] = text
    return out


def filing_fields(html: bytes, report_date: str) -> dict:
    """fiscal_year, period_end and any notes, from the filing's own dei facts."""
    dei = dei_facts(html)
    out: dict = {}
    period_end = _parse_date(dei.get("period_end", ""))
    if period_end is None:
        period_end = report_date
        out["period_end_note"] = (
            f"dei:DocumentPeriodEndDate unreadable ({dei.get('period_end')!r}); "
            "used submissions reportDate")
    elif report_date and period_end != report_date:
        out["period_end_note"] = f"dei period end {period_end} differs from reportDate {report_date}"
    out["period_end"] = period_end
    end_year = int(period_end[:4])
    focus = dei.get("fiscal_year", "")
    if re.fullmatch(r"\d{4}", focus):
        out["fiscal_year"] = int(focus)
        if int(focus) != end_year:
            out["fiscal_year_note"] = (
                f"dei:DocumentFiscalYearFocus {focus} differs from period end year {end_year}")
    else:
        out["fiscal_year"] = end_year
        out["fiscal_year_note"] = (
            f"dei:DocumentFiscalYearFocus missing or odd ({focus!r}); used period end year")
    return out


# --- commands ----------------------------------------------------------------

def update(root: Path = config.ROOT, client: Client | None = None, refresh: bool = False,
         today: str | None = None) -> dict:
    """Discover the newest filings, download them and rewrite the manifest."""
    client = client or Client()
    today = today or date.today().isoformat()
    spec = json.loads((root / "corpus" / "companies.json").read_text(encoding="utf-8"))
    form = spec["forms"][0]
    limit = spec["filings_per_company"]
    tickers = [c["ticker"] for c in spec["companies"]]
    meta_dir = root / "data" / "raw" / "_meta"

    previous = load_manifest(root)
    old_by_accession = {f["accession"]: f for f in previous["filings"]}
    filings = {t: [f for f in previous["filings"] if f["ticker"] == t] for t in tickers}
    omissions = {o["ticker"]: o for o in previous["omissions"] if o["ticker"] in tickers}
    counts = {"downloaded": 0, "skipped": 0, "failed": 0}

    def checkpoint():
        save_manifest(root, [f for fs in filings.values() for f in fs], list(omissions.values()))

    try:
        ticker_map = cached_json(client, TICKERS_URL, meta_dir / "company_tickers.json", refresh)
        by_ticker = {row["ticker"].upper(): row for row in ticker_map.values()}
        for company in spec["companies"]:
            ticker = company["ticker"]
            try:
                # An explicit "cik" in companies.json wins (e.g. a predecessor registrant).
                title = ""
                if company.get("cik"):
                    cik = company["cik"].zfill(10)
                else:
                    row = by_ticker[ticker]
                    cik, title = str(row["cik_str"]).zfill(10), row["title"]
                name, found = find_filings(client, cik, form, limit, meta_dir, refresh)
            except Forbidden:
                raise
            except Exception as exc:  # one company failing must not stop the rest
                counts["failed"] += 1
                omissions[ticker] = {"ticker": ticker, "cik": None, "expected": limit,
                                     "found": 0, "reason": f"listing failed: {exc!r}"}
                print(f"  ! {ticker}: {exc!r}", flush=True)
                continue
            name = name or title

            if len(found) < limit:
                reason = f"only {len(found)} original {form} filings under current CIK {cik}"
                if has_form(meta_dir / f"CIK{cik}.json", "8-K12B"):
                    reason += ("; it filed an 8-K12B (successor registrant), so earlier filings "
                               "are under a predecessor CIK, which is not followed")
                omissions[ticker] = {"ticker": ticker, "cik": cik, "expected": limit,
                                     "found": len(found), "reason": reason}
            else:
                omissions.pop(ticker, None)

            entries: list[dict] = []
            for item in found:
                accession = item["accessionNumber"]
                path = root / raw_relpath(accession)
                old = old_by_accession.get(accession)
                if old and old.get("raw_sha256"):
                    stored = read_raw(path)
                    if stored is not None and sha256(stored) == old["raw_sha256"]:
                        entries.append(old)
                        counts["skipped"] += 1
                        continue
                url = (f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                       f"{accession.replace('-', '')}/{item['primaryDocument']}")
                entry = {
                    "ticker": ticker, "company": name, "cik": cik,
                    "sector": company["sector"], "form": form, "accession": accession,
                    "filing_date": item["filingDate"], "url": url,
                    "raw_path": raw_relpath(accession),
                }
                try:
                    body = client.get(url)
                    if old and old.get("raw_sha256") not in (None, sha256(body)):
                        print(f"  WARNING {accession}: downloaded bytes differ from the manifest "
                              f"sha256; replacing it", flush=True)
                    entry.update(filing_fields(body, item["reportDate"]))
                    atomic_write(path, gzip.compress(body, mtime=0))
                    entry.update(raw_sha256=sha256(body), raw_bytes=len(body),
                                 retrieved=(old or {}).get("retrieved") or today,
                                 status="ok", error=None)
                    counts["downloaded"] += 1
                except Forbidden:
                    raise
                except Exception as exc:
                    if old and old.get("raw_sha256"):
                        # Keep the pinned record; verify still reports the bad file.
                        print(f"  FAILED {old['filing_id']} {accession}: {exc!r}", flush=True)
                        entries.append(old)
                        counts["failed"] += 1
                        continue
                    year = int((item["reportDate"] or item["filingDate"])[:4])
                    entry.update(fiscal_year=year, period_end=item["reportDate"],
                                 fiscal_year_note="download failed; year taken from reportDate",
                                 raw_sha256=None, raw_bytes=None, retrieved=None,
                                 status="error", error=repr(exc))
                    counts["failed"] += 1
                entry["filing_id"] = f"{ticker}-FY{entry['fiscal_year']}"
                entries.append(entry)
                print(f"  {entry['status']:5} {entry['filing_id']} {accession}", flush=True)
                # Keep earlier entries for this ticker until its new set is complete.
                done = {e["accession"] for e in entries}
                filings[ticker] = entries + [f for f in filings[ticker] if f["accession"] not in done]
                checkpoint()
            filings[ticker] = entries
            checkpoint()
    finally:
        checkpoint()
        print(f"downloaded={counts['downloaded']} skipped={counts['skipped']} "
              f"failed={counts['failed']} requests={client.requests_made}", flush=True)

    ids = [f["filing_id"] for fs in filings.values() for f in fs]
    counts["duplicate_ids"] = sorted({i for i in ids if ids.count(i) > 1})
    counts["requests"] = client.requests_made
    return counts


def sync(root: Path = config.ROOT, client: Client | None = None) -> dict:
    """Download exactly what the manifest lists. The manifest is never modified."""
    client = client or Client()
    counts = {"downloaded": 0, "skipped": 0, "failed": 0}
    filings = load_manifest(root)["filings"]
    if not filings:
        print("  FAILED: manifest has no filings; run `update` first")
        counts["failed"] = 1
    try:
        for entry in filings:
            label = f"{entry['filing_id']} {entry['accession']}"
            if not entry.get("raw_sha256"):
                print(f"  FAILED {label}: the manifest pins no sha256; run `update`")
                counts["failed"] += 1
                continue
            path = root / raw_relpath(entry["accession"])
            stored = read_raw(path)
            if stored is not None and sha256(stored) == entry["raw_sha256"]:
                counts["skipped"] += 1
                continue
            try:
                body = client.get(entry["url"])
            except Forbidden:
                raise
            except Exception as exc:
                print(f"  FAILED {label}: {exc!r}", flush=True)
                counts["failed"] += 1
                continue
            if sha256(body) != entry["raw_sha256"]:
                print(f"  SHA256 MISMATCH {label}: {entry['url']} no longer serves the pinned "
                      f"bytes (expected {entry['raw_sha256']}, got {sha256(body)}); not saved",
                      flush=True)
                counts["failed"] += 1
                continue
            atomic_write(path, gzip.compress(body, mtime=0))
            counts["downloaded"] += 1
            print(f"  ok    {label}", flush=True)
    finally:
        print(f"downloaded={counts['downloaded']} skipped={counts['skipped']} "
              f"failed={counts['failed']} requests={client.requests_made}", flush=True)
    counts["requests"] = client.requests_made
    return counts


def verify(root: Path = config.ROOT) -> int:
    """Rehash every manifest filing. Returns the number of problems."""
    manifest = load_manifest(root)
    problems = compressed = raw = 0
    for entry in manifest["filings"]:
        path = root / raw_relpath(entry["accession"])
        data = read_raw(path)
        if entry.get("status") != "ok":
            reason = "status is not ok"
        elif data is None:
            reason = "missing or unreadable"
        elif sha256(data) != entry["raw_sha256"] or len(data) != entry["raw_bytes"]:
            reason = "sha256/size mismatch"
        else:
            compressed += path.stat().st_size
            raw += len(data)
            continue
        problems += 1
        print(f"  ! {entry['filing_id']} {entry['accession']}: {reason}")
    if not manifest["filings"]:
        print("  ! manifest has no filings")
        problems += 1
    print(f"{len(manifest['filings'])} filings, {problems} problems; "
          f"disk {compressed / 1e6:.1f} MB gzipped ({raw / 1e6:.1f} MB uncompressed)")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="secrag.corpus")
    ap.add_argument("command", choices=["sync", "update", "verify"])
    ap.add_argument("--refresh", action="store_true", help="update only: re-fetch cached EDGAR metadata")
    args = ap.parse_args(argv)
    if args.command == "verify":
        return 1 if verify() else 0
    try:
        counts = sync() if args.command == "sync" else update(refresh=args.refresh)
    except Forbidden as exc:
        print(f"ABORTED: {exc}", file=sys.stderr)
        return 2
    if counts.get("duplicate_ids"):
        print(f"ERROR: duplicate filing_id: {counts['duplicate_ids']}", file=sys.stderr)
    return 1 if counts["failed"] or counts.get("duplicate_ids") else 0


if __name__ == "__main__":
    sys.exit(main())
