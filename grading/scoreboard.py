"""Working scoreboard: one table per stage, rebuilt from the run records after every batch.

Writes results/SCOREBOARD.md. It is a quick reference while batches run, not the readout: Stage 1 counts are the
judge's first-pass labels (no second look), "other real" labels are unverified and not deduplicated, and there are
no intervals or tests (grading/analyze.py computes the pre-registered analysis).

A cell's scored run is the last completed attempt of its job in results/batches/<s1|s2>-*/batch.json. Calls nothing.

Usage: uv run grading/scoreboard.py
"""

from __future__ import annotations

import csv
import glob
import json
import statistics
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "harness"))
import batch  # noqa: E402
import ledger  # noqa: E402

ARMS = {"ergo-1-0": "Ergo", "sonnet-5-5": "Sonnet 5.5", "opus-5-5": "Opus 5.5", "kimi-k3-1": "Kimi K3.1"}
OUT = ROOT / "results" / "SCOREBOARD.md"


def tsv(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader((line for line in f if not line.startswith("#")), delimiter="\t"))


REPLACED: dict[tuple[str, str], list[Path]] = defaultdict(list)  # (task, arm) -> earlier completed runs a rerun replaced


def scored(prefix: str, stage: str, folder: str) -> dict[tuple[str, str], Path]:
    """(task, arm) -> the run folder of the cell's last completed attempt. Earlier completed runs go to REPLACED."""
    cells = {}
    for path in sorted(glob.glob(str(ROOT / "results" / "batches" / f"{prefix}-*" / "batch.json"))):
        b = json.loads(Path(path).read_text())
        if b.get("stage") != stage:
            continue
        for job in b["jobs"]:
            done = [a for a in job.get("attempts", []) if a.get("status") == "done" and a.get("run_id")]
            if done and job["arm"] in ARMS:
                key, runs = (job["task"], job["arm"]), [ROOT / "results" / folder / a["run_id"] for a in done]
                REPLACED[key] += ([cells[key]] if key in cells else []) + runs[:-1]
                cells[key] = runs[-1]
    return cells


def load(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None


def med(xs: list[float], fmt: str) -> str:
    return fmt.format(statistics.median(xs)) if xs else "-"


def money(x: float) -> str:
    return f"${x:,.2f}"


def pivot(metrics: list[str], cols: dict[str, list[str]]) -> list[str]:
    """Metrics as rows, models as columns. cols: model name -> one cell per metric."""
    lines = ["| | " + " | ".join(cols) + " |", "|---|" + "---|" * len(cols)]
    return lines + [f"| {m} | " + " | ".join(c[k] for c in cols.values()) + " |" for k, m in enumerate(metrics)]


def stage1_table(cells: dict, tasks: list[str]) -> list[str]:
    metrics = ["Tasks judged", "Targets found", "Known defects found", "Other real (unverified)", "Unclear",
               "False positive", "Findings", "No report: stopped at the $10 run limit", "No report: provider error",
               "No report: other", "Agent cost", "Cost per target", "Median run time", "Median turns",
               "Median tool calls", "Rerun cells (amendments 3 and 4)", "Cost of the replaced first runs"]
    cols = {}
    for arm, name in ARMS.items():
        n = c = judged = 0
        first_runs = [r for t in tasks for r in REPLACED.get((t, arm), [])]
        first_cost = sum((load(r / "metrics.json") or {}).get("cost_usd", 0.0) for r in first_runs)
        tot = defaultdict(int)
        cost, wall, turns, tools = 0.0, [], [], []
        for t in tasks:
            run = cells.get((t, arm))
            if run is None:
                continue
            n += 1
            j = load(run / "judge_stage1.json")
            if j is None:  # run but not judged yet: counted in the first row only, so every figure covers the same runs
                continue
            judged += 1
            m = load(run / "metrics.json") or {}
            cost += m.get("cost_usd", 0.0)
            wall.append(m.get("wall_clock_s", 0.0))
            turns.append(m.get("turns", 0))
            tools.append(m.get("tool_calls", 0))
            if not m.get("submission_accepted"):
                why = ("limit" if m.get("limit_hit") == "run_spend_limit" else
                       "provider" if m.get("stop_reason") == "error" else "other")
                tot["no_report_" + why] += 1
            s = j["summary"]
            for k in ("known_found", "known_open", "other_real_defect", "unclear", "false_positive", "findings"):
                tot[k] += s[k]
            c += bool(s["target_found"])
        pending = f" ({n - judged} run, not judged)" if n > judged else ""
        first = f"{judged} of {len(tasks)}{pending}"
        if not judged:
            cols[name] = [first] + ["-"] * (len(metrics) - 1)
            continue
        cols[name] = [first, str(c), f"{tot['known_found']} of {tot['known_open']}", str(tot["other_real_defect"]),
                      str(tot["unclear"]), str(tot["false_positive"]), str(tot["findings"]), str(tot["no_report_limit"]),
                      str(tot["no_report_provider"]), str(tot["no_report_other"]), money(cost),
                      money(cost / c) if c else "-", med(wall, "{:.0f} s"), med(turns, "{:.0f}"), med(tools, "{:.0f}"),
                      str(len({r.name.split("-s1-")[0] for r in first_runs})), money(first_cost)]
    return pivot(metrics, cols)


def target_grid(cells: dict, groups: list[tuple[str, list[str]]]) -> list[str]:
    lines = ["| Task | Batch | " + " | ".join(ARMS.values()) + " |", "|---|---|" + "---|" * len(ARMS)]
    for label, tasks in groups:
        for t in tasks:
            row = []
            for arm in ARMS:
                run = cells.get((t, arm))
                j = load(run / "judge_stage1.json") if run else None
                row.append("" if run is None else "run" if j is None else "found" if j["summary"]["target_found"] else "-")
            lines.append(f"| {t} | {label} | " + " | ".join(row) + " |")
    return lines


def stage2_table(cells: dict) -> list[str]:
    metrics = ["Tasks graded", "Fixed", "Agent cost", "Cost per fix", "Median run time", "Median turns"]
    cols = {}
    for arm, name in ARMS.items():
        runs = [r for (t, a), r in cells.items() if a == arm]
        if not runs:
            cols[name] = ["0"] + ["-"] * (len(metrics) - 1)
            continue
        grades = [(load(r / "grade.json") or {}).get("outcome") for r in runs]
        ms = [load(r / "metrics.json") or {} for r in runs]
        fixed, cost = sum(g == "fixed" for g in grades), sum(m.get("cost_usd", 0.0) for m in ms)
        cols[name] = [str(len(runs)), str(fixed), money(cost), money(cost / fixed) if fixed else "-",
                      med([m.get("wall_clock_s", 0.0) for m in ms], "{:.0f} s"), med([m.get("turns", 0) for m in ms], "{:.0f}")]
    return pivot(metrics, cols)


def extra_finds_table() -> list[str]:
    """The all-tasks table of results/stage1/EXTRA_FINDS.md (written by grading/extra_finds.py report), models as
    columns. Empty until that report exists."""
    path = ROOT / "results" / "stage1" / "EXTRA_FINDS.md"
    if not path.exists():
        return ["Not run yet."]
    rows = [l.strip("|").split("|") for l in path.read_text().split("## All tasks", 1)[1].split("\n## ", 1)[0].splitlines()
            if l.startswith("|") and not l.startswith("|---")]
    head, by_arm = [h.strip() for h in rows[0]], {r[0].strip(): [c.strip() for c in r] for r in rows[1:]}
    col = {h: i for i, h in enumerate(head)}
    cols = {}
    for arm, name in ARMS.items():
        r = by_arm[arm]
        fixed, _, rest = r[col["Fixed by Medplum (extra / known)"]].partition(" (")
        extra, known = rest.rstrip(")").split(" / ")
        cols[name] = [r[col["Distinct claimed issues (unverified)"]], fixed, extra, known, r[col["Partly mitigated"]],
                      r[col["Rejected by owner"]]]
    return pivot(["Distinct claimed issues (unverified)", "Issues Medplum fixed later (owner-confirmed)",
                  "of which extra (not a known defect of the task)", "of which a known defect of the task",
                  "Partly mitigated", "Matches the owner rejected"], cols)


def main() -> None:
    pilot = [r["commit"] for r in tsv(ROOT / "catalogue" / "pilot.tsv") if r.get("role") == "pilot"]
    batch2 = [r["commit"] for r in tsv(ROOT / "catalogue" / "batch2.tsv") if r.get("status") == "drawn"]
    s1 = scored("s1", "identification", "stage1")
    s2 = scored("s2", "resolution", "stage2")
    head = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    spend, _ = batch.history()  # the launcher's own per-arm figure, the one it holds against each ceiling
    lines = ["# Scoreboard", "",
             f"Rebuilt {now} at `{head}` by [grading/scoreboard.py](../grading/scoreboard.py) from the run records (Measured). "
             "A working reference, not the readout.", "",
             "- Find counts are the judge's first-pass labels; the second look has not run.",
             "- \"Other real\" is the judge's label on a finding that matches no known defect. These are unverified and "
             "not deduplicated: the same bug is counted once per report. Not for the post.",
             "- \"No report\" counts runs that ended without an accepted submission; they score as nothing found. "
             "Runs before amendment 3 (2026-12-10) had no warning before the $10 run limit.",
             "- A rerun cell is scored on its rerun (amendment 3: runs the $10 limit stopped before any report; amendment 4: runs a provider error ended before any report; each run again "
             "once with the warning). The replaced first runs' cost is shown in its own row and is not in \"Agent cost\".",
             "- Cost is the agent's Bedrock cost for the judged runs, without the cost of judging. Run time is wall clock per run.",
             "", "## Find: all 30 tasks", "", *stage1_table(s1, pilot + batch2),
             "", f"## Find: batch 1 ({len(pilot)} tasks)", "", *stage1_table(s1, pilot),
             "", f"## Find: batch 2 ({len(batch2)} tasks)", "", *stage1_table(s1, batch2),
             "", "## Find: target found, per task", "",
             "\"found\": the judge matched a finding to the task's own defect. \"-\": judged, not found. \"run\": run, not "
             "judged yet. Blank: not run.", "", *target_grid(s1, [("1", pilot), ("2", batch2)]),
             "", "## Find: extra finds (all 30 tasks)", "",
             "Reports merged into issues and checked against Medplum's later commits; an issue counts once per model. "
             "Detail, method and limits: [stage1/EXTRA_FINDS.md](stage1/EXTRA_FINDS.md).", "", *extra_finds_table(),
             "", "## Fix (11 tasks, hidden tests)", "", *stage2_table(s2),
             "", "## Spend", "",
             f"Ledger total {money(ledger.total())} of the {money(ledger.CAP_USD)} cap (no run starts above "
             f"{money(ledger.START_LIMIT_USD)}). It includes judging and the runs before the pilot.", "",
             *pivot(["Batch spend, both stages", "Ceiling"],
                    {name: [money(spend.get(arm, 0.0)), money(batch.ARM_CEILING_USD[arm])] for arm, name in ARMS.items()})]
    OUT.write_text("\n".join(lines) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
