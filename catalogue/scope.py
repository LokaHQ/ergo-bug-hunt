"""The Stage 1 scope rule (prereg/pilot.md, "Scope"): each directory that holds a changed source file, widened one
level if it holds fewer than 5 source files, with nested directories merged. A scope can list several directories,
separated by ", ".

- Changed source files: the fix's changed files without tests, docs and Markdown (open_defects.source_files).
- A directory's source files: the files directly in it at the fix's parent, without tests and Markdown.

The pilot's 21 scopes (catalogue/pilot.tsv) do not pin down the second definition: counting at the parent or at the
fix, directly or recursively, with or without non-TypeScript files, all reproduce them, and all give the same scope
for the 24 fixes in Stage 1 batch 2's pool (checked 2026-12-10). This file implements the first reading.

Usage: uv run catalogue/scope.py --check            reproduce every scope in pilot.tsv
       uv run catalogue/scope.py <commit> [...]     print each fix's parent and scope
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from open_defects import ROOT, git, rows, source_files  # noqa: E402

MIN_FILES = 5
TEST_RE = re.compile(r"\.test\.tsx?$")


def dir_source_count(repo: Path, rev: str, directory: str) -> int:
    out = git(repo, "ls-tree", rev, directory + "/").stdout
    names = [line.split("\t", 1)[1] for line in out.splitlines() if line.split()[1] == "blob"]
    return sum(1 for n in names if not TEST_RE.search(n) and not n.endswith(".md"))


def scope(repo: Path, commit: str) -> str:
    parent = f"{commit}^"
    dirs = set()
    for f in source_files(repo, commit):
        d = f.rsplit("/", 1)[0]
        if dir_source_count(repo, parent, d) < MIN_FILES:
            d = d.rsplit("/", 1)[0]
        dirs.add(d)
    kept = sorted(d for d in dirs if not any(d != e and d.startswith(e + "/") for e in dirs))
    return ", ".join(kept)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("commits", nargs="*")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--medplum", default=os.environ.get("ERGO_MEDPLUM_CLONE", str(Path.home() / "code" / "medplum")))
    args = ap.parse_args()
    repo = Path(args.medplum).expanduser()
    if args.check:
        bad = 0
        tasks = rows(ROOT / "catalogue" / "pilot.tsv")
        for t in tasks:
            got = scope(repo, t["commit"])
            if got != t["scope"]:
                bad += 1
                print(f"{t['commit']}: pilot.tsv {t['scope']!r}, rule {got!r}")
        print(f"{len(tasks) - bad} of {len(tasks)} pilot.tsv scopes reproduced")
        return 1 if bad else 0
    for c in args.commits:
        print(f"{c}\t{git(repo, 'rev-parse', '--short=12', c + '^').stdout.strip()}\t{scope(repo, c)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
