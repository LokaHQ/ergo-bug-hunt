"""Grades one patch against a task's hidden tests in a fresh sandbox stack (no model, no Bedrock access).

Steps: apply the patch minus any changes to pre-existing *.test.ts files, copy in the hidden test files, run
the hidden test files plus every test file in the scope directory, then compare with the baseline run at the
parent commit (original tests, no patch).

Outcomes:
  fixed                  every target test passes with no regressions
  fixed_with_regression  every target passes, with a regressed assertion or a new suite error
  not_fixed              at least one target lacks a unique passing assertion
  run_error              invalid grading inputs, a patch that did not apply, or a failed test run

Usage:
  uv run grading/grade.py --task 593865104 --baseline
  uv run grading/grade.py --task 593865104 --patch results/smoke/<run>/patch.diff [--out grade.json]
  uv run grading/grade.py --task 593865104 --patch reference --repeat 3   (reference = the task's reference fix)
  uv run grading/grade.py --task 593865104 --patch empty --repeat 3
"""

from __future__ import annotations

import argparse
import codecs
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "harness"))
from run import Stack, baseline_repo, load_task  # noqa: E402

HIDDEN = Path(os.environ.get("ERGO_HIDDEN_DIR", Path.home() / "code" / "aws-ergo-hidden"))
TEST_RE = re.compile(r"\.test\.tsx?$")
RESULTS_VERSION = 2
WORKSPACE = "/workspace/"
VITEST_REPORT = "/tmp/vitest.json"


def hidden_task(task_id: str) -> dict:
    return json.loads((HIDDEN / task_id / "task.json").read_text())


def baseline_files(parent12: str) -> set[str]:
    repo = baseline_repo(parent12)
    out = subprocess.run(["git", "--git-dir", str(repo), "ls-tree", "-rz", "--name-only", "HEAD"],
                         check=True, capture_output=True).stdout
    return set(os.fsdecode(out).split("\0")) - {""}


def unquote_git_path(path: str) -> str:
    if path.startswith('"') and path.endswith('"'):
        return os.fsdecode(codecs.escape_decode(os.fsencode(path[1:-1]))[0])
    return path


def patch_source(section: str) -> str | None:
    header, _, body = section.partition("\n")
    if not header.startswith("diff --git "):
        return None
    # The extended headers delimit paths even when an unquoted filename contains " b/".
    for line in body.split("\n"):
        if line.startswith(("rename from ", "copy from ")):
            return unquote_git_path(line.split(" ", 2)[2])
        if line.startswith("--- "):
            path = unquote_git_path(line[4:].split("\t", 1)[0])
            if path.startswith("a/"):
                return path[2:]
            break
        if line.startswith(("@@", "GIT binary patch", "Binary files ")):
            break
    # Mode-only and binary changes have no --- header. Git repeats the path on both sides.
    same = re.fullmatch(r'diff --git (?:a/(.+) b/\1|"a/(.+)" "b/\2")', header)
    if same:
        return same[1] if same[1] is not None else unquote_git_path(f'"{same[2]}"')
    return None


def filter_patch(patch: str, existing: set[str]) -> tuple[str, list[str]]:
    """Drop the sections of a git patch that touch pre-existing test files (the grader restores those)."""
    sections = re.split(r"(?m)^(?=diff --git )", patch)
    kept, dropped = [], []
    for sec in sections:
        source = patch_source(sec)
        if source is not None and source in existing and TEST_RE.search(source):
            dropped.append(source)
            continue
        kept.append(sec)
    return "".join(kept), dropped


# Some Medplum tests put a run-dependent value in their name: a random UUID (test.each over generated emails),
# a random fuzz seed ("with seed=-848416045") or a millisecond timestamp ("_=1796751040531"), so the same test
# gets a new name every run. Normalization is a fallback for matching those titles across runs.
UUID_RE = re.compile(r"(?<![0-9a-z])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-z])", re.I)
SEED_RE = re.compile(r"\bseed=-?[0-9]+(?!\w)")
MS_RE = re.compile(r"(?<!\w)(_=)1[0-9]{12}(?!\w)")


def norm_key(key: str) -> str:
    return MS_RE.sub(r"\1<ms>", SEED_RE.sub("seed=<n>", UUID_RE.sub("<uuid>", key)))


def result_path(path: str) -> str:
    # Keep a literal "::" in a file name distinct from the assertion separator.
    return path.replace("%", "%25").replace(":", "%3A")


def parse_vitest(report: dict, expected_files: set[str] | None = None) -> dict[str, str | list[str]]:
    """Collect requested suites using raw 'path::title' assertion keys and plain path error keys."""
    if not isinstance(report, dict) or not isinstance(report.get("testResults"), list):
        raise ValueError("expected a testResults array")
    results: dict[str, str | list[str]] = {}
    for f in report["testResults"]:
        if not isinstance(f, dict) or not isinstance(f.get("name"), str):
            raise ValueError("expected a suite with a file name")
        if not f["name"].startswith(WORKSPACE):
            raise ValueError(f"suite outside {WORKSPACE}: {f['name']}")
        path = f["name"].removeprefix(WORKSPACE)
        assertions = f.get("assertionResults")
        message = f.get("message")
        if (not path or not isinstance(assertions, list) or not isinstance(f.get("status"), str)
                or (message is not None and not isinstance(message, str))):
            raise ValueError(f"invalid suite result for {path}")
        # Vitest's positional file filters match substrings.
        if expected_files is not None and path not in expected_files:
            continue
        file_key = result_path(path)
        has_failed_assertion = False
        for a in assertions:
            if not isinstance(a, dict):
                raise ValueError(f"invalid assertion for {path}")
            title = a.get("fullName") or a.get("title")
            status = a.get("status", "unknown")
            if not isinstance(title, str) or not title or not isinstance(status, str):
                raise ValueError(f"invalid assertion for {path}")
            key = f"{file_key}::{title}"
            previous = results.get(key)
            if isinstance(previous, list):
                previous.append(status)
            else:
                results[key] = status if previous is None else [previous, status]
            has_failed_assertion |= status == "failed"
        # Vitest's suite message comes from file-level errors, separately from assertion failures.
        if f["status"] == "failed" and (message or not has_failed_assertion):
            results[file_key] = "failed"
    return results


def run_tests(task: dict, hidden: dict, patch_text: str | None, use_hidden: bool, label: str) -> dict:
    parent12 = task["parent12"]
    existing = baseline_files(parent12)
    scope = task["scope"]
    scope_dirs = [d.strip() for d in scope.split(",")]  # a pilot scope can list several directories
    scope_tests = sorted(p for p in existing if any(p.startswith(d + "/") for d in scope_dirs) and TEST_RE.search(p))
    files = sorted(set(scope_tests) | (set(hidden["hidden_test_files"]) if use_hidden else set()))
    by_pkg: dict[str, list[str]] = {}  # vitest runs once per package, e.g. packages/server
    for f in files:
        pkg = "/".join(f.split("/")[:2])
        by_pkg.setdefault(pkg, []).append(f[len(pkg) + 1 :])

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dt%H%M%S%f")
    stack = Stack(f"grade-{task['id']}-{stamp}", f"ergo-medplum:{parent12}", parent12, None)
    result: dict = {"label": label, "test_files": files, "dropped_test_changes": [],
                    "results_version": RESULTS_VERSION}
    try:
        stack.up()
        if patch_text:
            filtered, dropped = filter_patch(patch_text, existing)
            result["dropped_test_changes"] = dropped
            if filtered.strip():
                with tempfile.NamedTemporaryFile("w", suffix=".patch", delete=False) as tf:
                    tf.write(filtered)
                stack.run("cp", tf.name, "agent:/tmp/agent.patch", capture_output=True)
                os.unlink(tf.name)
                ap = stack.exec("git", "apply", "--whitespace=nowarn", "/tmp/agent.patch", check=False, capture_output=True, text=True)
                if ap.returncode != 0:
                    result.update(outcome="run_error", error=f"git apply failed: {ap.stderr.strip()[:2000]}")
                    return result
        if use_hidden:
            for rel_path in hidden["hidden_test_files"]:
                stack.run("cp", str(HIDDEN / task["id"] / rel_path), f"agent:/workspace/{rel_path}", capture_output=True)
        t0 = time.monotonic()
        result["results"], exits = {}, {}
        for pkg, rel in by_pkg.items():
            cleanup = stack.exec("rm", "-f", VITEST_REPORT, check=False, capture_output=True, text=True)
            if cleanup.returncode != 0:
                result.update(outcome="run_error", error=f"cannot clear vitest report for {pkg}",
                              stderr_tail=cleanup.stderr[-3000:])
                return result
            try:
                r = stack.run(
                    "exec", "-T", "-w", f"/workspace/{pkg}", "agent",
                    "npx", "vitest", "run", *rel, "--reporter=json", f"--outputFile={VITEST_REPORT}",
                    check=False, capture_output=True, text=True, timeout=1800,
                )
            except subprocess.TimeoutExpired as exc:
                stderr = exc.stderr or ""
                if isinstance(stderr, bytes):
                    stderr = stderr.decode(errors="replace")
                result.update(outcome="run_error", error=f"vitest timed out for {pkg} after {exc.timeout}s",
                              stderr_tail=stderr[-3000:])
                return result
            exits[pkg] = r.returncode
            try:
                rep = stack.exec("cat", VITEST_REPORT, check=False, capture_output=True, text=True)
                if rep.returncode != 0 or not rep.stdout.strip():
                    result.update(outcome="run_error", error=f"no vitest report for {pkg}",
                                  stderr_tail=r.stderr[-3000:])
                    return result
                result["results"].update(parse_vitest(json.loads(rep.stdout), {f"{pkg}/{p}" for p in rel}))
            except (ValueError, RecursionError) as exc:
                result.update(outcome="run_error", error=f"invalid vitest report for {pkg}: {exc}",
                              stderr_tail=r.stderr[-3000:])
                return result
        result["test_seconds"] = round(time.monotonic() - t0, 1)
        result["vitest_exit"] = exits.popitem()[1] if len(exits) == 1 else exits
        return result
    finally:
        stack.down()


def statuses(value: str | list[str]) -> list[str]:
    return value if isinstance(value, list) else [value]


def status_counts(results: dict[str, str | list[str]]) -> dict[str, int]:
    return dict(Counter(s for value in results.values() for s in statuses(value)))


def grading_input_error(baseline: dict, targets: list[str]) -> str | None:
    if not isinstance(baseline, dict):
        return "invalid baseline record; regenerate the baseline"
    if baseline.get("outcome") == "run_error":
        return f"baseline run failed: {baseline.get('error', 'unknown error')}"
    if baseline.get("results_version") != RESULTS_VERSION:
        return f"incompatible baseline format; regenerate the baseline with results_version {RESULTS_VERSION}"
    base = baseline.get("results")
    if not isinstance(base, dict) or any(
        not statuses(value) or any(not isinstance(s, str) for s in statuses(value))
        for value in base.values()
    ):
        return "invalid baseline results; regenerate the baseline"
    if not targets or any(not isinstance(t, str) or not t.strip() for t in targets):
        return "target_tests must contain nonempty titles"
    return None


def normalized_assertions(results: dict) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for key in results:
        path, sep, title = key.partition("::")
        if sep:
            groups.setdefault(f"{path}::{norm_key(title)}", []).append(key)
    return groups


def classify(graded: dict, baseline: dict, targets: list[str], hidden_files: list[str],
             superseded_tests: tuple[str, ...] | list[str] = ()) -> dict:
    if graded.get("outcome") == "run_error":
        return graded
    if error := grading_input_error(baseline, targets):
        graded.update(outcome="run_error", error=error)
        return graded
    res = graded["results"]
    assertions = [(key.split("::", 1)[1], value) for key, value in res.items() if "::" in key]
    target_status = {}
    for t in targets:
        uses_placeholders = any(token in t for token in ("<uuid>", "seed=<n>", "_=<ms>"))
        hits = [s for title, value in assertions
                if title.endswith(t) or (uses_placeholders and norm_key(title).endswith(t))
                for s in statuses(value)]
        target_status[t] = hits[0] if len(hits) == 1 else ("missing" if not hits else "ambiguous")
    base = baseline["results"]
    base_groups, graded_groups = normalized_assertions(base), normalized_assertions(res)
    hidden_paths = {result_path(path) for path in hidden_files}
    declared = set(superseded_tests)
    superseded, regressions, regressed_files = [], [], set()
    for key, before in base.items():
        path, sep, title = key.partition("::")
        if not sep:
            continue
        after = res.get(key)
        if after is None:
            normalized = f"{path}::{norm_key(title)}"
            candidates = graded_groups.get(normalized, [])
            if len(base_groups[normalized]) == len(candidates) == 1:
                after = res[candidates[0]]
        if after is None and key in declared and path in hidden_paths and path not in res:
            superseded.append(key)
            continue
        if statuses(before).count("passed") > sum(
            s in ("passed", "skipped", "pending") for s in statuses(after or "missing")
        ):
            regressions.append(key)
            regressed_files.add(path)
    # If no assertion already identifies the failed suite, report its file as the regression.
    regressions.extend(path for path in res if "::" not in path and path not in base and path not in regressed_files)
    all_targets_pass = all(s == "passed" for s in target_status.values())
    outcome = ("fixed_with_regression" if regressions else "fixed") if all_targets_pass else "not_fixed"
    graded.update(outcome=outcome, target_status=target_status, regressions=regressions,
                  superseded=superseded, status_counts=status_counts(res))
    return graded


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--baseline", action="store_true")
    g.add_argument("--patch", help="path to a patch, or 'reference' or 'empty'")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--out")
    args = ap.parse_args()

    task = load_task(args.task)
    hidden = hidden_task(args.task)
    base_path = HIDDEN / args.task / "baseline_results.json"

    if args.baseline:
        b = run_tests(task, hidden, None, use_hidden=False, label="baseline")
        base_path.write_text(json.dumps(b, indent=1))
        counts = status_counts(b.get("results", {}))
        print(json.dumps({"baseline": str(base_path), "status_counts": counts, "test_seconds": b.get("test_seconds"), "error": b.get("error")}, indent=1))
        return

    try:
        baseline = json.loads(base_path.read_text())
    except (OSError, ValueError, RecursionError) as exc:
        baseline = {"outcome": "run_error", "error": str(exc)}
    targets = hidden["target_tests"]
    input_error = grading_input_error(baseline, targets)
    patch_text = ""
    if not input_error and args.patch != "empty":
        path = (HIDDEN / args.task / hidden["reference_fix"]) if args.patch == "reference" else Path(args.patch)
        patch_text = path.read_text()

    outcomes = []
    for i in range(args.repeat):
        label = f"{args.patch}#{i + 1}"
        if input_error:
            graded = {"label": label, "outcome": "run_error", "error": input_error}
        else:
            graded = classify(run_tests(task, hidden, patch_text, use_hidden=True, label=label), baseline,
                              targets, hidden["hidden_test_files"], hidden.get("superseded_tests", []))
        graded.pop("results", None) if args.repeat > 1 else None
        outcomes.append(graded)
        print(json.dumps({k: graded.get(k) for k in ("label", "outcome", "target_status", "regressions", "superseded", "status_counts", "test_seconds", "dropped_test_changes", "error")}), flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps(outcomes[0] if args.repeat == 1 else outcomes, indent=1))


if __name__ == "__main__":
    main()
