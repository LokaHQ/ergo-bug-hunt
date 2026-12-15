"""The readout analysis: prereg/two-stage-pilot.md, "Analysis", with amendment 2's three Stage 1 views.

Claude (a contestant's family) wrote this script; it implements the pre-registered definitions and makes no judgment.
Codex reviews it before the readout. It reads only finished results and calls no model.

Stage 1 has three views of the same metrics: the pilot's 14 tasks (batch 1), batch 2's 16 tasks, and all 30
(exploratory: the decision to grow came after the 14-task results were seen). Stage 2 has one: the 11 tasks of its
batch 1, the tasks that passed amendment 1's validation; the decision to stop there came after the ceiling result was
seen (amendment 2). Each view reports, per arm:

- the primary endpoint (Stage 1 target found; Stage 2 fixed, with fixed_with_regression beside it) over the tasks
  every arm completed, a paired bootstrap 95% interval for each rate and each pairwise difference, and an exact
  two-sided McNemar test on each pair's discordant tasks (exploratory, no multiplicity correction; n/a when a pair has
  no task in common); each arm's rate over all its completed tasks, with its own bootstrap interval;
- the secondary endpoints over the same task set: Stage 1 recall and precision (duplicates dropped as a sensitivity,
  with its interval), Stage 2 status agreement, cost, time, tokens, tool calls, limit hits, blocked calls, retries and
  runs without a submission; cost per target found or per fixed task and time per fixed task divide that set's totals
  by that set's successes; the home-field delta;
- the view's spending apart: every attempt of every cell in the view, priced by run id from the ledger, with failed
  attempts, refusals and run-error cells; judge spending apart again;
- the tasks with their batch, provenance and scope size, and every scheduled cell with its state;
- sensitivities, each with its full table and home-field delta: without the rehearsal task e74669dbc; without the 4
  batch 2 tasks whose target a pilot run already reported; without the 3 batch 2 tasks whose own fix the judge sees
  cut; and without the cells that could only run because of a spend-limit raise, judged against the limits before it
  ("Run order" item 6: the 2026-12-09 raise for Stage 2, amendment 2's raise for batch 2), by replaying the launcher's
  start rule over the recorded attempts.

Cell states, from the launcher's batch.json files (harness/batch.py): scored (a done attempt whose run.json names the
cell's run, stage, arm and task and whose metrics.json is complete; under amendments 3 and 4 a Stage 1 cell whose first
run the run spend limit or a provider error ended before any accepted submission is scored on its one rerun, and the
first run and its cost are listed next to it); run error (the launcher's run_error: the repeat
failed too; or a Stage 2 grade of run_error whose regrade, made after keeping the first grade as grade.first.json, is
run_error too); regrade pending (a run_error grade not yet graded again); not judged (Stage 1, the judge has not
finished the run); held (an arm ceiling, the budget reserve, or the Kimi guard awaiting the owner); queued or running
(the batch has not ended); not run. Only scored cells are completed; the rest are listed and outside every rate.
Refusals before a start (credentials, the spend limit) are not runs.

Stage 1 labels: the adjudicated set (results/stage1/second_look/<cohort>/adjudicated.jsonl) is primary once the
cohort's second look is complete and its files cover exactly the cohort's judge labels and selection; until then the
view uses the judge's labels and says it is provisional. The judge's set is reported beside it in full.

Writes results/READOUT.md and results/readout.json.

Usage: uv run grading/analyze.py [--out-dir results]
"""
from __future__ import annotations

import argparse
import csv
import glob
import hashlib
import itertools
import json
import math
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "grading"))
sys.path.insert(0, str(ROOT / "harness"))
import judge_stage1 as J  # noqa: E402  (the Medplum clone, git helper and judge model)
import ledger  # noqa: E402  (the spend ledger)
from run import RUN_SPEND_LIMIT_USD, TASK_SETS  # noqa: E402

ARMS = ("ergo-1-0", "sonnet-5-5", "opus-5-5", "kimi-k3-1")
CLAUDE = ("sonnet-5-5", "opus-5-5")
KIMI = "kimi-k3-1"
PAIRS = tuple(itertools.combinations(ARMS, 2))
SEED = 20261210
RESAMPLES = 10_000
REHEARSAL = "e74669dbc"
REPORTED_BY_PILOT = ("57d890f49", "52da387a5", "7842000d0", "84d99a3fe")  # amendment 2, sensitivity 1
CUT_FIX = ("7842000d0", "ad123ee31", "60ef14526")                         # amendment 2, sensitivity 2
STAGE2_LEFT_OUT = {"72273c802": "needs a superseded_tests repair (AMENDMENT1.md)",
                   "d9f8721a9": "needs its report clarified, then two new fresh fixes graded",
                   "105c3f03d": "no reliable test for the race its report describes"}
LIMITS_THAT_RAISE = {"wall_clock", "tool_calls", "tool_calls_grace"}  # the wall-clock and tool-call limits
LABELS = ("known_defect", "other_real_defect", "false_positive", "unclear", "unparsed")
TEST_RE = re.compile(r"\.test\.tsx?$")
STAGE_DIR = {"identification": "stage1", "resolution": "stage2"}
JOB_STATES = {"pending", "running", "retried", "done", "run_error", "held"}         # harness/batch.py
ATTEMPT_STATES = {"running", "done", "retried", "run_error", "spend_refusal", "credential_refusal"}
REFUSALS = {"spend_refusal", "credential_refusal"}
KIMI_GUARD_REASON = "Kimi first-run guard, owner decides"                         # harness/batch.py
METRIC_KEYS = ("tokens", "cost_usd", "wall_clock_s", "tool_calls", "tool_calls_blocked", "retries", "stop_reason",
               "limit_hit", "submission_accepted")
TOKEN_KEYS = ("input", "output", "cacheRead", "cacheWrite")
# The limits before each raise, from the prereg's amendment tables; each raise's cells are judged against them.
RAISES = (
    {"name": "the 2026-12-09 raise", "stage": "resolution", "batch": None,
     "ceilings": {"ergo-1-0": 30, "sonnet-5-5": 30, "opus-5-5": 60, "kimi-k3-1": 60}, "budget": 185, "start_limit": 290},
    {"name": "amendment 2's raise", "stage": "identification", "batch": "batch2",
     "ceilings": {"ergo-1-0": 51, "sonnet-5-5": 60, "opus-5-5": 150, "kimi-k3-1": 109}, "budget": 370, "start_limit": 465},
)
# Recorded incidents that bear on a figure (the batch notes are the source).
INCIDENTS = {("identification", "27ba00c48", KIMI): "the laptop slept for 19.4 min during this run; its recorded wall "
             "clock (951 s) excludes the pause, so Kimi's Stage 1 time is understated by that much "
             "([results/stage1/BATCHES.md](stage1/BATCHES.md))"}
PREREG = ROOT / "prereg" / "two-stage-pilot.md"
SECOND_LOOK = ROOT / "results" / "stage1" / "second_look"


class Stop(Exception):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def when(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---------------------------------------------------------------- tasks

def read_tsv(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader((l for l in f if not l.startswith("#")), delimiter="\t"))


def load_tasks() -> dict[str, dict]:
    """The 30 Stage 1 tasks: pilot.tsv rows with role pilot (batch 1) and batch2.tsv rows with status drawn."""
    tasks = {}
    for r in read_tsv(TASK_SETS["pilot"]):
        if r["role"] == "pilot":
            tasks[r["commit"]] = {"batch": "pilot", "provenance": r["provenance"], "scope": r["scope"], "parent": r["parent"]}
    for r in read_tsv(TASK_SETS["batch2"]):
        if r["status"] == "drawn":
            if r["commit"] in tasks:
                raise Stop(f"{r['commit']} is in both batches")
            tasks[r["commit"]] = {"batch": "batch2", "provenance": r["provenance"], "scope": r["scope"], "parent": r["parent"]}
    n = Counter(t["batch"] for t in tasks.values())
    if n != Counter({"pilot": 14, "batch2": 16}):
        raise Stop(f"expected 14 pilot and 16 batch 2 tasks, found {dict(n)}")
    if any(t["provenance"] not in ("C", "H") for t in tasks.values()):
        raise Stop("a task's provenance is neither C nor H")
    defects = read_tsv(ROOT / "catalogue" / "open_defects.tsv")
    for tid, t in tasks.items():
        t["id"] = tid
        rows = [d for d in defects if d["task"] == tid and d["status"].startswith("open")]
        target = [d["defect"] for d in rows if d["target"] == "yes"]
        if target != [tid]:
            raise Stop(f"{tid}: its own fix is not its one open target in open_defects.tsv")
        t["known"] = sorted(d["defect"] for d in rows)
        t["scope_files"] = scope_size(t["parent"], t["scope"])
    return tasks


def scope_size(parent: str, scope: str) -> int:
    """Source files in scope at the parent: every file under the scope directories, without tests, docs and Markdown
    (the rule catalogue/open_defects.py and scope.py use for source files)."""
    dirs = [d.strip().rstrip("/") for d in scope.split(",") if d.strip()]
    names = J.git("ls-tree", "-r", "--name-only", J.git("rev-parse", parent).strip(), "--", *dirs).split("\n")
    return sum(1 for n in names if n and not TEST_RE.search(n) and not n.startswith("packages/docs/")
               and not n.endswith(".md"))


# ---------------------------------------------------------------- batches, ledger, cells

def load_batches() -> list[dict]:
    """Every launcher batch, its job and attempt states checked against the launcher's own."""
    out = []
    for path in sorted(glob.glob(str(ROOT / "results" / "batches" / "*" / "batch.json"))):
        b = json.loads(Path(path).read_text())
        if b.get("stage") not in STAGE_DIR:
            raise Stop(f"{path}: unknown stage {b.get('stage')!r}")
        for job in b["jobs"]:
            if job.get("status") not in JOB_STATES:
                raise Stop(f"{b['batch_id']} {job['task']} {job['arm']}: unknown job state {job.get('status')!r}")
            for a in job.get("attempts", []):
                if a.get("status") not in ATTEMPT_STATES:
                    raise Stop(f"{b['batch_id']} {job['task']} {job['arm']}: unknown attempt state {a.get('status')!r}")
        out.append(b)
    return out


def ledger_view() -> dict:
    """The ledger's entries, and its agent and judge costs by run id (judge calls are recorded under the run judged)."""
    entries = ledger._read()
    agent, judge = Counter(), Counter()
    for e in entries:
        if e.get("run_id") and e.get("kind") == "agent":
            agent[e["run_id"]] += e["cost_usd"]
        elif e.get("run_id") and e.get("kind") == "judge":
            judge[e["run_id"]] += e["cost_usd"]
    return {"entries": entries, "agent": agent, "judge": judge}


def attempt_cost(a: dict, led: dict) -> float:
    """An attempt's agent cost from the ledger by run id (the launcher's rule), else the cost its metrics recorded."""
    rid = a.get("run_id")
    return led["agent"][rid] if rid and rid in led["agent"] else (a.get("cost_usd") or 0.0)


def metrics_ok(m) -> bool:
    return (isinstance(m, dict) and all(k in m for k in METRIC_KEYS) and isinstance(m["tokens"], dict)
            and all(isinstance(m["tokens"].get(k), int) for k in TOKEN_KEYS))


def run_dir(stage: str, run_id: str) -> Path:
    return ROOT / "results" / STAGE_DIR[stage] / run_id


def read_json(path: Path):
    return json.loads(path.read_text()) if path.exists() else None


def load_cells(stage: str, tasks: list[str], batches: list[dict], seen: dict) -> dict[tuple[str, str], dict]:
    """Every scheduled cell of a stage (its tasks times the four arms) with its state and every attempt of every batch.
    A scored cell's run.json and metrics.json are checked; a run id in two cells, or two done attempts outside the
    rerun rule of amendments 3 and 4, stops."""
    cells = {(t, a): {"task": t, "arm": a, "state": "not run", "attempts": [], "jobs": [], "run_id": None}
             for t in tasks for a in ARMS}
    for b in batches:
        if b["stage"] != stage:
            continue
        for job in b["jobs"]:
            for a in job.get("attempts", []):
                key = (stage, job["task"], job["arm"], b["batch_id"])
                if a.get("run_id") and seen.setdefault(a["run_id"], key) != key:
                    raise Stop(f"run id {a['run_id']} appears in two cells or batches")
            cell = cells.get((job["task"], job["arm"]))
            if cell is None:
                continue  # a task outside this stage's set (Stage 2's 3 left-out tasks), or another arm
            cell["jobs"].append({"batch": b["batch_id"], "status": job["status"], "reason": job.get("reason")})
            cell["attempts"] += [{**a, "batch": b["batch_id"]} for a in job.get("attempts", [])]
    for cell in cells.values():
        ids = [a["run_id"] for a in cell["attempts"] if a.get("run_id")]
        if len(ids) != len(set(ids)):
            raise Stop(f"{cell['task']} {cell['arm']}: a run id appears in two attempts")
        done = [a for a in cell["attempts"] if a["status"] == "done"]
        status = {j["status"] for j in cell["jobs"]}
        cell["failed_attempts"] = sum(a["status"] in ("retried", "run_error") for a in cell["attempts"])
        cell["refusals"] = sum(a["status"] in REFUSALS for a in cell["attempts"])
        cell["replaced"] = []
        if len(done) > 1:
            # Amendments 3 and 4: a Stage 1 run that the run spend limit stopped, or that ended on a provider error,
            # before any accepted submission is run again once. The rerun (the later batch; batch ids sort by start
            # time) is the scored run; the first run and its cost are reported next to it.
            first = attempt_metrics(stage, done[0]) or {}
            stopped = first.get("limit_hit") == "run_spend_limit" or first.get("stop_reason") == "error"
            if (stage != "identification" or len(done) != 2 or done[0]["batch"] == done[1]["batch"] or not stopped
                    or first.get("submission_accepted")):
                raise Stop(f"{cell['task']} {cell['arm']} has two done attempts")
            cell["replaced"], done = done[:1], done[1:]
        if done:
            if not done[0].get("run_id"):
                raise Stop(f"{cell['task']} {cell['arm']}: a done attempt without a run id")
            cell.update(state="scored", run_id=done[0]["run_id"], batch=done[0]["batch"])
            check_scored(stage, cell)
        elif "run_error" in status:
            cell["state"] = "run error"
        elif "running" in status:
            cell["state"] = "running"
        elif status & {"pending", "retried"}:
            cell["state"] = "queued"
        elif "held" in status:
            reason = [j["reason"] for j in cell["jobs"] if j["status"] == "held"][-1] or ""
            cell.update(state="held, Kimi guard (owner decides)" if reason == KIMI_GUARD_REASON else "held", reason=reason)
    return cells


def check_scored(stage: str, cell: dict) -> None:
    d = run_dir(stage, cell["run_id"])
    meta, m = read_json(d / "run.json"), read_json(d / "metrics.json")
    got = None if meta is None else (meta.get("run_id"), meta.get("stage"), meta.get("arm"),
                                     (meta.get("task") or {}).get("id"), meta.get("toy"))
    if got != (cell["run_id"], stage, cell["arm"], cell["task"], False):
        raise Stop(f"{cell['run_id']}: run.json does not name this cell's run, stage, arm and task")
    if not metrics_ok(m):
        raise Stop(f"{cell['run_id']}: metrics.json is missing or incomplete, though the launcher recorded the run done")
    cell["metrics"], cell["tagged"] = m, bool(meta.get("tagged"))


# ---------------------------------------------------------------- Stage 1 labels

def judge_file(cell: dict, task: dict) -> dict | None:
    """A scored run's finished judge file, checked against its cell and task; None while the judge has not finished."""
    d = run_dir("identification", cell["run_id"])
    judged = read_json(d / "judge_stage1.json")
    if judged is None or (d / "judge_stage1.partial.json").exists():
        return None
    if (judged.get("run_id"), judged.get("task"), judged.get("scope"), judged.get("source"), judged.get("judge_model")) != \
            (cell["run_id"], task["id"], task["scope"], "stage1", J.JUDGE_MODEL):
        raise Stop(f"{cell['run_id']}: its judge file names another run, task, scope, source or judge model")
    if sorted(k["defect"] for k in judged["known_defects"]) != task["known"]:
        raise Stop(f"{cell['run_id']}: the known defects its judge saw are not its task's")
    return judged


def stage1_labels(cells: dict, tasks: dict) -> dict:
    """Per scored cell: the judge's labels and the labels the view uses, as lists of (finding, label, defect). A cell
    whose run is not fully judged becomes 'not judged'. Returns each cohort's second-look summary."""
    for cell in cells.values():
        if cell["state"] != "scored":
            continue
        judged = judge_file(cell, tasks[cell["task"]])
        if judged is None:
            cell["state"] = "not judged"
            continue
        sub = read_json(run_dir("identification", cell["run_id"]) / "submission.json") or {}
        n = len((sub.get("submission") or {}).get("findings") or []) if sub.get("accepted") else 0
        labels = judged["labels"]
        if [l["finding"] for l in labels] != list(range(1, n + 1)):
            raise Stop(f"{cell['run_id']}: its judge labels do not match its findings")
        if any(l["label"] not in LABELS for l in labels):
            raise Stop(f"{cell['run_id']}: a judge label outside {LABELS}")
        cell["judge"] = [(l["finding"], l["label"], l["defect"] if l["label"] == "known_defect" else None) for l in labels]
    summary = {}
    for cohort in ("pilot", "batch2"):
        mine = [c for c in cells.values() if "judge" in c and tasks[c["task"]]["batch"] == cohort]
        summary[cohort] = s = second_look(cohort, mine)
        labs = s.pop("_labels", {})
        for cell in mine:
            cell["adjudicated"] = labs.get(cell["run_id"], []) if s["complete"] else cell["judge"]
    return summary


def second_look(cohort: str, judged_cells: list[dict]) -> dict:
    """The cohort's second look, checked: adjudicated.jsonl holds exactly the cohort's judge labels, each once, with
    the judge's label and defect; its second-look rows are the selection's; labels.jsonl holds the selection, each
    decided, undecided or pending. Complete when nothing is pending. Agreement over the decided ones (same label, and
    for known_defect the same defect); undecided counted apart."""
    d = SECOND_LOOK / cohort
    rows = [json.loads(l) for l in (d / "adjudicated.jsonl").read_text().splitlines() if l.strip()] \
        if (d / "adjudicated.jsonl").exists() else []
    out = {"rows": len(rows), "complete": False, "selected": 0, "decided": 0, "undecided": 0, "pending": 0,
           "agree": 0, "both_known": 0, "both_known_same_defect": 0}
    if not rows:
        out["state"] = "not run"
        return out
    sel = read_json(d / "selection.json")
    looks = [json.loads(l) for l in (d / "labels.jsonl").read_text().splitlines() if l.strip()] \
        if (d / "labels.jsonl").exists() else []
    if sel is None:
        raise Stop(f"{cohort}: adjudicated.jsonl without selection.json")
    want = {(c["run_id"], f): (lab, de) for c in judged_cells for f, lab, de in c["judge"]}
    keys = [(r["run_id"], r["finding"]) for r in rows]
    if len(keys) != len(set(keys)) or set(keys) != set(want):
        raise Stop(f"{cohort}: adjudicated.jsonl does not hold exactly the cohort's judge labels, each once")
    for r in rows:
        if (r["judge_label"], r["judge_defect"] if r["judge_label"] == "known_defect" else None) != want[(r["run_id"], r["finding"])]:
            raise Stop(f"{cohort} {r['run_id']} F{r['finding']}: adjudicated.jsonl's judge label is not the judge's")
        if r["label"] not in LABELS:
            raise Stop(f"{cohort} {r['run_id']} F{r['finding']}: label {r['label']!r}")
    selected = {tuple(x) for x in sel["always"] + sel["sampled"]}
    by_look = {(r["run_id"], r["finding"]): r for r in looks}
    if len(by_look) != len(looks) or set(by_look) != selected:
        raise Stop(f"{cohort}: labels.jsonl does not hold exactly the selection")
    if any(r["status"] not in ("decided", "undecided", "pending") for r in looks):
        raise Stop(f"{cohort}: a second look with an unknown status")
    for r in rows:
        key = (r["run_id"], r["finding"])
        look = by_look.get(key)
        decided = look is not None and look["status"] == "decided"
        if (r["source"] == "second_look") != decided or (decided and (r["label"], r["defect"]) != (look["label"], look["defect"])):
            raise Stop(f"{cohort} {key[0]} F{key[1]}: adjudicated.jsonl does not use the second look where it decided")
        if not decided and (r["label"], r["defect"] if r["label"] == "known_defect" else None) != want[key]:
            raise Stop(f"{cohort} {key[0]} F{key[1]}: adjudicated.jsonl changes a label the second look did not decide")
    st = Counter(r["status"] for r in looks)
    dec = [r for r in looks if r["status"] == "decided"]
    out.update(selected=len(selected), decided=st["decided"], undecided=st["undecided"], pending=st["pending"],
               complete=st["pending"] == 0,
               agree=sum(r["label"] == r["judge_label"] and (r["label"] != "known_defect" or r["defect"] == r["judge_defect"])
                         for r in dec),
               both_known=sum(r["label"] == r["judge_label"] == "known_defect" for r in dec),
               both_known_same_defect=sum(r["label"] == r["judge_label"] == "known_defect" and r["defect"] == r["judge_defect"]
                                          for r in dec),
               state="complete" if st["pending"] == 0 else "pending")
    by_run: dict[str, list] = {}
    for r in sorted(rows, key=lambda r: (r["run_id"], r["finding"])):
        by_run.setdefault(r["run_id"], []).append((r["finding"], r["label"], r["defect"] if r["label"] == "known_defect" else None))
    out["_labels"] = by_run
    return out


def stage1_measures(labels: list[tuple], task: dict) -> dict:
    """One run's Stage 1 measures from its labels: target found, defects matched, label counts and duplicates (a
    known_defect match of a defect an earlier finding in the run already matched)."""
    counts, matched, dup = Counter(), set(), 0
    for _, lab, defect in labels:
        counts[lab] += 1
        if lab == "known_defect":
            if defect not in task["known"]:
                raise Stop(f"a known_defect label names {defect}, not a known defect of its task")
            dup += defect in matched
            matched.add(defect)
    return {"target": task["id"] in matched,
            "matched": len(matched), "known": len(task["known"]), "counts": counts, "duplicates": dup}


# ---------------------------------------------------------------- Stage 2 grades

def stage2_grades(cells: dict) -> None:
    """Each scored Stage 2 cell's grade, checked: graded from the run's own patch with grader v2. A run_error grade is
    graded again once, the first kept as grade.first.json; a second run_error makes the cell a run error."""
    for cell in cells.values():
        if cell["state"] != "scored":
            continue
        d = run_dir("resolution", cell["run_id"])
        grade, first = read_json(d / "grade.json"), read_json(d / "grade.first.json")
        if grade is None:
            cell["state"] = "not graded"
            continue
        for g in (grade, first):
            if g is not None and (g.get("results_version") != 2 or not str(g.get("label", "")).startswith(
                    f"results/stage2/{cell['run_id']}/patch.diff")):
                raise Stop(f"{cell['run_id']}: a grade not made by grader v2 from this run's patch")
        if first is not None and first.get("outcome") != "run_error":
            raise Stop(f"{cell['run_id']}: grade.first.json is kept only for a run_error grade")
        if grade["outcome"] == "run_error":
            cell["state"] = "run error (grade)" if first is not None else "regrade pending"
            continue
        sub = read_json(d / "submission.json") or {}
        res = (sub.get("submission") or {}).get("resolution") if sub.get("accepted") else None
        cell["grade"] = grade["outcome"]
        cell["submitted"] = (res or {}).get("status") or "missing"


# ---------------------------------------------------------------- spend-limit raises

def raise_only(regime: dict, batches: list[dict], led: dict, tasks: dict) -> dict[str, str]:
    """The attempts of the regime's stage (and batch) that the launcher's start rule (harness/batch.py, schedule) would
    have held under the limits before the raise, by run id, with the reason. Replayed over the recorded attempts in
    start order: an attempt it would have held is dropped from every later projection, spend and ledger total. Spend is
    the agent cost of the attempts ended before the start; the projection is the arm's mean attempt cost so far (Kimi:
    its first run's cost once that run has ended; $10 before any); runs in flight reserve their arm's projection."""
    kimi_first = read_json(ROOT / "results" / "batches" / "kimi_first.json") or {}
    ev = []
    for b in batches:
        for job in b["jobs"]:
            for a in job.get("attempts", []):
                if a.get("start") and a["status"] not in REFUSALS:
                    ev.append({"stage": b["stage"], "task": job["task"], "arm": job["arm"], "start": when(a["start"]),
                               "end": when(a["end"]) if a.get("end") else None, "run_id": a.get("run_id"),
                               "cost": attempt_cost(a, led)})
    ev.sort(key=lambda e: e["start"])
    entries = sorted(((when(e["ts"]), e) for e in led["entries"]), key=lambda x: x[0])
    first_end = next((e["end"] for e in ev if e["run_id"] and e["run_id"] == kimi_first.get("run_id")), None)
    held, dropped = {}, set()
    for i, e in enumerate(ev):
        if e["stage"] != regime["stage"] or (regime["batch"] and tasks.get(e["task"], {}).get("batch") != regime["batch"]):
            continue
        prior = [x for x in ev[:i] if id(x) not in dropped]
        ended = [x for x in prior if x["end"] is not None and x["end"] <= e["start"]]
        flying = [x for x in prior if x["end"] is None or x["end"] > e["start"]]
        spend, costs = Counter(), {}
        for x in ended:
            spend[x["arm"]] += x["cost"]
            if x["run_id"]:
                costs.setdefault(x["arm"], []).append(x["cost"])
        proj = {arm: sum(c) / len(c) for arm, c in costs.items()}
        if first_end is not None and first_end <= e["start"]:
            proj[KIMI] = kimi_first["cost_usd"]
        cost = proj.get(e["arm"], RUN_SPEND_LIMIT_USD)
        total = sum(spend.values()) + sum(proj.get(x["arm"], RUN_SPEND_LIMIT_USD) for x in flying)
        same = sum(x["arm"] == e["arm"] for x in flying)
        gone = {x["run_id"] for x in ev if id(x) in dropped and x["run_id"]}
        on_ledger = sum(en["cost_usd"] for t, en in entries if t < e["start"]
                        and not (en.get("kind") == "agent" and en.get("run_id") in gone))
        alone = e["arm"] == KIMI and (first_end is None or first_end > e["start"])
        why = None
        if round(total + cost, 12) > regime["budget"]:
            why = f"budget reserve: projected ${total + cost:.2f} over ${regime['budget']}"
        elif not alone and round(spend[e["arm"]] + (same + 1) * cost, 6) > regime["ceilings"][e["arm"]]:
            why = f"arm ceiling: projected ${spend[e['arm']] + (same + 1) * cost:.2f} over ${regime['ceilings'][e['arm']]}"
        elif on_ledger >= regime["start_limit"]:
            why = f"start limit: ledger ${on_ledger:.2f} at or over ${regime['start_limit']}"
        if why:
            dropped.add(id(e))
            if e["run_id"]:
                held[e["run_id"]] = why
    return held


# ---------------------------------------------------------------- statistics

def resample_index(n: int) -> np.ndarray:
    """The paired bootstrap's task indices for a task set of size n: 10,000 resamples from default_rng(20261210),
    one matrix shared by every arm and every difference on that set."""
    return np.random.default_rng(SEED).integers(0, n, size=(RESAMPLES, n))


def interval(samples: np.ndarray) -> list[float] | None:
    samples = samples[~np.isnan(samples)]
    if not len(samples):
        return None
    lo, hi = np.percentile(samples, [2.5, 97.5], method="linear")
    return [float(lo), float(hi)]


def rate_ci(values: np.ndarray, idx: np.ndarray) -> list[float] | None:
    return interval(values[idx].mean(axis=1)) if len(values) else None


def ratio_ci(num: np.ndarray, den: np.ndarray, idx: np.ndarray) -> list[float] | None:
    if not len(num):
        return None
    n, d = num[idx].sum(axis=1), den[idx].sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return interval(np.where(d > 0, n / np.where(d > 0, d, 1), np.nan))


def mcnemar(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value on b and c discordant tasks: twice the binomial tail, capped at 1."""
    n = b + c
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2 ** n)


def rate(values) -> float | None:
    values = list(values)
    return sum(values) / len(values) if values else None


# ---------------------------------------------------------------- endpoints over a task set

def primary_table(outcome: dict[tuple[str, str], bool], completed: dict[str, list[str]], tasks: list[str]) -> dict:
    """outcome[(task, arm)] for every completed cell; completed[arm]: the arm's completed tasks among tasks.
    Rates over the tasks every arm completed, with intervals; each arm's rate over all its completed tasks, with its
    own interval; each pair on the tasks both completed: difference, interval, discordant counts and McNemar p (None
    without a task in common)."""
    common = [t for t in tasks if all(t in completed[a] for a in ARMS)]
    idx = resample_index(len(common))
    arms = {}
    for a in ARMS:
        v = np.array([outcome[(t, a)] for t in common], dtype=float)
        mine = np.array([outcome[(t, a)] for t in tasks if t in completed[a]], dtype=float)
        arms[a] = {"count": int(v.sum()), "n": len(common), "rate": rate(v), "ci": rate_ci(v, idx),
                   "own_count": int(mine.sum()), "own_n": len(mine), "own_rate": rate(mine),
                   "own_ci": rate_ci(mine, resample_index(len(mine)))}
    pairs = []
    for a, b in PAIRS:
        both = [t for t in tasks if t in completed[a] and t in completed[b]]
        va = np.array([outcome[(t, a)] for t in both], dtype=float)
        vb = np.array([outcome[(t, b)] for t in both], dtype=float)
        only_a, only_b = int(((va == 1) & (vb == 0)).sum()), int(((va == 0) & (vb == 1)).sum())
        pairs.append({"a": a, "b": b, "n": len(both), "difference": rate(va - vb) if both else None,
                      "ci": rate_ci(va - vb, resample_index(len(both))), "only_a": only_a, "only_b": only_b,
                      "discordant_tasks": [t for t, x, y in zip(both, va, vb) if x != y],
                      "mcnemar_p": mcnemar(only_a, only_b) if both else None})
    return {"tasks": common, "arms": arms, "pairs": pairs}


def home_field(outcome: dict, common: list[str], tasks: dict) -> dict:
    """(mean of the two Claude arms' rates minus Ergo's, on the C tasks) minus (the same on the H tasks); and with
    Kimi in place of Ergo. Over the primary table's task set."""
    def r(arm, prov):
        ts = [t for t in common if tasks[t]["provenance"] == prov]
        return rate(outcome[(t, arm)] for t in ts)
    out = {"n_C": sum(tasks[t]["provenance"] == "C" for t in common), "n_H": sum(tasks[t]["provenance"] == "H" for t in common)}
    for other in ("ergo-1-0", KIMI):
        parts = []
        for prov in ("C", "H"):
            rs = [r(a, prov) for a in (*CLAUDE, other)]
            parts.append(None if None in rs else (rs[0] + rs[1]) / 2 - rs[2])
        out[f"vs_{other}"] = None if None in parts else parts[0] - parts[1]
        out[f"vs_{other}_C"], out[f"vs_{other}_H"] = parts
    return out


def stage1_secondary(cells: dict, common: list[str], label_set: str) -> dict:
    """Recall (per task, averaged with equal weight) and pooled precision, with intervals, per arm, over common;
    unclear and unparsed counts; duplicates, and precision without them with its interval."""
    idx = resample_index(len(common))
    out = {}
    for a in ARMS:
        ms = [cells[(t, a)][label_set + "_m"] for t in common]
        recall = np.array([m["matched"] / m["known"] for m in ms], dtype=float)
        c = [m["counts"] for m in ms]
        real = np.array([x["known_defect"] + x["other_real_defect"] for x in c], dtype=float)
        den = real + np.array([x["false_positive"] for x in c], dtype=float)
        dups = np.array([m["duplicates"] for m in ms], dtype=float)
        tot = Counter()
        for x in c:
            tot.update(x)
        out[a] = {"recall": rate(recall), "recall_ci": rate_ci(recall, idx),
                  "precision": float(real.sum() / den.sum()) if den.sum() else None, "precision_ci": ratio_ci(real, den, idx),
                  "precision_no_duplicates": float((real - dups).sum() / (den - dups).sum()) if (den - dups).sum() else None,
                  "precision_no_duplicates_ci": ratio_ci(real - dups, den - dups, idx),
                  "labels": {l: tot[l] for l in LABELS}, "duplicates": int(dups.sum()), "findings": sum(tot.values())}
    return out


# ---------------------------------------------------------------- run measures (cost, time, limits)

PRICING = json.loads((ROOT / "harness" / "pricing.json").read_text())["models"]
ARM_MODEL = {a: v["model"] for a, v in json.loads((ROOT / "harness" / "arms.json").read_text()).items()}


def attempt_metrics(stage: str, a: dict) -> dict | None:
    m = read_json(run_dir(stage, a["run_id"]) / "metrics.json") if a.get("run_id") else None
    return m if metrics_ok(m) else None


def run_measures(cells: dict, stage: str, common: list[str], arm: str, led: dict) -> dict:
    """The registered run figures for one arm over common (the tasks every arm completed): per-run figures from the
    scored attempts, totals over every attempt of those cells. Cost is Estimated: the tokens pi reports, priced from
    harness/pricing.json, as the ledger records them by run id."""
    entry = PRICING[ARM_MODEL[arm]]
    if entry["long_ctx"] != entry["standard"]:  # run totals cannot be repriced call by call
        raise Stop(f"{arm}: its model has a long-context price; as-if-uncached cost needs per-call tokens")
    rates = entry["standard"]
    scored, every, attempts = [], [], []
    for t in common:
        cell = cells[(t, arm)]
        attempts += cell["attempts"]
        every += [m for m in (attempt_metrics(stage, a) for a in cell["attempts"]) if m]
        scored.append(cell["metrics"])

    def tok(ms, k):
        return sum(m["tokens"][k] for m in ms)
    inside = tok(every, "input") + tok(every, "cacheRead") + tok(every, "cacheWrite")
    as_if = sum((m["tokens"]["input"] + m["tokens"]["cacheRead"] + m["tokens"]["cacheWrite"]) * rates["input"]
                + m["tokens"]["output"] * rates["output"] for m in every) / 1e6
    return {
        "tasks": len(common), "scored_runs": len(scored),
        "attempts": sum(a["status"] not in REFUSALS for a in attempts),
        "cost_total_usd": sum(attempt_cost(a, led) for a in attempts),
        "cost_per_run_usd": rate(m["cost_usd"] for m in scored),
        "cost_as_if_uncached_usd": as_if,
        "cache_read_share": tok(every, "cacheRead") / inside if inside else None,
        "tokens": {k: tok(every, k) for k in TOKEN_KEYS},
        "wall_clock_s_total": sum(m["wall_clock_s"] for m in every),
        "wall_clock_s_per_run": rate(m["wall_clock_s"] for m in scored),
        "tool_calls_total": sum(m["tool_calls"] for m in every),
        "tool_calls_per_run": rate(m["tool_calls"] for m in scored),
        "tool_calls_blocked": sum(m["tool_calls_blocked"] for m in every),
        "provider_retries": sum(m["retries"] for m in every),
        "limit_hits": dict(Counter(m["limit_hit"] for m in scored if m["limit_hit"])),
        "no_submission": sum(not m["submission_accepted"] for m in scored),
        "stop_reasons": dict(Counter(str(m["stop_reason"]) for m in scored)),
    }


def spending(cells: dict, stage: str, view_tasks: list[str], arm: str, led: dict) -> dict:
    """Every attempt of every cell of the arm in the view, whatever its state: counts and agent cost by run id from
    the ledger (attempts the ledger lacks are named), and for Stage 1 every judge call recorded under those runs."""
    atts = [a for t in view_tasks for a in cells[(t, arm)]["attempts"]]
    ids = [a["run_id"] for a in atts if a.get("run_id")]
    return {"attempts": sum(a["status"] not in REFUSALS for a in atts),
            "failed_attempts": sum(a["status"] in ("retried", "run_error") for a in atts),
            "refusals": sum(a["status"] in REFUSALS for a in atts),
            "run_error_cells": sum(cells[(t, arm)]["state"].startswith("run error") for t in view_tasks),
            "cost_usd": sum(attempt_cost(a, led) for a in atts),
            "not_in_ledger": [a.get("run_id") or f"an attempt of {a['batch']} without a run id"
                              for a in atts if not a.get("run_id") or a["run_id"] not in led["agent"]],
            "judge_cost_usd": sum(led["judge"][r] for r in ids) if stage == "identification" else None}


def limit_rule(cells: dict, arm: str) -> dict:
    """The 20% rule over every scored run of the arm in the stage."""
    ms = [c["metrics"] for (t, a), c in cells.items() if a == arm and "metrics" in c]
    hits = sum(m["limit_hit"] in LIMITS_THAT_RAISE for m in ms)
    return {"hits": hits, "runs": len(ms), "share": hits / len(ms) if ms else None, "met": bool(ms) and hits / len(ms) > 0.2}


def ledger_reconcile(batches: list[dict], led: dict, stage: str) -> dict:
    """The ledger's agent spending on run ids of the stage's form (-s1- or -s2-) against the launcher's attempts: what
    no batch attempt holds (standalone runs: rehearsals, smoke tests, runs before a launcher crash) is listed."""
    mark = {"identification": "-s1-", "resolution": "-s2-"}[stage]
    batched = {a["run_id"] for b in batches if b["stage"] == stage for j in b["jobs"] for a in j.get("attempts", []) if a.get("run_id")}
    outside = {r: c for r, c in led["agent"].items() if mark in r and r not in batched}
    return {"ledger_usd": sum(c for r, c in led["agent"].items() if mark in r), "outside_batches": outside}


# ---------------------------------------------------------------- views

def sensitivity_sets(view_tasks: list[str], raise_cells: dict) -> list[tuple[str, tuple[str, ...], set]]:
    """(name, tasks dropped, cells dropped) for each sensitivity that applies to the view."""
    sets = []
    if REHEARSAL in view_tasks:
        sets.append(("without the rehearsal task e74669dbc", (REHEARSAL,), set()))
    if any(t in view_tasks for t in REPORTED_BY_PILOT):
        sets.append(("without the 4 batch 2 tasks a pilot run already reported", REPORTED_BY_PILOT, set()))
    if any(t in view_tasks for t in CUT_FIX):
        sets.append(("without the 3 batch 2 tasks whose own fix the judge sees cut", CUT_FIX, set()))
    for name, cs in raise_cells.items():
        mine = {c for c in cs if c[0] in view_tasks}
        if mine:
            sets.append((f"without the {len(mine)} cells that could only run because of {name}", (), mine))
    return sets


def sensitivities(outcome: dict, completed: dict, view_tasks: list[str], tasks: dict, raise_cells: dict) -> dict:
    out = {}
    for name, drop, cells_out in sensitivity_sets(view_tasks, raise_cells):
        keep = {a: [t for t in completed[a] if t not in drop and (t, a) not in cells_out] for a in ARMS}
        prim = primary_table(outcome, keep, [t for t in view_tasks if t not in drop])
        out[name] = {"primary": prim, "home_field": home_field(outcome, prim["tasks"], tasks),
                     "cells_dropped": sorted(f"{t} {a}" for t, a in cells_out)}
    return out


def stage1_view(view_tasks: list[str], cells: dict, tasks: dict, summary: dict, led: dict, raise_cells: dict) -> dict:
    completed = {a: [t for t in view_tasks if cells[(t, a)]["state"] == "scored"] for a in ARMS}
    cohorts = sorted({tasks[t]["batch"] for t in view_tasks})
    out = {"tasks": view_tasks, "second_look": {c: {k: v for k, v in summary[c].items()} for c in cohorts},
           "provisional": not all(summary[c]["complete"] for c in cohorts),
           "scheduled": len(view_tasks) * len(ARMS), "completed": sum(len(v) for v in completed.values())}
    for label_set in ("adjudicated", "judge"):
        outcome = {(t, a): bool(cells[(t, a)][label_set + "_m"]["target"]) for a in ARMS for t in completed[a]}
        prim = primary_table(outcome, completed, view_tasks)
        out[label_set] = {"primary": prim, "home_field": home_field(outcome, prim["tasks"], tasks),
                          "secondary": stage1_secondary(cells, prim["tasks"], label_set),
                          "per_task": {t: {a: outcome.get((t, a)) for a in ARMS} for t in view_tasks},
                          "sensitivities": sensitivities(outcome, completed, view_tasks, tasks, raise_cells)}
    common = out["adjudicated"]["primary"]["tasks"]
    out["runs"], out["spending"] = {}, {}
    for a in ARMS:
        m = run_measures(cells, "identification", common, a, led)
        found = sum(bool(cells[(t, a)]["adjudicated_m"]["target"]) for t in common)
        m["targets_found"] = found
        m["cost_per_target_found_usd"] = m["cost_total_usd"] / found if found else None
        out["runs"][a] = m
        out["spending"][a] = spending(cells, "identification", view_tasks, a, led)
    return out


def stage2_view(cells: dict, s2_tasks: list[str], tasks: dict, led: dict, raise_cells: dict) -> dict:
    completed = {a: [t for t in s2_tasks if cells[(t, a)]["state"] == "scored"] for a in ARMS}
    fixed = {(t, a): cells[(t, a)]["grade"] == "fixed" for a in ARMS for t in completed[a]}
    prim = primary_table(fixed, completed, s2_tasks)
    out = {"tasks": s2_tasks, "left_out": STAGE2_LEFT_OUT, "primary": prim,
           "scheduled": len(s2_tasks) * len(ARMS), "completed": sum(len(v) for v in completed.values()),
           "home_field": home_field(fixed, prim["tasks"], tasks),
           "per_task": {t: {a: cells[(t, a)].get("grade") for a in ARMS} for t in s2_tasks},
           "sensitivities": sensitivities(fixed, completed, s2_tasks, tasks, raise_cells)}
    for a in ARMS:
        grades = Counter(cells[(t, a)]["grade"] for t in prim["tasks"])
        agree = Counter()
        for t in prim["tasks"]:
            s, g = cells[(t, a)]["submitted"], cells[(t, a)]["grade"]
            if s == "fixed":
                agree["fixed, agrees" if g in ("fixed", "fixed_with_regression") else "fixed, disagrees"] += 1
            elif s == "not_fixed":
                agree["not_fixed, agrees" if g == "not_fixed" else "not_fixed, disagrees"] += 1
            else:
                agree[s] += 1
        m = run_measures(cells, "resolution", prim["tasks"], a, led)
        nfixed = sum(fixed[(t, a)] for t in prim["tasks"])
        m["fixed"] = nfixed
        m["cost_per_fixed_usd"] = m["cost_total_usd"] / nfixed if nfixed else None
        m["wall_clock_s_per_fixed"] = m["wall_clock_s_total"] / nfixed if nfixed else None
        out.setdefault("arms", {})[a] = {"grades": dict(grades), "status_agreement": dict(agree), "runs": m,
                                         "spending": spending(cells, "resolution", s2_tasks, a, led)}
    return out


# ---------------------------------------------------------------- report

def pct(x) -> str:
    return "n/a" if x is None else f"{100 * x:.0f}%"


def ci_s(ci) -> str:
    return "n/a" if ci is None else f"{100 * ci[0]:.0f} to {100 * ci[1]:.0f}"


def usd(x) -> str:
    return "n/a" if x is None else f"${x:,.2f}"


def p_s(p) -> str:
    return "n/a" if p is None else f"{p:.3f}"


def primary_md(prim: dict, what: str) -> list[str]:
    n = len(prim["tasks"])
    lines = [f"{what}, over the {n} tasks every arm completed (95% paired bootstrap interval, in points):", "",
             "| Arm | Count | Rate | 95% interval | Over all its completed tasks | Its 95% interval |",
             "|---|---|---|---|---|---|"]
    for a, r in prim["arms"].items():
        lines.append(f"| {a} | {r['count']} of {r['n']} | {pct(r['rate'])} | {ci_s(r['ci'])} | "
                     f"{r['own_count']} of {r['own_n']} ({pct(r['own_rate'])}) | {ci_s(r['own_ci'])} |")
    lines += ["", "Pairs, on the tasks both arms completed (difference = first minus second; McNemar exact, two-sided, "
              "exploratory, no multiplicity correction; n/a when the pair has no task in common):", "",
              "| Pair | Tasks | Difference | 95% interval | Only first | Only second | McNemar p | Discordant tasks |",
              "|---|---|---|---|---|---|---|---|"]
    for p in prim["pairs"]:
        diff = "n/a" if p["difference"] is None else f"{100 * p['difference']:+.0f} points"
        lines.append(f"| {p['a']} vs {p['b']} | {p['n']} | {diff} | {ci_s(p['ci'])} | {p['only_a']} | {p['only_b']} | "
                     f"{p_s(p['mcnemar_p'])} | {', '.join(p['discordant_tasks']) or 'none'} |")
    return lines + [""]


def hf_md(hf: dict) -> list[str]:
    def f(x):
        return "n/a" if x is None else f"{100 * x:+.0f} points"
    return [f"Home-field delta ({hf['n_C']} C tasks, {hf['n_H']} H tasks): Claude arms against Ergo {f(hf['vs_ergo-1-0'])} "
            f"(C {f(hf['vs_ergo-1-0_C'])}, H {f(hf['vs_ergo-1-0_H'])}); against Kimi {f(hf['vs_kimi-k3-1'])} "
            f"(C {f(hf['vs_kimi-k3-1_C'])}, H {f(hf['vs_kimi-k3-1_H'])}).", ""]


def sens_md(sens: dict, what: str) -> list[str]:
    lines = []
    for name, s in sens.items():
        lines += [f"#### Sensitivity: {name}", ""]
        if s["cells_dropped"]:
            lines += ["Cells dropped: " + ", ".join(s["cells_dropped"]) + ".", ""]
        lines += primary_md(s["primary"], what) + hf_md(s["home_field"])
    return lines


def runs_md(runs: dict, stage2: bool) -> list[str]:
    per = "Cost per fixed task" if stage2 else "Cost per target found"
    key = "cost_per_fixed_usd" if stage2 else "cost_per_target_found_usd"
    n = next(iter(runs.values()))["tasks"]
    head = (f"Runs, over the same {n} tasks (cost Estimated from pi's token counts and harness/pricing.json, by run id "
            "from the ledger; per-run figures use the scored attempt, totals every attempt of those cells; "
            f"{per.lower()}{" and time per fixed task divide those totals by the fixed tasks among them" if stage2 else " divides that total by the targets found among them"}):")
    cols = ["Arm", "Scored runs", "Attempts", "Cost, all attempts", "Per run", per]
    if stage2:
        cols.append("Wall clock per fixed task")
    cols += ["As if uncached", "Cache-read share", "Wall clock per run", "Tool calls per run", "Blocked", "Retries",
             "Limit hits", "No submission", "Stop reasons"]
    lines = [head, "", "| " + " | ".join(cols) + " |", "|---" * len(cols) + "|"]
    for a, m in runs.items():
        row = [a, str(m["scored_runs"]), str(m["attempts"]), usd(m["cost_total_usd"]), usd(m["cost_per_run_usd"]), usd(m.get(key))]
        if stage2:
            row.append("n/a" if m["wall_clock_s_per_fixed"] is None else f"{m['wall_clock_s_per_fixed'] / 60:.1f} min")
        row += [usd(m["cost_as_if_uncached_usd"]), pct(m["cache_read_share"]),
                "n/a" if m["wall_clock_s_per_run"] is None else f"{m['wall_clock_s_per_run'] / 60:.1f} min",
                "n/a" if m["tool_calls_per_run"] is None else f"{m['tool_calls_per_run']:.0f}",
                str(m["tool_calls_blocked"]), str(m["provider_retries"]),
                ", ".join(f"{k} {v}" for k, v in m["limit_hits"].items()) or "none", str(m["no_submission"]),
                ", ".join(f"{k} {v}" for k, v in m["stop_reasons"].items()) or "n/a"]
        lines.append("| " + " | ".join(row) + " |")
    lines += ["", "Tokens, every attempt of those cells: " + "; ".join(
        f"{a} input {m['tokens']['input']:,}, output {m['tokens']['output']:,}, cache read {m['tokens']['cacheRead']:,}, "
        f"cache write {m['tokens']['cacheWrite']:,}" for a, m in runs.items()) + ".", ""]
    return lines


def spending_md(sp: dict, stage2: bool) -> list[str]:
    lines = ["Spending, every attempt of every cell in this view, whatever its state (ledger by run id):", "",
             "| Arm | Attempts | Failed attempts | Refusals before start | Run-error cells | Agent cost |"
             + ("" if stage2 else " Judge cost |"), "|---" * (6 if stage2 else 7) + "|"]
    for a, s in sp.items():
        lines.append(f"| {a} | {s['attempts']} | {s['failed_attempts']} | {s['refusals']} | {s['run_error_cells']} | "
                     f"{usd(s['cost_usd'])} |" + ("" if stage2 else f" {usd(s['judge_cost_usd'])} |"))
    missing = [x for s in sp.values() for x in s["not_in_ledger"]]
    lines += ["", ("Attempts the ledger has no agent cost for (their metrics' cost is used): " + ", ".join(missing) + "."
                   if missing else "Every attempt's agent cost is in the ledger.")
              + ("" if stage2 else " Judge cost is every judge call the ledger records under these runs, retries and "
                 "unfinished judging included. The second-look and extra-finds deciders run on Codex, outside the ledger."), ""]
    return lines


def cells_md(cells: dict, view_tasks: list[str], tasks: dict, per_task: dict, value) -> list[str]:
    lines = ["| Task | Batch | Provenance | Scope | Source files in scope | Known defects | " + " | ".join(ARMS) + " |",
             "|---" * (6 + len(ARMS)) + "|"]
    for t in view_tasks:
        info = tasks[t]
        row = [value(cells[(t, a)], per_task[t][a]) for a in ARMS]
        lines.append(f"| {t} | {info['batch']} | {info['provenance']} | `{info['scope']}` | {info['scope_files']} | "
                     f"{len(info['known'])} | " + " | ".join(row) + " |")
    return lines + [""]


def secondary_md(sec: dict, what: str) -> list[str]:
    lines = [f"Secondary, {what} (recall: matched known defects over known defects in scope, per task, averaged; "
             "precision: known_defect and other_real_defect over those and false_positive, pooled; without duplicates: "
             "a repeat match of a defect the run already matched dropped):", "",
             "| Arm | Recall | 95% interval | Precision | 95% interval | Without duplicates | 95% interval | Findings | "
             "known | other real | false positive | unclear | unparsed | Duplicates |", "|---" * 14 + "|"]
    for a, s in sec.items():
        l = s["labels"]
        lines.append(f"| {a} | {pct(s['recall'])} | {ci_s(s['recall_ci'])} | {pct(s['precision'])} | {ci_s(s['precision_ci'])} | "
                     f"{pct(s['precision_no_duplicates'])} | {ci_s(s['precision_no_duplicates_ci'])} | {s['findings']} | "
                     f"{l['known_defect']} | {l['other_real_defect']} | {l['false_positive']} | {l['unclear']} | "
                     f"{l['unparsed']} | {s['duplicates']} |")
    return lines + [""]


EXTRA = {"pilot": "Batch 1 (pilot, retrospective)", "batch2": "Batch 2 (prospective)", "all": "All tasks"}


def stage1_md(v: dict, cells: dict, tasks: dict, cohort_key: str) -> list[str]:
    lines = []
    for c, s in v["second_look"].items():
        if s["state"] == "not run":
            lines.append(f"Second look, {c}: not run yet.")
        else:
            lines.append(f"Second look, {c}: {s['selected']} labels selected; decided {s['decided']}, undecided "
                         f"{s['undecided']} (the judge's label stands), pending {s['pending']}. Agreement over the decided: "
                         f"{s['agree']} of {s['decided']}; both `known_defect` {s['both_known']}, of which the same defect "
                         f"{s['both_known_same_defect']} ([SECOND_LOOK.md](stage1/SECOND_LOOK.md)).")
    lines += ["", ("**Provisional: the second look is not complete for this view, so the labels below marked "
                   "adjudicated are the judge's.**" if v["provisional"] else
                   "Labels: the adjudicated set, primary; the judge's set follows in full."), ""]
    adj, jud = v["adjudicated"], v["judge"]
    name = "Target found, adjudicated labels" + (" (provisional: the judge's)" if v["provisional"] else "")
    lines += primary_md(adj["primary"], name) + hf_md(adj["home_field"])
    lines += secondary_md(adj["secondary"], "adjudicated labels" + (" (provisional: the judge's)" if v["provisional"] else ""))
    lines += ["### Sensitivities, adjudicated labels", ""] + (sens_md(adj["sensitivities"], name) or ["None apply.", ""])
    lines += ["### The judge's labels", ""] + primary_md(jud["primary"], "Target found, the judge's labels")
    lines += hf_md(jud["home_field"]) + secondary_md(jud["secondary"], "the judge's labels")
    lines += ["### Tasks and cells", "", "Target found per arm, adjudicated labels; the cell's state where it has no result:", ""]
    lines += cells_md(cells, v["tasks"], tasks, adj["per_task"], lambda c, x: c["state"] if x is None else ("found" if x else "-"))
    lines += ["### Runs and spending", ""] + runs_md(v["runs"], False) + spending_md(v["spending"], False)
    ef = ROOT / "results" / "stage1" / "EXTRA_FINDS.md"
    lines += ["### Extra finds", "",
              (f"Per arm, the distinct issues its findings report and how many Medplum fixed later, extra and known "
               f"apart: [EXTRA_FINDS.md](stage1/EXTRA_FINDS.md), section \"{EXTRA[cohort_key]}\"."
               if ef.exists() else "Not run yet (grading/extra_finds.py report writes results/stage1/EXTRA_FINDS.md).")
              + " Batch 1 is scored retrospectively and batch 2 prospectively.", ""]
    return lines


def no_submission_md(cells: dict, stage: str) -> list[str]:
    rows = [(c["task"], c["arm"], c["run_id"], c["metrics"]) for c in cells.values()
            if "metrics" in c and not c["metrics"]["submission_accepted"]]
    if not rows:
        return ["Runs without an accepted submission: none.", ""]
    lines = ["Runs without an accepted submission (stop reason: the provider's last `stopReason`; stopped by: the "
             "runner's cause, when it stopped pi):", "", "| Task | Arm | Run | Stop reason | Stopped by | Limit hit |",
             "|---|---|---|---|---|---|"]
    lines += [f"| {t} | {a} | {r} | {m['stop_reason']} | {m.get('stopped_by') or 'none'} | {m['limit_hit'] or 'none'} |"
              for t, a, r, m in sorted(rows)]
    return lines + [""]


def reruns_md(cells: dict) -> list[str]:
    """Amendments 3 and 4: each rerun cell's replaced first run and its cost, next to the scored rerun."""
    rows = sorted((c["task"], c["arm"], c["replaced"][0], c) for c in cells.values() if c["replaced"])
    if not rows:
        return ["Rerun cells (amendments 3 and 4): none.", ""]
    lines = ["Rerun cells (amendments 3 and 4: a run that the $10 run spend limit stopped, or that ended on a provider "
             "error, before any accepted submission is run again once; the rerun is the scored run). The first runs' "
             "cost is in \"Cost, all attempts\" and in the spending tables, not in the per-run figures:", "",
             "| Task | Arm | First run | How it ended | First run cost | Scored rerun | Rerun cost |", "|---|---|---|---|---|---|---|"]
    total = 0.0
    for t, a, first, c in rows:
        m = attempt_metrics("identification", first)
        total += m["cost_usd"]
        how = "stopped at the run spend limit" if m["limit_hit"] == "run_spend_limit" else "provider error"
        lines.append(f"| {t} | {a} | {first['run_id']} | {how} | {usd(m['cost_usd'])} | {c['run_id']} | {usd(c['metrics']['cost_usd'])} |")
    return lines + ["", f"{len(rows)} rerun cells; their first runs cost {usd(total)}.", ""]


def limit_md(cells: dict, stage_name: str) -> list[str]:
    rules = {a: limit_rule(cells, a) for a in ARMS}
    met = [a for a, r in rules.items() if r["met"]]
    return [f"Limit rule, {stage_name} (more than 20% of an arm's scored runs hit the wall-clock or tool-call limit "
            "raises both limits for the full run): " + "; ".join(
                f"{a} {r['hits']} of {r['runs']} ({pct(r['share'])})" for a, r in rules.items())
            + (". Met for " + ", ".join(met) + "." if met else ". Met for no arm."), ""]


def routing_md(batches: list[dict], cells_by_stage: dict) -> list[str]:
    lines = ["| Batch | Stage | Arms | Runs scored | Routing |", "|---|---|---|---|---|"]
    for b in batches:
        tagged = {c["tagged"] for cells in cells_by_stage.values() for c in cells.values()
                  if c.get("batch") == b["batch_id"] and "tagged" in c}
        route = {frozenset({True}): "tagged inference profiles", frozenset({False}): "model id"}.get(frozenset(tagged), "mixed" if tagged else "n/a")
        n = sum(c.get("batch") == b["batch_id"] and "metrics" in c for cells in cells_by_stage.values() for c in cells.values())
        lines.append(f"| {b['batch_id']} | {b['stage']} | {', '.join(sorted({j['arm'] for j in b['jobs']}))} | {n} | {route} |")
    return lines + [""]


def limitations_md() -> list[str]:
    """The prereg's "Known limitations", as written, and the limitations its amendments add."""
    text = PREREG.read_text()
    block = text.split("## Known limitations", 1)[1].split("\n## ", 1)[0]
    items = [l for l in block.splitlines() if l.startswith("- ")]
    return (["From the prereg's \"Known limitations\":", ""] + items
            + ["", "Added by the amendments:", "",
               "- Several tasks are related snapshots: a32383a92's parent is the fix of pilot task b76465949, 8e57e7b6e's "
               "parent is pilot task a1d205f2d's fix, 60ef14526's parent is batch 2 task c7b99a377's fix, and many tasks "
               "share files (amendment 2).",
               "- Stage 2 covers the 11 tasks that passed amendment 1's validation; the decision to stop there was made "
               "after the ceiling result on them was seen (amendment 2).",
               "- Ten of amendment 1's fresh fixes were written by blind Opus 5.5 subagents, a contestant family "
               "(amendment 1).",
               "- Batch 2 and the 30-task view were decided after the 14-task results were seen; the 30-task view is "
               "exploratory (amendment 2).", ""])


def code_state() -> dict:
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", "grading/analyze.py", str(PREREG.relative_to(ROOT))],
                           capture_output=True, text=True).stdout.strip()
    return {"head": head, "analysis_sha256": sha256(Path(__file__).read_bytes()), "prereg_sha256": sha256(PREREG.read_bytes()),
            "uncommitted": bool(dirty)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", default=str(ROOT / "results"))
    args = ap.parse_args()
    try:
        tasks = load_tasks()
        all1 = sorted(tasks, key=lambda t: (tasks[t]["batch"] != "pilot", t))
        s2_tasks = [t for t in all1 if tasks[t]["batch"] == "pilot" and t not in STAGE2_LEFT_OUT]
        batches, led, seen = load_batches(), ledger_view(), {}
        c1 = load_cells("identification", all1, batches, seen)
        c2 = load_cells("resolution", s2_tasks, batches, seen)
        summary = stage1_labels(c1, tasks)
        for cell in c1.values():
            if cell["state"] == "scored":
                for s in ("judge", "adjudicated"):
                    cell[s + "_m"] = stage1_measures(cell[s], tasks[cell["task"]])
        stage2_grades(c2)
        held = {r["name"]: raise_only(r, batches, led, tasks) for r in RAISES}
        raise_cells = {st: {} for st in STAGE_DIR}  # per stage: a raise's name -> the scored cells only it let run
        for r in RAISES:
            cells = c1 if r["stage"] == "identification" else c2
            raise_cells[r["stage"]][r["name"]] = {(c["task"], c["arm"]) for c in cells.values()
                                                  if c.get("run_id") in held[r["name"]] and c["state"] == "scored"}
        views = {
            "pilot": ("batch 1 (pilot)", [t for t in all1 if tasks[t]["batch"] == "pilot"]),
            "batch2": ("batch 2", [t for t in all1 if tasks[t]["batch"] == "batch2"]),
            "all": ("both batches (exploratory)", all1),
        }
        s1 = {k: stage1_view(ts, c1, tasks, summary, led, raise_cells["identification"]) for k, (_, ts) in views.items()}
        s2 = stage2_view(c2, s2_tasks, tasks, led, raise_cells["resolution"])
        recon = {st: ledger_reconcile(batches, led, st) for st in STAGE_DIR}
    except Stop as e:
        sys.exit(str(e))
    code = code_state()
    states1, states2 = Counter(c["state"] for c in c1.values()), Counter(c["state"] for c in c2.values())
    lines = ["# Readout", "",
             f"Written by [grading/analyze.py](../grading/analyze.py) from the results on disk at commit {code['head']}"
             f"{' with uncommitted changes to the analysis or the prereg' if code['uncommitted'] else ''}; analysis "
             f"sha256 `{code['analysis_sha256'][:16]}`, prereg sha256 `{code['prereg_sha256'][:16]}`. The definitions are "
             "in [prereg/two-stage-pilot.md](../prereg/two-stage-pilot.md) (\"Analysis\" and amendment 2). Rates over the "
             "tasks every arm completed; intervals are 95% paired bootstraps over tasks (10,000 resamples, NumPy "
             "default_rng(20261210)); p-values are exploratory.", "",
             "Stage 1 cells, 30 tasks by 4 arms: " + ", ".join(f"{k} {v}" for k, v in sorted(states1.items())) + ". "
             "Stage 2 cells, 11 tasks by 4 arms: " + ", ".join(f"{k} {v}" for k, v in sorted(states2.items())) + ".", "",
             "Stage 2 is the 11 tasks that passed amendment 1's validation. The owner stopped Stage 2 there after the "
             "ceiling result on them was seen (amendment 2); left out: "
             + "; ".join(f"{t} ({r})" for t, r in STAGE2_LEFT_OUT.items()) + ".", "",
             "Spend-limit raises, judged against the limits before each (\"Run order\" item 6), by replaying the "
             "launcher's start rule over the recorded attempts: "
             + "; ".join(f"{name} ({r['stage']}{', ' + r['batch'] if r['batch'] else ''}), {len(cs)} cells could only "
                         "run because of it" + (" (" + ", ".join(sorted(f'{t} {a}' for t, a in cs)) + ")" if cs else "")
                         for r in RAISES for name, cs in [(r["name"], raise_cells[r["stage"]][r["name"]])])
             + ". Their sensitivity tables follow each view.", "",
             "Ledger reconciliation: " + "; ".join(
                 f"{st} agent spending on its run ids {usd(r['ledger_usd'])}, of which outside every batch "
                 f"{usd(sum(r['outside_batches'].values()))} ({len(r['outside_batches'])} runs: "
                 + (", ".join(sorted(r["outside_batches"])) or "none") + ")" for st, r in recon.items()) + ".", "",
             "Routing per batch (amendment of 2026-12-09):", ""] + routing_md(batches, {"identification": c1, "resolution": c2})
    for key, (label, ts) in views.items():
        v = s1[key]
        lines += [f"## Stage 1, {label}: {len(ts)} tasks, {v['completed']} of {v['scheduled']} cells completed", ""]
        lines += stage1_md(v, c1, tasks, key)
    lines += [f"## Stage 1, every scored run", ""] + limit_md(c1, "Stage 1, all 30 tasks") + no_submission_md(c1, "identification") + reruns_md(c1)
    lines += [f"Incident: {INCIDENTS[k]} ({k[1]}, {k[2]})." for k in INCIDENTS if k[0] == "identification"] + [""]
    lines += [f"## Stage 2, batch 1: {len(s2_tasks)} tasks, {s2['completed']} of {s2['scheduled']} cells completed", ""]
    s2name = "Fixed (graded `fixed`; `fixed_with_regression` counts as not fixed)"
    lines += primary_md(s2["primary"], s2name)
    lines += ["Grades: " + "; ".join(f"{a} " + (", ".join(f"{k} {v}" for k, v in sorted(x["grades"].items())) or "none")
                                     for a, x in s2["arms"].items()) + ".", ""]
    lines += hf_md(s2["home_field"])
    lines += ["Status agreement (the submitted status against the grade; `fixed` agrees with `fixed` or "
              "`fixed_with_regression`): " + "; ".join(f"{a} " + (", ".join(f"{k} {v}" for k, v in sorted(x["status_agreement"].items())) or "none")
                                                     for a, x in s2["arms"].items()) + ".", ""]
    lines += ["### Sensitivities", ""] + (sens_md(s2["sensitivities"], s2name) or ["None apply.", ""])
    lines += ["### Tasks and cells", "", "Grade per arm; the cell's state where it has no grade:", ""]
    lines += cells_md(c2, s2_tasks, tasks, s2["per_task"], lambda c, x: c["state"] if x is None else x)
    lines += ["### Runs and spending", ""] + runs_md({a: x["runs"] for a, x in s2["arms"].items()}, True)
    lines += spending_md({a: x["spending"] for a, x in s2["arms"].items()}, True)
    lines += limit_md(c2, "Stage 2") + no_submission_md(c2, "resolution")
    lines += ["## Known limitations", ""] + limitations_md()
    out = Path(args.out_dir)
    (out / "READOUT.md").write_text("\n".join(lines))
    data = {"code": code, "stage1": s1, "stage2": s2, "ledger": recon, "raises": {k: sorted(f"{t} {a}" for t, a in v) for st in raise_cells.values() for k, v in st.items()},
            "raise_replay_held_runs": held, "tasks": tasks,
            "cells": {"stage1": {f"{t} {a}": {k: v for k, v in c.items() if not k.endswith("_m") and k not in ("judge", "adjudicated")}
                                 for (t, a), c in c1.items()},
                      "stage2": {f"{t} {a}": c for (t, a), c in c2.items()}}}
    (out / "readout.json").write_text(json.dumps(data, indent=1, default=lambda o: dict(o) if isinstance(o, Counter) else str(o)) + "\n")
    print(f"wrote {out / 'READOUT.md'} and {out / 'readout.json'}")


if __name__ == "__main__":
    main()
