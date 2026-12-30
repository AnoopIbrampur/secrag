"""Get the held-out filings and give each system its own checkout with only those filings in it.

    SEC_USER_AGENT="name address" python -m eval.heldout.build download --root ROOT
    python -m eval.heldout.build checkouts --root ROOT --passages COMMIT --facts COMMIT

ROOT/corpus/companies.json lists the companies. `download` needs a contact address given on the command line, because the
SEC asks for one and the address goes out with every request. `checkouts` makes ROOT/passages and ROOT/facts, puts the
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

from secrag import corpus

REPO = Path(__file__).resolve().parents[2]


def download(root: Path) -> dict:
    agent = os.environ.get("SEC_USER_AGENT", "")
    if "@" not in agent or "example." in agent:
        raise SystemExit("give a contact address in SEC_USER_AGENT for this command")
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
    for file in ("manifest.json", "companies.json"):
        shutil.copy(root / "corpus" / file, folder / "corpus" / file)
    _link(folder / "data" / "raw", root / "data" / "raw")
    _link(folder / "data" / "index" / "_cache", root / "data" / "embeddings")
    return folder


def _run(folder: Path, *module: str) -> None:
    env = {k: v for k, v in os.environ.items() if k != "SEC_USER_AGENT"}
    subprocess.run([sys.executable, "-m", *module], cwd=folder, env={**env, "PYTHONPATH": str(folder / "src"), "HF_HUB_OFFLINE": "1"}, check=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["download", "checkouts"])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--passages")
    parser.add_argument("--facts")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.step == "download":
        print(json.dumps(download(root), indent=1))
        return
    if not (args.passages and args.facts):
        parser.error("checkouts needs --passages and --facts")
    if corpus.verify(root):
        raise SystemExit("some filings are missing or damaged")
    for name, commit in (("passages", args.passages), ("facts", args.facts)):
        folder = checkout(root, name, commit)
        _run(folder, "secrag.store", "build", "--variant", "v2u")
        if name == "facts":
            _run(folder, "secrag.factstore", "build")
        print(name, "ready at", folder, flush=True)


if __name__ == "__main__":
    main()
