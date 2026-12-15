"""Runs one benchmark stage in seeded order, with parallelism and spend guards.

Records the schedule, checkout provenance and every attempt in
results/batches/<batch_id>/batch.json, with combined runner output in logs/.

Usage:
  uv run harness/batch.py --stage identification --seed 1 --dry-run
  uv run harness/batch.py --resume <batch_id> [--release-held]

For tests, ERGO_BATCH_RUNNER replaces the command prefix, ERGO_BATCH_RESULTS
redirects batch state and metrics lookup, and ERGO_BATCH_SKIP_PREFLIGHT=1 skips
checkout, Docker and image checks.

When the batch stops, for any reason, new traces are backed up to S3 (harness/traces.py push).
"""

from __future__ import annotations

import argparse
import csv
import fcntl
import json
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import ledger
import run
import traces

# Per arm, both stages combined; owner's decision 2026-12-08 ($30/$30/$60/$60), raised 2026-12-09 for Stage 2 (prereg
# amendment of that date): Stage 1 spend, plus Stage 2 at up to Stage 1's cost, plus the launcher's in-flight projection.
ARM_CEILING_USD = {"ergo-1-0": 57, "sonnet-5-5": 92, "opus-5-5": 255, "kimi-k3-1": 148}  # Sonnet, Opus and Kimi raised on 2026-12-10: batch 2 runs cost more than batch 1's (prereg amendment 2)
AGENT_BUDGET_USD = 552  # The sum of the arm ceilings; $680 start limit minus $78.12 spent before the pilot and about $40 for judging (raised 2026-12-10, prereg amendment 2).
KIMI_FIRST_RUN_LIMIT_USD = 8
KIMI = "kimi-k3-1"
# G5 in results/pilot/gates.md limits Kimi to one run at 1M tokens per minute.
MAX_CONCURRENT = {"kimi-k3-1": 1}
KIMI_GUARD_REASON = "Kimi first-run guard, owner decides"
RESULTS = Path(os.environ.get("ERGO_BATCH_RESULTS", run.RESULTS_ROOT)).resolve()
BATCHES = RESULTS / "batches"
KIMI_GUARD = BATCHES / "kimi_guard.json"
KIMI_FIRST = BATCHES / "kimi_first.json"
IMAGE_MANIFEST = run.ROOT / "sandbox" / "image_ids.json"
RUN_HEADER = re.compile(r"^run ([\w-]+): ledger at ", re.MULTILINE)


def save(path: Path, state: dict) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2) + "\n")
    os.replace(temp, path)


def curated_tasks() -> list[str]:
    with run.TASK_SETS["pilot"].open(newline="") as f:
        rows = csv.DictReader((line for line in f if not line.startswith("#")), delimiter="\t")
        return [row["commit"] for row in rows if row["status"].startswith("curated")]


def check_images(images: set[str], expected: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    ids, problems = {}, []
    for name in sorted(images):
        if name not in expected:
            problems.append(f"image ID missing for {name}")
        try:
            ids[name] = run.inspect_image(name)
        except (OSError, subprocess.SubprocessError) as exc:
            problems.append(f"Docker image unavailable: {name}: {exc}")
            continue
        if name in expected and ids[name] != expected[name]:
            problems.append(f"image ID mismatch for {name}: expected {expected[name]}, found {ids[name]}")
    return ids, problems


def preflight(stage: str, arms: list[str], tasks: list[str]) -> tuple[list[str], dict[str, str]]:
    problems = []
    catalog = json.loads((run.ROOT / "harness" / "arms.json").read_text())
    approved = json.loads(ledger.APPROVED_PATH.read_text())["models"]
    for arm in arms:
        if arm not in catalog:
            problems.append(f"unknown arm: {arm}")
        elif catalog[arm]["model"] not in approved:
            problems.append(f"unapproved model for {arm}: {catalog[arm]['model']}")

    images = set()
    for task in tasks:
        try:
            images.add(f"ergo-medplum:{run.load_task(task)['parent12']}")
            if stage == "resolution":
                run.frozen_report(task)
        except SystemExit as exc:
            problems.append(str(exc))

    if os.environ.get("ERGO_BATCH_SKIP_PREFLIGHT") == "1":
        return problems, {}
    try:
        expected = json.loads(IMAGE_MANIFEST.read_text())
    except (OSError, ValueError) as exc:
        return [*problems, f"cannot read image manifest: {exc}"], {}
    if not isinstance(expected, dict):
        return [*problems, "image manifest must map image names to IDs"], {}
    try:
        info = subprocess.run([run.DOCKER, "info"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [*problems, f"Docker preflight failed: {exc}"], {}
    if info.returncode:
        return [*problems, f"Docker is unreachable: {info.stderr.strip() or 'docker info failed'}"], {}
    ids, image_problems = check_images(images, expected)
    return problems + image_problems, ids


def history() -> tuple[dict[str, float], dict[str, float]]:
    run_costs = ledger_costs()
    spend: dict[str, float] = {}
    costs: dict[str, list[float]] = {}
    for path in BATCHES.glob("*/batch.json"):
        for job in json.loads(path.read_text())["jobs"]:
            arm = job["arm"]
            spend[arm] = spend.get(arm, 0) + job_cost(job, run_costs)
            costs.setdefault(arm, []).extend(attempt_cost(a, run_costs) for a in job["attempts"] if a.get("run_id"))
    return spend, {arm: sum(c) / len(c) for arm, c in costs.items() if c}


def attempt_cost(attempt: dict, run_costs: dict[str, float]) -> float:
    return run_costs.get(attempt.get("run_id") or "", attempt.get("cost_usd") or 0)


def job_cost(job: dict, run_costs: dict[str, float]) -> float:
    return sum(attempt_cost(a, run_costs) for a in job["attempts"])


def credentials_ready() -> bool:
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        creds = boto3.Session(profile_name=run.AWS_PROFILE).get_credentials()
        if creds is None:
            return False
        creds.get_frozen_credentials()
    except (BotoCoreError, ClientError):
        return False
    expiry = getattr(creds, "_expiry_time", None)
    return bool(expiry and (expiry - datetime.now(timezone.utc)).total_seconds() > run.WALL_LIMIT_S + 900)


@contextmanager
def ledger_read_lock():
    # ledger.record rewrites its JSON in place under this lock.
    lock_path = ledger.LEDGER_PATH.with_suffix(".lock")
    if lock_path.parent.exists():
        with lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH)
            yield
    else:
        yield


def ledger_total() -> float:
    with ledger_read_lock():
        return ledger.total()


def ledger_costs() -> dict[str, float]:
    with ledger_read_lock():
        entries = ledger._read()
    costs: dict[str, float] = {}
    for entry in entries:
        # Agent spend only: judge calls are recorded under the run id they judged.
        if entry.get("kind") == "agent" and (run_id := entry.get("run_id")):
            costs[run_id] = costs.get(run_id, 0) + entry["cost_usd"]
    return costs


def complete(path: Path, state: dict, job: dict, exit_code: int | None) -> int:
    attempt = job["attempts"][-1]
    log_path = path.parent / attempt["log"]
    log = log_path.read_text(errors="replace") if log_path.exists() else ""
    match = RUN_HEADER.search(log)
    run_id = match[1] if match else None
    metrics = None
    if run_id:
        try:
            output = RESULTS / run.STAGES[state["stage"]]["folder"] / run_id
            data = json.loads((output / "metrics.json").read_text())
            metrics = data if isinstance(data, dict) else None
        except (FileNotFoundError, json.JSONDecodeError):
            pass
    attempt.update(run_id=run_id, end=run.now_iso(), exit_code=exit_code,
                   **{key: (metrics or {}).get(key) for key in ("cost_usd", "stopped_by", "limit_hit")})
    refusal, stop = None, 0
    if exit_code != 0 and "CapExceeded" in log:
        refusal, stop = "spend_refusal", 4
    elif exit_code != 0 and "aws sso login" in log:
        refusal, stop = "credential_refusal", 3
    if refusal:
        job["status"] = "pending"
        attempt["status"] = refusal
    elif exit_code in (0, None) and metrics is not None:  # None: a run left over from a stopped launcher
        job["status"] = attempt["status"] = "done"
    else:
        retry = not any(a.get("status") == "retried" for a in job["attempts"][:-1])
        job["status"] = attempt["status"] = "retried" if retry else "run_error"

    if job["arm"] == KIMI and job.get("alone") and job["status"] == "done" and not KIMI_FIRST.exists():
        cost = attempt_cost(attempt, ledger_costs())
        first = dict(batch_id=state["batch_id"], run_id=run_id, cost_usd=cost)
        if cost > KIMI_FIRST_RUN_LIMIT_USD:
            save(KIMI_GUARD, dict(first, time=attempt["end"]))
        save(KIMI_FIRST, first)
    save(path, state)
    return stop


def launch(path: Path, state: dict, job: dict, command: list[str], lock_fd: int) -> subprocess.Popen:
    task, arm = job["task"], job["arm"]
    log = f"logs/{task}-{arm}-{len(job['attempts']) + 1}.log"
    job["attempts"].append(dict(status="running", run_id=None, start=run.now_iso(), end=None,
                                exit_code=None, cost_usd=None, stopped_by=None, limit_hit=None, log=log))
    job["status"] = "running"
    save(path, state)
    with (path.parent / log).open("w") as out:
        try:
            return subprocess.Popen(
                [*command, "--arm", arm, "--stage", state["stage"], "--task", task],
                cwd=run.ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                start_new_session=True, pass_fds=(lock_fd,),
            )
        except OSError as exc:
            print(exc, file=out)
            raise


def schedule(path: Path, state: dict, command: list[str], lock_fd: int) -> int:
    active: list[tuple[dict, subprocess.Popen]] = []
    interrupted = False
    stop = 0

    def interrupt(_signum, _frame):
        nonlocal interrupted
        interrupted = True

    previous = signal.signal(signal.SIGINT, interrupt)
    try:
        for job in state["jobs"]:
            if job["status"] == "running":
                # The launcher lock also belongs to its children. Once acquired,
                # a leftover running attempt has no available exit status.
                stop = max(stop, complete(path, state, job, None))

        while True:
            for job, proc in active[:]:
                code = proc.poll()
                if code is not None:
                    active.remove((job, proc))
                    stop = max(stop, complete(path, state, job, code))

            if KIMI_GUARD.exists():
                held = [j for j in state["jobs"] if j["arm"] == KIMI and j["status"] in ("pending", "retried")]
                for job in held:
                    job.update(status="held", reason=KIMI_GUARD_REASON)
                if held:
                    save(path, state)

            if interrupted:
                stop = 130
            if stop or len(active) >= state["parallel"] or any(j.get("alone") for j, _ in active):
                if not active:
                    return stop
                time.sleep(0.1)
                continue
            candidates = [j for j in state["jobs"] if j["status"] in ("pending", "retried")]
            if not candidates:
                if not active:
                    return 0
                time.sleep(0.1)
                continue
            spend, projected_cost = history()
            first_kimi = json.loads(KIMI_FIRST.read_text()) if KIMI_FIRST.exists() else None
            if first_kimi is not None:
                projected_cost[KIMI] = first_kimi["cost_usd"]
            reserved = sum(projected_cost.get(j["arm"], run.RUN_SPEND_LIMIT_USD) for j, _ in active)
            total = sum(spend.values()) + reserved
            job = None
            for cand in candidates:
                arm = cand["arm"]
                in_flight = sum(j["arm"] == arm for j, _ in active)
                if in_flight >= MAX_CONCURRENT.get(arm, float("inf")):
                    continue
                alone = arm == KIMI and first_kimi is None
                if alone and active:  # drain the queue before the first Kimi run
                    break
                cost = projected_cost.get(arm, run.RUN_SPEND_LIMIT_USD)
                projected = total + cost
                if round(projected, 12) > AGENT_BUDGET_USD:
                    if not active:
                        cand.update(status="held", reason=f"budget reserve: projected spend ${projected:.2f} exceeds ${AGENT_BUDGET_USD:.2f}")
                        save(path, state)
                    continue
                ceiling = ARM_CEILING_USD.get(arm, float("inf"))
                projected = spend.get(arm, 0) + (in_flight + 1) * cost
                if alone or round(projected, 6) <= ceiling:
                    job = cand
                    break
                if not in_flight:
                    cand.update(status="held", reason=f"arm ceiling: projected spend ${projected:.2f} exceeds ${ceiling:.2f}")
                    save(path, state)
            if job is None:
                if not active and not any(j["status"] in ("pending", "retried") for j in state["jobs"]):
                    return 0
                time.sleep(0.1)
                continue
            if ledger_total() >= ledger.START_LIMIT_USD:
                stop = 4
                continue
            if not credentials_ready():
                stop = 3
            elif not interrupted:
                if alone:
                    job["alone"] = True
                else:
                    job.pop("alone", None)
                try:
                    active.append((job, launch(path, state, job, command, lock_fd)))
                except OSError:
                    stop = max(stop, complete(path, state, job, 127))
    finally:
        signal.signal(signal.SIGINT, previous)


def summary(state: dict) -> None:
    run_costs = ledger_costs()
    print(f"{'arm':14} {'done':>5} {'run_error':>9} {'held':>5} {'cost':>10}")
    for arm in state["arms"]:
        jobs = [job for job in state["jobs"] if job["arm"] == arm]
        counts = [sum(job["status"] == status for job in jobs) for status in ("done", "run_error", "held")]
        print(f"{arm:14} {counts[0]:5} {counts[1]:9} {counts[2]:5} ${sum(job_cost(j, run_costs) for j in jobs):9.4f}")
    print(f"Batch total: ${sum(job_cost(j, run_costs) for j in state['jobs']):.4f}")


def backup_traces() -> None:
    """Copy the batch's new traces to S3 (harness/traces.py). A failure warns and leaves the batch's exit code alone."""
    if RESULTS != Path(run.RESULTS_ROOT).resolve():
        return  # results redirected for a test run: nothing real to back up
    try:
        traces.push()
    except (Exception, SystemExit) as exc:
        print(f"WARNING: trace backup failed ({exc}). Traces exist only on this machine until you run: "
              "uv run harness/traces.py push", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stage", choices=list(run.STAGES))
    mode.add_argument("--resume", metavar="BATCH_ID")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--arms")
    ap.add_argument("--tasks")
    ap.add_argument("--parallel", type=int)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--release-held", action="store_true")
    args = ap.parse_args()

    if args.resume:
        if not re.fullmatch(r"s[12]-\d{8}t\d{6}", args.resume):
            ap.error("invalid batch ID")
        if any(value is not None for value in (args.seed, args.arms, args.tasks, args.parallel)) or args.dry_run:
            ap.error("--resume uses the recorded configuration")
        path = BATCHES / args.resume / "batch.json"
        if not path.is_file():
            ap.error(f"batch not found: {args.resume}")
    else:
        if args.release_held or args.seed is None or (args.parallel is not None and args.parallel < 1):
            ap.error("a new batch requires --seed, positive --parallel if supplied, and no --release-held")
        arms = list(ARM_CEILING_USD) if args.arms is None else list(dict.fromkeys(args.arms.split(",")))
        tasks = curated_tasks() if args.tasks is None else list(dict.fromkeys(args.tasks.split(",")))
        if not arms or not tasks or any(not item for item in arms + tasks):
            ap.error("select at least one arm and task, with no empty entries")

    skip_preflight = os.environ.get("ERGO_BATCH_SKIP_PREFLIGHT") == "1"
    if not skip_preflight and not shutil.which("docker"):
        os.environ["PATH"] = str(Path(run.DOCKER).parent) + os.pathsep + os.environ.get("PATH", "")
    if not args.dry_run and not skip_preflight and subprocess.check_output(
        # results/ is excluded: every run updates the tracked spend ledger there.
        ["git", "--no-optional-locks", "status", "--porcelain", "--untracked-files=no", "--", ".", ":(exclude)results"],
        cwd=run.ROOT,
    ):
        ap.error("tracked files outside results/ have changes. Commit or stash them before starting or resuming a batch")

    if not args.resume:
        problems, image_ids = preflight(args.stage, arms, tasks)
        for problem in problems:
            print(f"Preflight: {problem}", file=sys.stderr)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dt%H%M%S")
        batch_id = f"{run.STAGES[args.stage]['tag']}-{stamp}"
        path = BATCHES / batch_id / "batch.json"
        pairs = sorted((task, arm) for task in tasks for arm in arms)
        random.Random(args.seed).shuffle(pairs)
        if args.dry_run:
            spend, _ = history()
            seen_kimi = KIMI_FIRST.exists()
            guarded = KIMI_GUARD.exists()
            print(f"Batch {batch_id}, seed {args.seed}")
            if guarded:
                print(f"{KIMI_GUARD_REASON} ({KIMI_GUARD})")
            for i, (task, arm) in enumerate(pairs, 1):
                alone = arm == KIMI and not seen_kimi and not guarded
                print(f"{i:3}. {task} {arm}" + (" (alone)" if alone else ""))
                seen_kimi |= alone
            for arm in arms:
                ceiling = f"${ARM_CEILING_USD[arm]:.2f}" if arm in ARM_CEILING_USD else "no ceiling"
                print(f"{arm}: ${spend.get(arm, 0):.4f} / {ceiling}")
        if problems or args.dry_run:
            return int(bool(problems))

    command = shlex.split(os.environ.get("ERGO_BATCH_RUNNER", "uv run harness/run.py"))
    if not command:
        ap.error("ERGO_BATCH_RUNNER must contain a command")
    BATCHES.mkdir(parents=True, exist_ok=True)
    # A single scheduler owns the cross-batch reservations and Kimi's first run.
    with (BATCHES / "spend.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            ap.error("another batch launcher or its runner is still active")
        if not args.resume or not skip_preflight:
            git_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=run.ROOT, text=True).strip()
        if args.resume:
            state = json.loads(path.read_text())
            if not skip_preflight:
                if git_head != state["git_head"]:
                    ap.error(f"checkout HEAD is {git_head}. Check out {state['git_head']} before resuming this batch")
                images = {f"ergo-medplum:{run.load_task(task)['parent12']}" for task in state["tasks"]}
                _, problems = check_images(images, state.get("image_ids", {}))
                if problems:
                    ap.error("cannot resume batch: " + "; ".join(problems))
            if args.release_held:
                KIMI_GUARD.unlink(missing_ok=True)
                for job in state["jobs"]:
                    if job["status"] == "held" and job.get("reason") == KIMI_GUARD_REASON:
                        job["status"] = "retried" if any(a.get("status") == "retried" for a in job["attempts"]) else "pending"
                        job.pop("reason")
                save(path, state)
        else:
            if path.parent.exists():
                ap.error(f"batch already exists: {batch_id}")
            state = dict(batch_id=batch_id, seed=args.seed, stage=args.stage, arms=arms, tasks=tasks,
                         parallel=args.parallel or 4, start=run.now_iso(), git_head=git_head, image_ids=image_ids,
                         jobs=[dict(task=task, arm=arm, status="pending", attempts=[]) for task, arm in pairs])
            (path.parent / "logs").mkdir(parents=True)
            save(path, state)
        print(f"Batch {state['batch_id']}", flush=True)
        code = schedule(path, state, command, lock.fileno())
        summary(state)
        backup_traces()
        if code:
            if code == 3:
                print(f"AWS credentials unavailable or expire too soon. Run: aws sso login --profile {run.AWS_PROFILE}")
            elif code == 4:
                print(f"Ledger is at or above the ${ledger.START_LIMIT_USD:.2f} start limit.")
            else:
                print("Interrupted. In-flight runs have finished.")
            print(f"Resume: uv run harness/batch.py --resume {state['batch_id']}")
        return code


if __name__ == "__main__":
    raise SystemExit(main())
