"""Writes and checks the Stage 2 bug reports: the judge model writes each one, under grading/report_rubric.md.

For each task:
  1. The judge model (non-contestant) writes the report from the fix commit subject, the reference fix's source
     changes, the target test names and the hidden test files' changes against the parent. It also lists its
     "pinned choices": outcomes the tests accept in only one form, which the report has to state.
  2. Mechanical checks: no file path or file name from the fix or the tests, no commit hash, no issue or pull request
     number, no test name, no identifier-like value (UID, UUID, long number) that a search of the checkout or the
     hidden tests would find; the four bold parts in order; 100 to 250 words.
  3. A separate judge-model call (grading/report_clue_prompt.md), which sees the fix and the tests, lists clues: paths,
     code identifiers, references, the cause, the fix beyond the pinned choices, test mechanics, values copied from
     the tests, checks that need no fix, and correct behavior listed as Observed.
  4. A third call (grading/report_sufficiency_prompt.md) sees the report and the tests but not the fix, so it judges
     the report as the agent reads it. It looks for a plausible fix that follows the report and still fails a target
     test.
  5. If a check fails, the writer revises the report with the problems listed, up to MAX_DRAFTS drafts in all.
Code identifiers from the fix that appear in the report are listed for the owner, not rejected: many are FHIR
elements or OAuth parameters, which the rubric allows. So are the pinned choices.

The regression screen is read from the task's CURATION.md: the reference fix must have graded "fixed, no regressions".

Writes the last draft to catalogue/reports/<task>.md, unfrozen: the runner refuses it until the owner signs it off and
its SHA-256 is added to catalogue/reports/SHA256SUMS. The full record (every draft, check and call; it names hidden
tests) goes to <hidden>/<task>/report_review.json. Claude does not edit reports; a change is a new writer round.

Usage:
  uv run grading/write_reports.py [--task <commit> ...] [--dry-run]   (default: every curated task in pilot.tsv)
--dry-run writes the first writer prompt for each task to the scratch folder given by --out and calls nothing.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "grading"))
from judge_model import JUDGE_MODEL, call, json_object  # noqa: E402

HIDDEN = Path(os.environ.get("ERGO_HIDDEN_DIR", Path.home() / "code" / "aws-ergo-hidden"))
MEDPLUM = Path(os.environ.get("ERGO_MEDPLUM_CLONE", Path.home() / "code" / "medplum"))
REPORTS = ROOT / "catalogue" / "reports"
RUBRIC = ROOT / "grading" / "report_rubric.md"
CLUE_PROMPT = ROOT / "grading" / "report_clue_prompt.md"
SUFFICIENCY_PROMPT = ROOT / "grading" / "report_sufficiency_prompt.md"
MAX_DRAFTS = 3
PARTS = ("Summary", "Steps to reproduce", "Observed", "Expected")
WORDS = (100, 250)
IDENT_RE = re.compile(r"\b(?:[a-z][a-z0-9]*[A-Z][A-Za-z0-9]*|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b")
TITLE_RE = re.compile(r"""\b(?:it|test|describe)(?:\.\w+)?\(\s*(['"`])(.+?)\1""")
# Identifier-like values: dotted numeric IDs such as DICOM UIDs, UUIDs, numbers of five digits or more.
VALUE_RE = re.compile(r"\b\d+(?:\.\d+){3,}\b|\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b|\b\d{5,}\b")


def curated_tasks() -> list[str]:
    with open(ROOT / "catalogue" / "pilot.tsv", newline="") as f:
        rows = csv.DictReader((l for l in f if not l.startswith("#")), delimiter="\t")
        return [r["commit"] for r in rows if r["status"].startswith("curated")]


def inputs(task_id: str) -> dict:
    h = HIDDEN / task_id
    task = json.loads((h / "task.json").read_text())
    fix_diff = (h / task["reference_fix"]).read_text()
    test_diffs = []
    for path in task["hidden_test_files"]:
        before = subprocess.run(["git", "-C", str(MEDPLUM), "show", f"{task['parent_commit']}:{path}"],
                                capture_output=True, text=True).stdout
        after = (h / path).read_text()
        test_diffs.append("".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), f"a/{path}", f"b/{path}")))
    return {"task": task_id, "subject": task["subject"], "fix_diff": fix_diff.strip(), "test_diff": "\n".join(test_diffs).strip(),
            "target_tests": task["target_tests"], "hidden_test_files": task["hidden_test_files"],
            "fix_commit": task["fix_commit"], "parent_commit": task["parent_commit"]}


def render(template: str, inp: dict, report: str | None = None, pinned: list | None = None) -> str:
    out = (template.replace("{subject}", inp["subject"]).replace("{fix_diff}", inp["fix_diff"])
           .replace("{test_diff}", inp["test_diff"]).replace("{target_tests}", json.dumps(inp["target_tests"]))
           .replace("{pinned_choices}", json.dumps(pinned or [])))
    return out.replace("{report}", report) if report is not None else out


def leak_check(report: str, inp: dict) -> dict:
    """hard: text the report must not contain; review: code identifiers from the fix, for the owner to look at."""
    low = report.lower()
    paths = set(inp["hidden_test_files"]) | set(re.findall(r"^diff --git a/(\S+)", inp["fix_diff"], re.M))
    hard = []
    for p in sorted(paths):
        for token in (p, p.rsplit("/", 1)[-1]):
            if token.lower() in low:
                hard.append(f"names the file {token!r}")
    for h in re.findall(r"\b[0-9a-f]{7,40}\b", low):
        if inp["fix_commit"].startswith(h) or inp["parent_commit"].startswith(h):
            hard.append(f"gives a commit hash ({h})")
    for n in re.findall(r"#(\d+)", inp["subject"]):
        if re.search(rf"\b{n}\b", report):
            hard.append(f"gives the pull request number {n}")
    titles = set(inp["target_tests"]) | {m.group(2) for m in TITLE_RE.finditer(inp["test_diff"])}
    for t in sorted(titles):
        if len(t) > 12 and t.lower() in low:
            hard.append(f"quotes the test name {t!r}")
    hidden_tests = "\n".join((HIDDEN / inp["task"] / p).read_text() for p in inp["hidden_test_files"])
    for v in sorted(set(VALUE_RE.findall(report))):
        in_checkout = subprocess.run(["git", "-C", str(MEDPLUM), "grep", "-q", "-F", "-e", v, inp["parent_commit"], "--", "packages"],
                                     capture_output=True).returncode == 0
        if in_checkout or v in hidden_tests:
            hard.append(f"copies the value {v!r}, which a search of the code or the tests finds; use a placeholder")
    changed = "\n".join(l for l in inp["fix_diff"].splitlines() if l[:1] in "+-@" and not l.startswith(("+++", "---")))
    idents = set(IDENT_RE.findall(changed))
    review = sorted(i for i in idents if re.search(rf"\b{re.escape(i)}\b", report))
    return {"hard": hard, "review": review}


def format_check(report: str) -> list[str]:
    problems = []
    positions = []
    for part in PARTS:
        m = re.search(rf"^\*\*{re.escape(part)}\*\*\s*$", report, re.M)
        if not m:
            problems.append(f'the "{part}" part is missing, or its bold label is not on its own line')
        positions.append(m.start() if m else -1)
    if all(p >= 0 for p in positions) and positions != sorted(positions):
        problems.append("the four parts are not in the order Summary, Steps to reproduce, Observed, Expected")
    if not re.search(r"^\s*1\.\s", report, re.M):
        problems.append('"Steps to reproduce" is not a numbered list')
    if re.search(r"^#", report, re.M):
        problems.append("the report uses Markdown headings")
    words = len(re.findall(r"[A-Za-z0-9][\w'./:$-]*", report))
    if not WORDS[0] <= words <= WORDS[1]:
        problems.append(f"the report has {words} words; it must have {WORDS[0]} to {WORDS[1]}")
    return problems


def write(inp: dict, previous: str | None, problems: list[str]) -> tuple[dict | None, dict]:
    prompt = render(RUBRIC.read_text(), inp)
    if previous is not None:
        prompt += ("\n\n## Your previous report\n\n" + previous + "\n\n## Problems to fix\n\n"
                   + "\n".join(f"- {p}" for p in problems)
                   + "\n\nWrite the report again with these problems fixed, following every rule above. Reply with only the JSON object.")
    text, usage, cost = call(prompt, f"report-{inp['task']}")
    reply = json_object(text)
    ok = (reply is not None and isinstance(reply.get("report"), str) and reply["report"].strip()
          and isinstance(reply.get("uncovered_tests"), list) and isinstance(reply.get("pinned_choices"), list))
    return (reply if ok else None), {"call": "write", "usage": usage, "cost_usd": round(cost, 6), "raw": None if ok else text[:2000]}


def clue_check(report: str, inp: dict, pinned: list) -> tuple[dict | None, dict]:
    text, usage, cost = call(render(CLUE_PROMPT.read_text(), inp, report, pinned), f"report-clues-{inp['task']}")
    reply = json_object(text)
    ok = reply is not None and isinstance(reply.get("clues"), list)
    return (reply if ok else None), {"call": "clue_check", "usage": usage, "cost_usd": round(cost, 6), "raw": None if ok else text[:2000]}


def sufficiency_prompt(report: str, inp: dict) -> str:
    """The sufficiency check sees the report and the tests, never the fix."""
    prompt = render(SUFFICIENCY_PROMPT.read_text(), inp, report)
    if inp["fix_diff"] in prompt or inp["subject"] in prompt:
        raise SystemExit(f"{inp['task']}: the sufficiency prompt contains the fix or its subject")
    return prompt


def sufficiency_check(report: str, inp: dict) -> tuple[dict | None, dict]:
    text, usage, cost = call(sufficiency_prompt(report, inp), f"report-sufficiency-{inp['task']}")
    reply = json_object(text)
    ok = reply is not None and reply.get("sufficient") in ("yes", "no", "unclear")
    return (reply if ok else None), {"call": "sufficiency_check", "usage": usage, "cost_usd": round(cost, 6), "raw": None if ok else text[:2000]}


def regression_screen(task_id: str) -> str:
    notes = HIDDEN / task_id / "CURATION.md"
    text = re.sub(r"\s+", " ", notes.read_text()) if notes.exists() else ""
    return "pass" if "reference_fix.patch (fixed, no regressions)" in text else "not recorded"


def run_task(task_id: str) -> dict:
    inp = inputs(task_id)
    record = {"task": task_id, "judge_model": JUDGE_MODEL,
              "rubric_sha256": hashlib.sha256(RUBRIC.read_bytes()).hexdigest(),
              "clue_prompt_sha256": hashlib.sha256(CLUE_PROMPT.read_bytes()).hexdigest(),
              "sufficiency_prompt_sha256": hashlib.sha256(SUFFICIENCY_PROMPT.read_bytes()).hexdigest(),
              "regression_screen": regression_screen(task_id), "drafts": [], "calls": []}
    previous, problems = None, []
    for _ in range(MAX_DRAFTS):
        reply, c = write(inp, previous, problems)
        record["calls"].append(c)
        if reply is None:
            problems = ['your reply was not a JSON object with a non-empty "report" string and "uncovered_tests" and "pinned_choices" lists']
            continue
        report, pinned = reply["report"].strip(), reply["pinned_choices"]
        leaks, fmt = leak_check(report, inp), format_check(report)
        clues, c = clue_check(report, inp, pinned)
        record["calls"].append(c)
        enough, c = sufficiency_check(report, inp)
        record["calls"].append(c)
        draft = {"report": report, "uncovered_tests": reply["uncovered_tests"], "pinned_choices": pinned,
                 "leaks": leaks, "format": fmt, "clue_check": clues, "sufficiency_check": enough}
        record["drafts"].append(draft)
        problems = list(leaks["hard"]) + fmt
        if clues is None:
            problems.append("(the clue check reply could not be read)")
        else:
            problems += [f"{x.get('kind')}: \"{x.get('quote')}\" ({x.get('why')})" for x in clues["clues"]]
        if enough is None:
            problems.append("(the sufficiency check reply could not be read)")
        elif enough["sufficient"] != "yes":
            problems.append(" ".join(x for x in (
                f"a fix that follows the report can still fail {enough.get('failing_test') or 'a target test'}:",
                enough.get("failing_fix") or "", f"The report should state: {enough['missing']}" if enough.get("missing") else "") if x))
        draft["problems"] = problems
        previous = report
        if not problems:
            break
    final = record["drafts"][-1] if record["drafts"] else None
    attention = list(final["problems"]) if final else ["no readable draft"]
    if final and final["uncovered_tests"]:
        attention.append(f"the writer left {len(final['uncovered_tests'])} target test(s) uncovered")
    if final and final["pinned_choices"]:
        attention.append("pinned choices the report states: " + "; ".join(map(str, final["pinned_choices"])))
    if final and final["leaks"]["review"]:
        attention.append("code identifiers from the fix to review: " + ", ".join(final["leaks"]["review"]))
    if record["regression_screen"] != "pass":
        attention.append("regression screen: the reference fix's grade is not recorded in CURATION.md")
    record["status"] = "ready_for_owner" if final and not final["problems"] and not final["uncovered_tests"] else "needs_attention"
    record["attention"] = attention
    record["cost_usd"] = round(sum(c["cost_usd"] for c in record["calls"]), 6)
    if final:
        REPORTS.mkdir(parents=True, exist_ok=True)
        (REPORTS / f"{task_id}.md").write_text(final["report"] + "\n")
        record["report_sha256"] = hashlib.sha256((final["report"] + "\n").encode()).hexdigest()
    (HIDDEN / task_id / "report_review.json").write_text(json.dumps(record, indent=1))
    return record


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", action="append", help="a task commit; repeat for several (default: every curated task)")
    ap.add_argument("--dry-run", action="store_true", help="write the first writer prompt per task and call nothing")
    ap.add_argument("--out", type=Path, help="folder for --dry-run prompts")
    args = ap.parse_args()
    tasks = args.task or curated_tasks()
    if args.dry_run:
        if not args.out:
            ap.error("--dry-run needs --out (prompts name hidden tests, so keep them out of the repo)")
        args.out.mkdir(parents=True, exist_ok=True)
        for t in tasks:
            prompt = render(RUBRIC.read_text(), inputs(t))
            (args.out / f"{t}-writer.txt").write_text(prompt)
            print(f"{t}: writer prompt {len(prompt)} characters, regression screen {regression_screen(t)}")
        return
    for t in tasks:
        r = run_task(t)
        final = r["drafts"][-1] if r["drafts"] else {}
        clue, enough = final.get("clue_check") or {}, final.get("sufficiency_check") or {}
        print(json.dumps({"task": t, "status": r["status"], "drafts": len(r["drafts"]), "cost_usd": r["cost_usd"],
                          "words": len(final.get("report", "").split()), "clues": len(clue.get("clues", [])),
                          "sufficient": enough.get("sufficient"), "pinned": len(final.get("pinned_choices", [])),
                          "hard_leaks": len(final.get("leaks", {}).get("hard", [])),
                          "review_identifiers": len(final.get("leaks", {}).get("review", [])),
                          "regression_screen": r["regression_screen"]}), flush=True)


if __name__ == "__main__":
    main()
