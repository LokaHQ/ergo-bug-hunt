"""Data for the blog post's figures: one row per scored run, from finished results. Calls no model.

Reads results/readout.json (grading/analyze.py), each scored run's judge labels, metrics and trace
(events.jsonl.gz, local or restored from S3), and the per-report credits of the extra-finds check
(results/stage1/extra_finds/attribution.jsonl, local). Writes post/data.json.

Per Find run it counts the findings in five groups, each finding in the first that fits:
  target      the judge matched it to the task's own defect
  known       the judge matched it to another defect known to be open
  fixed_later the extra-finds check credited it with a fix Medplum made later (owner-confirmed)
  unverified  the judge called it another real defect or unclear, and nothing confirmed it
  false_pos   the judge called it a false positive
and it turns the trace into steps: one per reasoning block and one per tool call, each tool call put in a
category by its tool or, for bash, by the first known command in the command line. by_tool and by_purpose hold
the same tool calls turn by turn ("|" between turns): once by the tool the model called, once by that category.

For the "how they reason" figures it also records, per Find run and with no file name kept:
  heat        one letter per tool call: h it opened a file the real fix changed, w it stayed in that file's folder
              (another file there, or a listing or search of exactly that folder), c it looked elsewhere, n no path
  opened      how many calls opened (read, or searched by name) each file of the task's folders (the files in a fixed order; fix_files marks the fixed ones)
  turn_tokens the output tokens of each turn that made a tool call, as the provider reported them
A path counts when it names a file or folder that exists in the snapshot; shell commands are followed through cd.

It also dates each task (the fix commit and the snapshot before it, from a local Medplum clone at ~/code/medplum)
and lists the issues Medplum fixed later with dates and arms only: no finding text, file or commit.

Usage: uv run post/build_data.py
"""
from __future__ import annotations

import csv
import gzip
import json
import posixpath
import re
import shlex
import statistics
import subprocess
from collections import Counter, defaultdict
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARMS = {"ergo-1-0": "Ergo", "kimi-k3-1": "Kimi K3.1", "sonnet-5-5": "Sonnet 5.5", "opus-5-5": "Opus 5.5"}

# Step categories. One letter each, so a run's steps fit in a string.
SEARCH, READ, PROBE, SUBMIT, OTHER, THINK = "s", "r", "p", "x", "o", "t"
BASH = {**dict.fromkeys(("grep", "rg", "find", "ls", "fd", "tree"), SEARCH),
        **dict.fromkeys(("sed", "cat", "nl", "head", "tail", "awk", "less", "wc"), READ),
        **dict.fromkeys(("npx", "npm", "pnpm", "node", "python3", "python", "vitest", "jest", "tsx", "tsc", "curl",
                         "psql", "redis-cli", "sleep", "rm", "cp", "mv", "mkdir", "tee", "touch", "patch"), PROBE)}
BY_TOOL = {"bash": "b", "read": READ, "grep": SEARCH, "find": SEARCH, "ls": SEARCH, "edit": PROBE, "write": PROBE,
           "submit_findings": SUBMIT, "submit_resolution": SUBMIT}  # as TOOL, with bash kept apart
MEDPLUM = Path.home() / "code" / "medplum"
TOOL = {"read": READ, "grep": SEARCH, "find": SEARCH, "ls": SEARCH, "edit": PROBE, "write": PROBE,
        "submit_findings": SUBMIT, "submit_resolution": SUBMIT}


def category(name: str, command: str | None) -> str:
    if name != "bash":
        return TOOL.get(name, OTHER)
    for token in re.split(r"[\s;|&()]+", command or ""):
        hit = BASH.get(token.rsplit("/", 1)[-1])
        if hit:
            return hit
    return OTHER


# Commands that name a file without showing its text, and searches (a search over a wildcard is not a read of each file).
LISTING = {"ls", "wc", "find", "tree", "git", "fd", "du", "stat", "file", "npx", "npm", "pnpm", "yarn", "vitest", "jest"}
SEARCH_CMDS = {"grep", "egrep", "rg", "ag"}


def touched(name: str, args: dict, files: set, dirs: set, children: dict) -> tuple[set, set]:
    """The snapshot files one tool call opened, and the folders it listed or searched."""
    def rel(p: str, cwd: str = "/workspace") -> str | None:
        q = posixpath.normpath(posixpath.join(cwd, p))
        return "" if q == "/workspace" else q[len("/workspace/"):] if q.startswith("/workspace/") else None

    opened, looked = set(), set()
    if name != "bash":
        q = rel(args["path"]) if isinstance(args.get("path"), str) else None
        if q in files:
            opened.add(q) if name in ("read", "edit", "write", "grep") else looked.add(posixpath.dirname(q))
        elif q in dirs:
            looked.add(q)
        return opened, looked
    cwd = "/workspace"
    for line in str(args.get("command") or "").split("\n"):
        try:
            lx = shlex.shlex(line, posix=True, punctuation_chars=True)
            lx.whitespace_split = True
            toks = list(lx)
        except ValueError:
            toks = line.split()
        seg: list[str] = []
        for t in [*toks, ";"]:
            if not (t and set(t) <= set(";&|()<>")):
                seg.append(t)
                continue
            if seg[:1] == ["cd"] and len(seg) > 1:
                cwd = posixpath.normpath(posixpath.join(cwd, seg[1]))
            for a in seg[1:]:
                q = None if a.startswith("-") else rel(a, cwd)
                if q is None:
                    continue
                if any(c in a for c in "*?["):
                    hits = [f for f in children.get(posixpath.dirname(q), ()) if fnmatch(posixpath.basename(f), posixpath.basename(q))]
                    if hits:
                        looked.add(posixpath.dirname(q)) if seg[0] in LISTING | SEARCH_CMDS else opened.update(hits)
                elif q in files:
                    looked.add(posixpath.dirname(q)) if seg[0] in LISTING else opened.add(q)
                elif q in dirs and seg[0] != "cd":
                    looked.add(q)
            seg = []
    return opened, looked


def snapshot(parent: str, commit: str, scope: str) -> dict:
    """A task's snapshot: every file and folder, the files of its scope folders, and the source files the real fix changed."""
    git = lambda *a: subprocess.run(["git", "-C", str(MEDPLUM), *a], check=True, capture_output=True, text=True).stdout.split("\n")
    files = {f for f in git("ls-tree", "-r", "--name-only", parent) if f}
    dirs, children = {""}, defaultdict(list)
    for f in files:
        children[posixpath.dirname(f)].append(f)
        d = posixpath.dirname(f)
        while d and d not in dirs:
            dirs.add(d)
            d = posixpath.dirname(d)
    folders = [x.strip() for x in scope.split(",")]
    fixed = {f for f in git("diff", "--name-only", parent, commit) if f in files and ".test." not in f}
    return {"files": files, "dirs": dirs, "children": children, "fixed": fixed, "fixed_dirs": {posixpath.dirname(f) for f in fixed},
            "scope": sorted(f for f in files if any(f.startswith(x + "/") for x in folders))}


def reasoning(calls: list, snap: dict) -> dict:
    """heat and opened for one run (see the module docstring)."""
    heat, opened_n = "", Counter()
    for name, args in calls:
        opened, looked = touched(name, args, snap["files"], snap["dirs"], snap["children"])
        opened_n.update(opened)
        heat += ("h" if opened & snap["fixed"] else
                 "w" if {posixpath.dirname(f) for f in opened} & snap["fixed_dirs"] or looked & snap["fixed_dirs"] else
                 "c" if opened or looked else "n")
    inside = set(snap["scope"])
    return {"heat": heat, "opened": [opened_n[f] for f in snap["scope"]],
            "opened_outside": sum(1 for f in opened_n if f not in inside)}


def tsv(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader((l for l in f if not l.startswith("#")), delimiter="\t"))


def load(path: Path):
    return json.loads(path.read_text())


def trace(path: Path) -> dict:
    """A run's steps in order, with the seconds the model spent generating and the seconds tools ran."""
    ends, turns = {}, []
    with gzip.open(path, "rt") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "tool_execution_end":
                ends[e["toolCallId"]] = e.get("durationMs") or 0
            elif e.get("type") == "turn_end" and e["message"].get("role") == "assistant":
                turns.append(e["message"])
    steps, calls, model_s, tool_s, think_chars, hidden = [], Counter(), 0.0, Counter(), 0, 0
    by_tool, by_purpose, raw, turn_tokens = [], [], [], []
    for m in turns:
        model_s += (m.get("durationMs") or 0) / 1000
        mine = [b for b in m.get("content", []) if b["type"] == "toolCall"]
        if mine:
            raw += [(b["name"], b.get("arguments") or {}) for b in mine]
            turn_tokens.append((m.get("usage") or {}).get("output") or 0)
            by_tool.append("".join(BY_TOOL.get(b["name"], OTHER) for b in mine))
            by_purpose.append("".join(category(b["name"], (b.get("arguments") or {}).get("command")) for b in mine))
        for b in m.get("content", []):
            if b["type"] == "thinking":
                steps.append(THINK)
                hidden += bool(b.get("redacted"))
                think_chars += 0 if b.get("redacted") else len(b.get("thinking", ""))
            elif b["type"] == "toolCall":
                c = category(b["name"], (b.get("arguments") or {}).get("command"))
                steps.append(c)
                calls[c] += 1
                tool_s[c] += ends.get(b["id"], 0) / 1000
    return {"steps": "".join(steps), "by_tool": "|".join(by_tool), "by_purpose": "|".join(by_purpose), "turn_tokens": turn_tokens,
            "_raw": raw, "calls": dict(calls), "model_s": round(model_s, 1),
            "tool_s": {k: round(v, 1) for k, v in tool_s.items()}, "turns": len(turns),
            "think_blocks": steps.count(THINK), "think_hidden": hidden, "think_chars": think_chars}


def commit_date(commit: str) -> str:
    """The committer date of a Medplum commit, as YYYY-MM-DD."""
    return subprocess.run(["git", "-C", str(MEDPLUM), "log", "-1", "--format=%cs", commit], check=True,
                          capture_output=True, text=True).stdout.strip()


def main() -> None:
    rd = load(ROOT / "results" / "readout.json")
    drawn = {r["commit"]: r for name in ("pilot.tsv", "batch2.tsv") for r in tsv(ROOT / "catalogue" / name)}
    subject = {r["commit"]: r["subject"] for r in tsv(ROOT / "catalogue" / "candidates.tsv")}
    credits = Counter()  # (run id, judge label) -> reports credited with a later Medplum fix
    issues = defaultdict(lambda: {"arms": set(), "tasks": set(), "commit": None})
    for line in (ROOT / "results" / "stage1" / "extra_finds" / "attribution.jsonl").read_text().splitlines():
        r = json.loads(line)
        credits[(r["run_id"], r["judge_label"])] += 1
        i = issues[r["issue"]]
        i["arms"].add(r["arm"]), i["tasks"].add(r["task"])
        assert r["outcome"] == "fixed" and i["commit"] in (None, r["deciding_commit"]), r["issue"]
        i["commit"] = r["deciding_commit"]

    tasks = [{"n": n, "id": t, "batch": 1 if v["batch"] == "pilot" else 2, "subject": subject[t], "scope_files": v["scope_files"],
              "known": len(v["known"]), "fix_stage": t in rd["stage2"]["tasks"], "fix_date": commit_date(t),
              "snapshot_date": commit_date(drawn[t]["parent"])} for n, (t, v) in enumerate(rd["tasks"].items(), 1)]
    snapshot_date = {t["id"]: t["snapshot_date"] for t in tasks}
    snaps = {t["id"]: snapshot(drawn[t["id"]]["parent"], t["id"], drawn[t["id"]]["scope"]) for t in tasks}
    for t in tasks:
        t["fix_files"] = [i for i, f in enumerate(snaps[t["id"]]["scope"]) if f in snaps[t["id"]]["fixed"]]
        t["fix_files_outside"] = len(snaps[t["id"]]["fixed"]) - len(t["fix_files"])
    # One row per issue Medplum fixed later: the earliest snapshot a credited report ran on, the day of the fix, who reported it.
    later = sorted(({"snapshot_date": min(snapshot_date[t] for t in i["tasks"]), "fix_date": commit_date(i["commit"]),
                     "arms": [a for a in ARMS if a in i["arms"]]} for i in issues.values()),
                   key=lambda r: (r["fix_date"], r["snapshot_date"]))
    find, fix = [], []
    for key, c in rd["cells"]["stage1"].items():
        task, arm = key.split()
        d = ROOT / "results" / "stage1" / c["run_id"]
        labels, m = load(d / "judge_stage1.json")["labels"], c["metrics"]
        n = Counter(l["label"] for l in labels)
        target = sum(l["label"] == "known_defect" and l["defect"] == task for l in labels)
        got = {k: credits[(c["run_id"], k)] for k in ("other_real_defect", "unclear", "false_positive")}
        groups = {"target": target, "known": n["known_defect"] - target, "fixed_later": sum(got.values()),
                  "unverified": n["other_real_defect"] + n["unclear"] - got["other_real_defect"] - got["unclear"],
                  "false_pos": n["false_positive"] - got["false_positive"]}
        assert sum(groups.values()) == len(labels) and min(groups.values()) >= 0, key
        first = [load(ROOT / "results" / "stage1" / a["run_id"] / "metrics.json") for a in c["replaced"]]
        tr = trace(d / "events.jsonl.gz")
        tr.update(reasoning(tr.pop("_raw"), snaps[task]))
        find.append({"task": task, "arm": arm, "run": c["run_id"], **groups, "findings": len(labels),
                     "cost": round(m["cost_usd"], 2), "minutes": round(m["wall_clock_s"] / 60, 1),
                     "tool_calls": m["tool_calls"], "out_tokens": m["tokens"]["output"],
                     "rerun": bool(first), "first_run_cost": round(sum(x["cost_usd"] for x in first), 2), **tr})
    for key, c in rd["cells"]["stage2"].items():
        task, arm = key.split()
        d, m = ROOT / "results" / "stage2" / c["run_id"], c["metrics"]
        fix.append({"task": task, "arm": arm, "run": c["run_id"], "grade": c["grade"], "cost": round(m["cost_usd"], 2),
                    "minutes": round(m["wall_clock_s"] / 60, 1), "tool_calls": m["tool_calls"],
                    "out_tokens": m["tokens"]["output"], **{k: v for k, v in trace(d / "events.jsonl.gz").items() if k != "_raw"}})

    def per_arm(rows: list[dict]) -> dict:
        out = {}
        for arm in ARMS:
            mine = [r for r in rows if r["arm"] == arm]
            calls = Counter()
            for r in mine:
                calls.update(r["calls"])
            n = len(mine)
            out[arm] = {"runs": n, "cost": round(sum(r["cost"] for r in mine), 2),
                        "calls_per_run": {k: round(v / n, 1) for k, v in calls.items()},
                        "tool_calls_per_run": round(sum(r["tool_calls"] for r in mine) / n, 1),
                        "median_tool_calls": statistics.median(r["tool_calls"] for r in mine),
                        "median_minutes": statistics.median(r["minutes"] for r in mine),
                        "model_min_per_run": round(sum(r["model_s"] for r in mine) / n / 60, 1),
                        "tool_min_per_run": round(sum(sum(r["tool_s"].values()) for r in mine) / n / 60, 1),
                        "probe_min_per_run": round(sum(r["tool_s"].get(PROBE, 0) for r in mine) / n / 60, 1),
                        "out_tokens_per_run": round(sum(r["out_tokens"] for r in mine) / n),
                        "turns_per_run": round(sum(r["turns"] for r in mine) / n, 1),
                        "runs_that_probed": sum(bool(r["calls"].get(PROBE)) for r in mine),
                        "think_blocks_per_run": round(sum(r["think_blocks"] for r in mine) / n, 1),
                        "think_hidden_share": round(sum(r["think_hidden"] for r in mine) / max(1, sum(r["think_blocks"] for r in mine)), 2),
                        **({k: sum(r[k] for r in mine) for k in ("target", "known", "fixed_later", "unverified", "false_pos", "findings")}
                           if "target" in mine[0] else {"fixed": sum(r["grade"] == "fixed" for r in mine)})}
        return out

    data = {"source": {"readout_commit": rd["code"]["head"], "analysis_sha256": rd["code"]["analysis_sha256"][:16]},
            "arms": ARMS, "categories": {SEARCH: "Search (grep, find, ls)", READ: "Read files", PROBE: "Write and run a test or script",
                                         SUBMIT: "Submit", OTHER: "Other", THINK: "Reasoning block"},
            "tasks": tasks, "later_fixes": later, "find": find, "fix": fix, "find_by_arm": per_arm(find), "fix_by_arm": per_arm(fix)}
    out = ROOT / "post" / "data.json"
    out.write_text(json.dumps(data, indent=1) + "\n")
    print(f"wrote {out.relative_to(ROOT)}: {len(find)} Find runs, {len(fix)} Fix runs")


if __name__ == "__main__":
    main()
