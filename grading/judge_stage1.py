"""Stage 1 judge: labels every finding of one identification run against the defects known to be open in its scope.

The known defects are the task's rows in catalogue/open_defects.tsv whose status starts with "open" (see
catalogue/open_defects.py), each shown to the judge by its fix commit's subject and source diff from a Medplum clone.
Each finding gets its own judge call with its cited file at the task's parent commit. Stage 1 shows the whole file
up to MAX_FILE_LINES and a window around the cited line for longer files. The judge sees no model name or
harness metadata. Every call is charged to the ledger.

Labels (grading/judge_stage1_prompt.md): known_defect (with the matched defect), other_real_defect, false_positive,
unclear; "unparsed" when the judge's reply is still invalid after one retry.

Writes <run_dir>/judge_stage1.json: the labels, and per run the known defects found, recall over the known defects,
and whether the task's own defect was found.

Also reads the retired pilot's runs (findings.json, findings with file and issue only) with --pilot, for a
retro-score. Their findings carry no line, so the judge sees the cited file up to MAX_FILE_LINES lines.

Usage:
  uv run grading/judge_stage1.py results/stage1/<run_id> [--dry-run]
  uv run grading/judge_stage1.py --pilot results/pilot/<run_id> [--dry-run]
--dry-run writes <out>/judge_stage1_prompt_F<i>.txt for each finding i and calls nothing. --out sets the folder for
the outputs (default: the run folder).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "harness"))
sys.path.insert(0, str(ROOT / "grading"))
from judge_model import JUDGE_MODEL, call, json_object  # noqa: E402
from run import load_task  # noqa: E402

MEDPLUM = Path(os.environ.get("ERGO_MEDPLUM_CLONE", Path.home() / "code" / "medplum"))
TEMPLATE = ROOT / "grading" / "judge_stage1_prompt.md"
LABELS = ("known_defect", "other_real_defect", "false_positive", "unclear")
MAX_DIFF_LINES = 250  # per known defect: its changes inside the scope; other changed files are named only
WIDE_BEFORE, WIDE_AFTER = 150, 300  # lines shown around each citation in a long file
MAX_FILE_LINES = 3000


def git(*args: str, check: bool = True) -> str:
    return subprocess.run(["git", "-C", str(MEDPLUM), *args], capture_output=True, text=True, check=check).stdout


def known_defects(task_id: str) -> list[dict]:
    with open(ROOT / "catalogue" / "open_defects.tsv", newline="") as f:
        rows = list(csv.DictReader((l for l in f if not l.startswith("#")), delimiter="\t"))
    known = [r for r in rows if r["task"] == task_id and r["status"].startswith("open")]
    known.sort(key=lambda r: (r["fix_date"], r["defect"]))  # a neutral order: the task's own defect is not marked
    for i, r in enumerate(known, 1):
        r["id"] = f"D{i}"
    return known


def defect_block(d: dict) -> str:
    """The fix's subject and its source changes inside the scope; other source files it changes are named only."""
    subject = git("log", "-1", "--format=%s", d["defect"]).strip()
    in_scope = d["in_scope_files"].split(";")
    names = git("show", "--name-only", "--format=", d["defect"]).split()
    others = [n for n in names if n not in in_scope and not n.endswith((".test.ts", ".test.tsx", ".md"))
              and not n.startswith("packages/docs/")]
    lines = git("show", "--format=", "--no-color", d["defect"], "--", *in_scope).splitlines()
    if len(lines) > MAX_DIFF_LINES:
        lines = lines[:MAX_DIFF_LINES] + [f"[... {len(lines) - MAX_DIFF_LINES} more diff lines not shown]"]
    diff = "\n".join(lines)
    other = f"\n\nThe fix also changes these source files outside the reviewed scope: {', '.join(others)}." if others else ""
    return f"### {d['id']}\n\nFix commit subject: {subject}\n\n```diff\n{diff}\n```{other}"


def code_excerpt(parent: str, path: str, starts: list[int] | None) -> str:
    src = git("show", f"{parent}:{path}", check=False)
    if not src:
        return "(no such file in the reviewed version)"
    lines = src.splitlines()
    if starts is None or len(lines) <= MAX_FILE_LINES:
        hi = min(len(lines), MAX_FILE_LINES)
        body = "\n".join(f"{n:5} {lines[n - 1]}" for n in range(1, hi + 1))
        more = f"\n[... file continues to line {len(lines)}]" if hi < len(lines) else ""
        return f"Lines 1 to {hi} of {path}:\n```\n{body}{more}\n```"

    windows: list[tuple[int, int]] = []
    for start in sorted(starts):
        lo, hi = max(1, start - WIDE_BEFORE), min(len(lines), start + WIDE_AFTER)
        if windows and lo <= windows[-1][1] + 1:
            windows[-1] = (windows[-1][0], hi)
        else:
            windows.append((lo, hi))

    excerpt = []
    next_line = 1
    for lo, hi in windows:
        if lo > next_line:
            excerpt.append(f"[... lines {next_line} to {lo - 1} not shown]")
        excerpt.extend(f"{n:5} {lines[n - 1]}" for n in range(lo, hi + 1))
        next_line = hi + 1
    if next_line <= len(lines):
        excerpt.append(f"[... lines {next_line} to {len(lines)} not shown]")
    body = "\n".join(excerpt)
    return f"Selected lines of {path}:\n```\n{body}\n```"


def finding_block(f: dict) -> str:
    if "issue" in f:  # a retired pilot finding: file and issue only
        head = f"File: {f['file']}\nIssue: {f['issue']}"
    else:
        head = "\n".join([
            f"File: {f['file']}, starting at line {f['start_line']}" + (f", in {f['symbol']}" if f.get("symbol") else ""),
            f"Who: {f['actor']}",
            f"When: {f['trigger']}",
            f"Observed: {f['observed']}",
            f"Expected: {f['expected']}",
            "Categories: " + ", ".join(f["categories"]) + (f" ({f['category_detail']})" if f.get("category_detail") else ""),
        ])
    return f"### F1\n\n{head}\n\nThe code is under \"Cited files\" below."


def validate(reply: dict | None, n: int, defect_ids: set[str]) -> str | None:
    """Why a reply is invalid, or None."""
    if reply is None or not isinstance(reply.get("findings"), list):
        return 'the reply is not a JSON object with a "findings" list'
    items = reply["findings"]
    if [x.get("id") if isinstance(x, dict) else None for x in items] != [f"F{i}" for i in range(1, n + 1)]:
        return f"the findings list must have one entry per finding, F1 to F{n}, in order"
    for x in items:
        if x.get("label") not in LABELS:
            return f"{x['id']} has label {x.get('label')!r}; use one of {', '.join(LABELS)}"
        defect = x.get("defect")
        if x["label"] == "known_defect" and (not isinstance(defect, str) or defect not in defect_ids):
            return f"{x['id']} is a known_defect but its defect {defect!r} is not one of {', '.join(sorted(defect_ids))}"
        if x["label"] != "known_defect" and defect is not None:
            return f"{x['id']} has a defect id, but only known_defect labels take one"
    return None


def load(run_dir: Path, pilot: bool) -> tuple[dict, list[dict]]:
    run = json.loads((run_dir / "run.json").read_text())
    if run.get("toy") or not run.get("task"):
        raise SystemExit(f"{run_dir} is a toy run; the judge needs a task")
    if pilot:
        if "stage" in run:
            raise SystemExit(f"{run_dir} has stage {run['stage']!r}, so it is not a pilot run; drop --pilot")
        return run, json.loads((run_dir / "findings.json").read_text())["findings"]
    if run.get("stage") != "identification":
        raise SystemExit(f"{run_dir} is not a Stage 1 run (stage {run.get('stage')!r}); for a pilot run pass --pilot")
    sub = json.loads((run_dir / "submission.json").read_text())
    return run, (sub["submission"]["findings"] if sub["accepted"] else [])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", type=Path)
    ap.add_argument("--pilot", action="store_true", help="a retired pilot run (findings.json)")
    ap.add_argument("--dry-run", action="store_true", help="write the rendered prompts and call nothing")
    ap.add_argument("--out", type=Path, help="folder for the outputs (default: the run folder)")
    args = ap.parse_args()
    out_dir = args.out or args.run_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    run, findings = load(args.run_dir, args.pilot)
    task = load_task(run["task"]["id"])
    parent = git("rev-parse", task["parent12"]).strip()
    known = known_defects(task["id"])
    template = TEMPLATE.read_text()
    scoped_template = (template.replace("{scope}", task["scope"])
                       .replace("{defects}", "\n\n".join(defect_block(d) for d in known)))
    prompts = []
    for f in findings:
        starts = None if args.pilot else [f["start_line"]]
        finding_text = finding_block(f) + "\n\n## Cited files\n\n" + code_excerpt(parent, f["file"], starts)
        prompts.append(scoped_template.replace("{findings}", finding_text))
    if args.dry_run:
        for i, prompt in enumerate(prompts, 1):
            (out_dir / f"judge_stage1_prompt_F{i}.txt").write_text(prompt)
        print(f"wrote {len(prompts)} prompts to {out_dir}: {len(known)} known defects, "
              f"{sum(len(prompt) for prompt in prompts)} characters total")
        return

    by_id = {d["id"]: d for d in known}
    ids = set(by_id)
    # Labels are saved after each finding, so a provider error loses nothing: rerunning the judge resumes
    # at the first finding without a label. A saved label is reused only for the same prompt.
    partial_path = out_dir / "judge_stage1.partial.json"
    saved = json.loads(partial_path.read_text()) if partial_path.exists() else []
    calls = []
    labels = []
    for i, (f, prompt) in enumerate(zip(findings, prompts, strict=True), 1):
        sha = hashlib.sha256(prompt.encode()).hexdigest()
        if i <= len(saved) and saved[i - 1]["prompt_sha256"] == sha:
            labels.append(saved[i - 1])
            calls.extend({**c, "finding": i} for c in saved[i - 1]["calls"])
            continue
        finding_calls = []
        message = prompt
        for _ in range(2):  # one retry on an invalid reply
            text, usage, cost = call(message, run["run_id"])
            reply = json_object(text)
            error = validate(reply, 1, ids)
            finding_calls.append({"usage": usage, "cost_usd": round(cost, 6), "error": error})
            if error is None:
                x = reply["findings"][0]
                break
            message = f"{prompt}\n\n## Your previous reply was invalid\n\n{error}. Reply again with only the JSON object."
        else:
            x = {"label": "unparsed", "defect": None, "reason": error}
        d = by_id.get(x.get("defect")) if x["label"] == "known_defect" else None
        labels.append({"finding": i, "file": f["file"], "label": x["label"], "defect": d["defect"] if d else None,
                       "reason": x.get("reason"), "prompt_sha256": sha, "calls": finding_calls})
        calls.extend({**c, "finding": i} for c in finding_calls)
        partial_path.write_text(json.dumps(labels, indent=1))
    found = sorted({l["defect"] for l in labels if l["defect"]})
    target = next(d["defect"] for d in known if d["target"] == "yes")
    counts = {k: sum(1 for l in labels if l["label"] == k) for k in (*LABELS, "unparsed")}
    out = {
        "judge_model": JUDGE_MODEL, "source": "pilot" if args.pilot else "stage1", "task": task["id"], "scope": task["scope"],
        "prompt_template_sha256": hashlib.sha256(template.encode()).hexdigest(),
        # Hash the per-finding SHA-256 hex strings joined by newlines in finding order.
        "prompt_sha256": hashlib.sha256("\n".join(l["prompt_sha256"] for l in labels).encode()).hexdigest(),
        "known_defects": [{k: d[k] for k in ("id", "defect", "category", "status", "target", "subject")} for d in known],
        "labels": labels,
        "summary": {
            "findings": len(findings), **counts,
            "known_open": len(known), "known_found": len(found), "found": found,
            "recall": round(len(found) / len(known), 4) if known else None,
            "target_found": target in found,
            "duplicate_matches": sum(1 for l in labels if l["defect"]) - len(found),
        },
        "calls_per": "finding", "calls": calls, "cost_usd": round(sum(c["cost_usd"] for c in calls), 6),
    }
    out["run_id"] = run["run_id"]
    (out_dir / "judge_stage1.json").write_text(json.dumps(out, indent=1))
    partial_path.unlink(missing_ok=True)
    print(json.dumps(out["summary"]), f"cost ${out['cost_usd']:.4f}")


if __name__ == "__main__":
    main()
