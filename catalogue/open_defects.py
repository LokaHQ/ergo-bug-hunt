"""Lists, for each task in catalogue/pilot.tsv and each task drawn into catalogue/batch2.tsv, the catalogue's security
defects that touch the task's scope, and marks which ones were open at the task's parent commit: the Stage 1 judge's
list of known defects. The pilot's rows come first and are unchanged by batch 2; a batch 2 task already listed in
pilot.tsv (an excluded or reserve row, with the same parent and scope) keeps its pilot.tsv rows.

A security defect (category AC, AUTH, INT or MIN in catalogue/candidates.tsv) is open at a task's parent when all hold:
  1. its fix commit is not an ancestor of the parent, so it was not yet fixed there;
  2. its fix changes at least one non-test source file inside the task's scope;
  3. the code the fix corrects is present at the parent, by either test:
     - removed lines: the fix removes at least one substantive line (one with a word of 3 or more letters, digits or
       underscores) from those in-scope files, and every substantive line it removes is in the parent's version of
       the same file (status open_removed_lines); or
     - apply: the fix's changes to those in-scope files apply to the parent's tree with `git apply --check`, which
       also covers fixes that only add lines (status open_applies);
     a defect that passes neither is "drifted" and left out;
  4. it was fixed after 2026-10-23, the latest knowledge cutoff among the arms (pilot gate G4), as for task selection.

Mechanical and offline: reads a Medplum clone with full history and leaves it unchanged (a temporary index file is
used for the apply check). Writes catalogue/open_defects.tsv.

Usage: uv run catalogue/open_defects.py [--medplum ~/code/medplum]
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECURITY = {"AC", "AUTH", "INT", "MIN"}
CUTOFF = "2026-10-23"  # fixes on or before this date are excluded (pilot gate G4, results/pilot/gates.md)
TEST_RE = re.compile(r"\.test\.tsx?$")
SUBSTANTIVE = re.compile(r"[A-Za-z0-9_]{3,}")


def rows(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader((line for line in f if not line.startswith("#")), delimiter="\t"))


def git(repo: Path, *args: str, env: dict | None = None, check: bool = True, input: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=check, env=env, input=input)


def source_files(repo: Path, commit: str) -> list[str]:
    """The fix's changed files, without tests, docs and Markdown (the definition scan_medplum_fixes.sh uses)."""
    names = git(repo, "show", "--name-only", "--format=", commit).stdout.split()
    return [n for n in names if not TEST_RE.search(n) and not n.startswith("packages/docs/") and not n.endswith(".md")]


def scope_dirs(scope: str) -> list[str]:
    return [d.strip().rstrip("/") for d in scope.split(",") if d.strip()]


def in_scope(path: str, dirs: list[str]) -> bool:
    return any(path.startswith(d + "/") for d in dirs)


def status(repo: Path, defect: dict, parent: str, dirs: list[str], index: str) -> tuple[str, list[str]]:
    commit = defect["commit"]
    files = [f for f in source_files(repo, commit) if in_scope(f, dirs)]
    if not files:
        return "outside_scope", []
    if git(repo, "merge-base", "--is-ancestor", commit, parent, check=False).returncode == 0:
        return "fixed_before_parent", files
    if defect["date"] <= CUTOFF:
        return "before_cutoff", files
    removed_any, removed_present = False, True
    for f in files:
        diff = git(repo, "diff", "-U0", f"{commit}^", commit, "--", f).stdout
        removed = [l[1:].strip() for l in diff.splitlines() if l.startswith("-") and not l.startswith("---")]
        removed = [l for l in removed if SUBSTANTIVE.search(l)]
        if removed:
            removed_any = True
            have = {l.strip() for l in git(repo, "show", f"{parent}:{f}", check=False).stdout.splitlines()}
            removed_present &= all(l in have for l in removed)
    if removed_any and removed_present:
        return "open_removed_lines", files
    env = {**os.environ, "GIT_INDEX_FILE": index}
    git(repo, "read-tree", parent, env=env)
    diff = git(repo, "diff", f"{commit}^", commit, "--", *files).stdout
    applies = git(repo, "apply", "--cached", "--check", env=env, check=False, input=diff).returncode == 0
    return ("open_applies" if applies else "drifted"), files


def tasks() -> list[dict]:
    """Every pilot.tsv row, then the batch2.tsv rows with status "drawn" that pilot.tsv does not already list."""
    out = rows(ROOT / "catalogue" / "pilot.tsv")
    seen = {t["commit"] for t in out}
    batch2 = ROOT / "catalogue" / "batch2.tsv"
    if batch2.exists():
        out += [t for t in rows(batch2) if t["status"] == "drawn" and t["commit"] not in seen]
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--medplum", default=os.environ.get("ERGO_MEDPLUM_CLONE", str(Path.home() / "code" / "medplum")))
    args = ap.parse_args()
    repo = Path(args.medplum).expanduser()

    defects = [d for d in rows(ROOT / "catalogue" / "candidates.tsv") if d["category"] in SECURITY]
    out_rows = []
    with tempfile.TemporaryDirectory() as tmp:
        index = str(Path(tmp) / "index")
        for task in tasks():
            parent = git(repo, "rev-parse", task["parent"]).stdout.strip()
            dirs = scope_dirs(task["scope"])
            for d in defects:
                st, files = status(repo, d, parent, dirs, index)
                if st == "outside_scope":
                    continue
                out_rows.append({
                    "task": task["commit"], "defect": d["commit"], "category": d["category"], "status": st,
                    "target": "yes" if d["commit"] == task["commit"] else "no", "fix_date": d["date"],
                    "in_scope_files": ";".join(files), "subject": d["subject"],
                })
            target = [r for r in out_rows if r["task"] == task["commit"] and r["target"] == "yes"]
            if not target or not target[0]["status"].startswith("open"):
                raise SystemExit(f"task {task['commit']}: its own fix is not open at its parent ({target[0]['status'] if target else 'not listed'})")

    path = ROOT / "catalogue" / "open_defects.tsv"
    with open(path, "w", newline="") as f:
        f.write("# Generated by catalogue/open_defects.py: security defects (candidates.tsv) touching each pilot.tsv task's scope; "
                "a status starting with 'open' marks one of the Stage 1 judge's known defects for that task\n")
        if len(tasks()) > len(rows(ROOT / "catalogue" / "pilot.tsv")):
            f.write("# After the pilot.tsv tasks: the Stage 1 batch 2 tasks (batch2.tsv, status drawn) that pilot.tsv does not list\n")
        w = csv.DictWriter(f, fieldnames=list(out_rows[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out_rows)
    by_task: dict[str, list[str]] = {}
    for r in out_rows:
        if r["status"].startswith("open"):
            by_task.setdefault(r["task"], []).append(r["defect"])
    for task in tasks():
        print(f"{task['commit']}  {task['status'][:18]:18}  open {len(by_task.get(task['commit'], [])):2}  {task['scope']}")
    print(f"wrote {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
