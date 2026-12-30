"""Get the held-out filings and give each system its own checkout with only those filings in it.

    python -m eval.heldout.build download --root ROOT --contact "name address"
    python -m eval.heldout.build checkouts --root ROOT --passages COMMIT --facts COMMIT

ROOT/corpus/companies.json lists the companies and ROOT/corpus/aliases.json the names people use for them. Both files are
copied from this folder if ROOT has none. `download` needs a contact address on the command line and does not take the
one in .env: the SEC asks for one, and it goes out with every request. `checkouts` makes ROOT/passages and ROOT/facts, puts the
filing list and the filings in both, builds the index in each and the facts in the second. The code in them is
exactly the named commit.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from secrag import config, corpus

REPO = Path(__file__).resolve().parents[2]
LISTS = ("companies.json", "aliases.json")
# Run inside each checkout: every name must lead to its company, in every year that has a filing
NAMES = """
import json
from secrag import config, scope
manifest = json.loads(config.MANIFEST_PATH.read_text(encoding="utf-8"))
missed = []
for f in manifest["filings"]:
    for name in scope.aliases()[f["ticker"]]["names"]:
        for question in ("What was {}'s net income in fiscal {}?", "How much were total assets at {} in fiscal {}?", "In fiscal {1}, did {0} pay dividends?"):
            asked = question.format(name, f["fiscal_year"])
            found = scope.resolve(asked, manifest)
            if (found.decision, found.tickers) != ("ok", [f["ticker"]]):
                missed.append(asked)
print(len(manifest["filings"]), "filings,", len(missed), "names not recognised", missed[:3])
raise SystemExit(bool(missed))
"""


def lists(root: Path) -> None:
    (root / "corpus").mkdir(parents=True, exist_ok=True)
    for file in LISTS:
        if not (root / "corpus" / file).exists():
            shutil.copy(Path(__file__).with_name(file), root / "corpus" / file)


def download(root: Path, contact: str | None) -> dict:
    if "@" not in (contact or "") or "example." in contact:
        raise SystemExit("download needs --contact with a real address")
    config.SEC_USER_AGENT = contact
    return corpus.update(root)


def _git(*args) -> str:
    return subprocess.run(["git", "-C", str(REPO), *map(str, args)], check=True, capture_output=True, text=True).stdout.strip()


def _link(at: Path, to: Path) -> None:
    at.parent.mkdir(parents=True, exist_ok=True)
    to.mkdir(parents=True, exist_ok=True)
    if not at.is_symlink():
        at.symlink_to(to)


def checkout(root: Path, name: str, commit: str) -> Path:
    """A checkout of one commit that sees the held-out filings and nothing of the usual ones."""
    folder, full = root / name, _git("rev-parse", commit)
    if not folder.exists():
        _git("worktree", "add", "--detach", folder, full)
    at = subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    if at != full:
        raise SystemExit(f"{folder} is at {at[:7]}, not {full[:7]}")
    for file in ("manifest.json", *LISTS):
        shutil.copy(root / "corpus" / file, folder / "corpus" / file)
    _link(folder / "data" / "raw", root / "data" / "raw")
    _link(folder / "data" / "index" / "_cache", root / "data" / "embeddings")
    return folder


def _run(folder: Path, *command: str) -> None:
    env = {k: v for k, v in os.environ.items() if k != "SEC_USER_AGENT"}
    subprocess.run([sys.executable, *command], cwd=folder, env={**env, "PYTHONPATH": str(folder / "src"), "HF_HUB_OFFLINE": "1"}, check=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["download", "checkouts"])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--contact")
    parser.add_argument("--passages")
    parser.add_argument("--facts")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    lists(root)
    if args.step == "download":
        print(json.dumps(download(root, args.contact), indent=1))
        return
    if not (args.passages and args.facts):
        parser.error("checkouts needs --passages and --facts")
    if corpus.verify(root):
        raise SystemExit("some filings are missing or damaged")
    for name, commit in (("passages", args.passages), ("facts", args.facts)):
        folder = checkout(root, name, commit)
        _run(folder, "-c", NAMES)
        _run(folder, "-m", "secrag.store", "build", "--variant", "v2u")
        if name == "facts":
            _run(folder, "-m", "secrag.factstore", "build")
        print(name, "ready at", folder, flush=True)


if __name__ == "__main__":
    main()
