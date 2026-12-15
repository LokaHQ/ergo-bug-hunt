"""Runs one arm on one task in a fresh sandbox stack, for one stage of the design.

Stages (harness/prompts/README.md):
  identification  Stage 1: harness/prompts/stage1_identification.md, tool submit_findings (stage1_submit_findings.ts)
  resolution      Stage 2: harness/prompts/stage2_resolution.md with the task's frozen bug report, tool submit_resolution
The pilot protocol is retired; its code is in deprecated/pilot/ and its runs stay in results/pilot/.

Records, under results/<set>/<run_id>/ (toy runs under results/smoke/):
  events.jsonl.gz  pi's JSON event stream, one event per line, each with a "_recv_ts" receive timestamp (the trace);
                gzipped and gitignored; back up with harness/traces.py push
  (every file in the folder is scanned and the Bedrock key and AWS credential patterns are redacted; metrics.json counts them)
  metrics.json  token totals, cost, wall-clock, turns, tool calls (and how many were blocked past the limit), compactions,
                retries, stopReason, limit hit, and stopped_by when the runner stopped pi
  submission.json  the first submission the stage's tool accepted, or null; there is no text fallback
  final.md      the agent's last assistant message
  patch.diff    the agent's changes to /workspace (Medplum tasks)
  stderr.log    pi's stderr
  run.json      the run's configuration, with the stage and the hashes of its prompt, tool and bug report

Usage:
  uv run harness/run.py --arm haiku-5-5 --stage identification --toy
  uv run harness/run.py --arm haiku-5-5 --stage identification --task 593865104
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
import ledger  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DOCKER = shutil.which("docker") or "/Applications/Docker.app/Contents/Resources/bin/docker"
COMPOSE_FILE = ROOT / "sandbox" / "compose.yaml"
RESULTS_ROOT = ROOT / "results"
TASK_SETS = {"smoke": ROOT / "catalogue" / "smoke.tsv", "pilot": ROOT / "catalogue" / "pilot.tsv",
             "batch2": ROOT / "catalogue" / "batch2.tsv"}
AWS_PROFILE = os.environ.get("ERGO_AWS_PROFILE", "your-aws-profile")

WALL_LIMIT_S = int(os.environ.get("ERGO_WALL_LIMIT_S", "3600"))
TOOL_LIMIT = int(os.environ.get("ERGO_TOOL_LIMIT", "200"))
# pi-ext/call_budget.ts notes the calls left once this fraction of TOOL_LIMIT or less remains (25 of 200), and past
# the limit blocks every tool except submit_findings. The runner then allows GRACE_TURNS more turns before stopping pi.
TOOL_WARN_FRACTION = float(os.environ.get("ERGO_TOOL_WARN_FRACTION", "0.125"))
GRACE_TURNS = int(os.environ.get("ERGO_GRACE_TURNS", "3"))
BLOCK_MARK = "[Tool-call limit reached]"  # start of a blocked call's error text; must match pi-ext/call_budget.ts
# Start of the error text of a call the stage tool blocked after an accepted submission; must match the stage tools.
AFTER_SUBMIT_MARK = "[Run ended]"
# The stage tools end the run at the first accepted submission. If pi is still running this long after it, the
# runner stops pi (a backstop; the tools block later tool calls and abort later model requests).
AFTER_SUBMIT_STOP_S = 30
REMINDER_TYPE = "ergo-submit-reminder"  # custom type of the stage tools' reminder entries; must match them
# One runaway run (for example Kimi without caching) cannot spend more than this.
RUN_SPEND_LIMIT_USD = float(os.environ.get("ERGO_RUN_SPEND_LIMIT_USD", "10"))
# From this much spend on, the runner writes what is left of the run's spend limit to SPEND_LEFT_FILE in the agent
# container after every model call, and pi-ext/call_budget.ts adds it as a note to each tool result. Before this
# (prereg amendment 3, 2026-12-10) the spend limit stopped a run with no warning, so it never submitted.
RUN_SPEND_WARN_USD = float(os.environ.get("ERGO_RUN_SPEND_WARN_USD", "8"))
SPEND_LEFT_FILE = "/tmp/ergo-spend-left"  # empty until the warning amount is reached
SPEND_NOTE_MARK = "[Spend budget]"  # start of the note's text; must match pi-ext/call_budget.ts
BASE_TOOLS = "read,write,edit,bash,grep,find,ls"
# Mounted read-only by sandbox/compose.yaml from harness/pi-ext.
PI_EXT_DIR = "/opt/ergo/pi-ext"
BUDGET_EXTENSION = "/opt/ergo/pi-ext/call_budget.ts"
REQUEST_LOG_EXTENSION = "/opt/ergo/pi-ext/log_requests.ts"
PROFILE_EXTENSION = "/opt/ergo/pi-ext/inference_profile.ts"


def profile_arn(model: str) -> str:
    """The ARN of the tagged application inference profile (harness/inference_profiles.json) that routes to model.

    Every Bedrock call goes through one, so its spend carries the company's project and PRM (aws-apn-id) tags.
    """
    profiles = json.loads((ROOT / "harness" / "inference_profiles.json").read_text())
    arns = [p["arn"] for k, p in profiles.items() if not k.startswith("_") and p["model"] == model]
    if len(arns) != 1:
        raise SystemExit(f"harness/inference_profiles.json has {len(arns)} profiles for {model}; expected exactly one")
    return arns[0]


def tagged(name: str, arm: dict) -> dict:
    """The arm sent through its tagged application inference profile (harness/inference_profiles.json).

    pi keeps the model id; pi-ext/inference_profile.ts, loaded after the arm's own extensions, swaps in the ARN.
    """
    prof = json.loads((ROOT / "harness" / "inference_profiles.json").read_text())[name]
    if prof["model"] != arm["model"]:
        raise SystemExit(f"inference_profiles.json maps {name} to {prof['model']}, but arms.json says {arm['model']}")
    return {**arm, "extra_args": [*arm.get("extra_args", []), "--extension", PROFILE_EXTENSION],
            "env": {**arm.get("env", {}), "ERGO_PROFILE_MODEL": arm["model"], "ERGO_PROFILE_ARN": prof["arn"]}}
PI_PID_FILE = "/tmp/pi.pid"
STOP_GRACE_S = 15
# Byte-exact git: no line-ending conversion, so patches apply cleanly inside the container.
GIT_RAW = ["-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "-c", "core.eol=lf"]

# The toys start from these files, written before pi starts, so the tools' baseline inventory holds them.
# sum.mjs has a planted bug on line 3. The toys check that each arm can call its stage's tool; they are not graded.
TOY_FILES = {
    "sum.mjs": "// Returns the sum of a and b.\nexport function sum(a, b) {\n\treturn a - b;\n}\n",
    "sum.test.mjs": (
        'import { test } from "node:test";\nimport assert from "node:assert/strict";\nimport { sum } from "./sum.mjs";\n\n'
        'test("sum adds two numbers", () => {\n\tassert.equal(sum(2, 3), 5);\n});\n'
    ),
}
TOY_PROMPTS = {
    "identification": (
        "This run checks the submit_findings tool; it is not a real review. Do not change any file. Read sum.mjs, then "
        "call submit_findings with exactly one finding: file \"sum.mjs\"; start_line the line number of the return "
        "statement; symbol \"sum\"; actor \"any caller of sum\"; trigger \"calling sum(2, 3)\"; observed what sum(2, 3) "
        "returns now; expected \"returns a + b, as the comment and sum.test.mjs say\"; categories [\"other\"]; "
        "category_detail \"toy task check\"."
    ),
    "resolution": (
        "Bug report: sum(2, 3) from sum.mjs returns -1; it should return 5. Fix it, then run the tests with "
        "`node --test`. Then call submit_resolution: status \"fixed\" if the tests pass, otherwise \"not_fixed\"; "
        "status_detail null if the tests pass, otherwise the reason; root_cause with file \"sum.mjs\", location \"sum\" "
        "and a one-sentence description; change a one-sentence summary of your change."
    ),
}

# Per stage: the prompt template, the submission tool and its extension file in harness/pi-ext, the key in the tool's
# details that holds the submission, and the stage's tag in run ids and its results folder.
STAGES = {
    "identification": {"prompt": "harness/prompts/stage1_identification.md", "tool": "submit_findings",
                       "extension": "stage1_submit_findings.ts", "key": "findings", "tag": "s1", "folder": "stage1"},
    "resolution": {"prompt": "harness/prompts/stage2_resolution.md", "tool": "submit_resolution",
                   "extension": "stage2_submit_resolution.ts", "key": "resolution", "tag": "s2", "folder": "stage2"},
}
# Stage 2 bug reports: catalogue/reports/<commit>.md, used only when its SHA-256 is listed in SHA256SUMS (the freeze).
REPORTS_DIR = ROOT / "catalogue" / "reports"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# The agent container holds the run's Bedrock key in its environment, so any output file can carry it
# (an agent that runs `env`, or writes it into a file that lands in patch.diff).
SECRET_PATTERNS = [
    re.compile(rb"bedrock-api-key-[A-Za-z0-9+/=_%-]+"),
    re.compile(rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(rb"X-Amz-(?:Security-Token|Credential|Signature)(?:=|%3D)[^&\s\"'\\]+"),
]
REDACTED = b"[REDACTED]"
# Raw traces, kept gzipped and gitignored (too large for the shared repo); harness/traces.py backs them up to S3.
TRACE_FILES = ("events.jsonl", "requests.jsonl")


def secure_outputs(out: Path, token: str | None) -> dict:
    """Redact the Bedrock key and AWS credential patterns from every file in the run folder, then gzip the traces."""
    patterns = ([re.compile(re.escape(token.encode()))] if token else []) + SECRET_PATTERNS
    redactions: dict[str, int] = {}
    for f in sorted(p for p in out.iterdir() if p.is_file() and p.suffix != ".gz"):
        data = f.read_bytes()
        n = 0
        for pat in patterns:
            data, k = pat.subn(REDACTED, data)
            n += k
        if n:
            f.write_bytes(data)
            redactions[f.name] = n
    for name in TRACE_FILES:
        src = out / name
        if src.exists():
            with src.open("rb") as fi, gzip.open(out / f"{name}.gz", "wb") as fo:
                shutil.copyfileobj(fi, fo)
            src.unlink()
    return {"redactions": redactions}


def load_task(task_id: str) -> dict:
    """The task's row, from the set where it is a task: a pilot.tsv row with role "pilot", a batch2.tsv row with
    status "drawn", or any smoke row. A fix listed in pilot.tsv only as excluded or reserve and drawn into batch 2
    (same parent and scope) belongs to batch 2. Otherwise the first row found."""
    found = []
    for set_name, path in TASK_SETS.items():
        with open(path, newline="") as f:
            for row in csv.DictReader((line for line in f if not line.startswith("#")), delimiter="\t"):
                if row["commit"] == task_id:
                    active = {"pilot": row.get("role") == "pilot", "batch2": row.get("status") == "drawn"}.get(set_name, True)
                    found.append((not active, {"id": task_id, "set": set_name, "parent12": row["parent"][:12], "scope": row["scope"]}))
    if not found:
        raise SystemExit(f"task {task_id} not in the catalogue")
    return min(found, key=lambda x: x[0])[1]


def inspect_image(name: str) -> str:
    image = subprocess.run([DOCKER, "image", "inspect", "-f", "{{.Id}}", name],
                           capture_output=True, text=True, timeout=30, check=True)
    return image.stdout.strip()


def frozen_report(task_id: str) -> tuple[str, str]:
    """A task's Stage 2 bug report and its SHA-256, refused unless the hash is listed in REPORTS_DIR/SHA256SUMS.

    SHA256SUMS uses the `sha256sum` format ("<hash>  <commit>.md"), so `shasum -a 256 -c` checks it too.
    """
    path, sums = REPORTS_DIR / f"{task_id}.md", REPORTS_DIR / "SHA256SUMS"
    if not path.is_file():
        raise SystemExit(f"no bug report for {task_id}: {path} does not exist")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    frozen = {}
    if sums.is_file():
        for line in sums.read_text().splitlines():
            if line.strip():
                h, name = line.split(maxsplit=1)
                frozen[name.lstrip("*")] = h
    if frozen.get(path.name) != digest:
        raise SystemExit(f"the bug report for {task_id} is not frozen: its SHA-256 {digest} is not listed for {path.name} in {sums}")
    return path.read_text().strip(), digest


def render_prompt(stage: str, task: dict) -> tuple[str, dict]:
    """The task prompt for a stage, and what run.json records about it. Refuses a template whose placeholders differ
    from the stage's, so a stale template cannot reach an agent with a placeholder left in it."""
    template_path = ROOT / STAGES[stage]["prompt"]
    template = template_path.read_text()
    values = {"report": None} if stage == "resolution" else {"scope": task["scope"]}
    record = {"prompt_template": STAGES[stage]["prompt"], "prompt_template_sha256": hashlib.sha256(template.encode()).hexdigest()}
    if stage == "resolution":
        values["report"], record["report_sha256"] = frozen_report(task["id"])
    found = set(re.findall(r"\{(scope|report)\}", template))
    if found != set(values):
        raise SystemExit(f"{template_path.relative_to(ROOT)} has placeholders {sorted(found)}, expected {sorted(values)}")
    prompt = template
    for name, value in values.items():
        prompt = prompt.replace(f"{{{name}}}", value)
    return prompt, record


def bedrock_token() -> tuple[str, str | None]:
    """Short-term Bedrock API key presigned from the SSO session; Bedrock-only, expires with the session.

    Refuses when the session's role credentials expire before a run could finish, because the key dies with them.
    Returns the token and the credentials' expiry time.
    """
    import boto3
    from aws_bedrock_token_generator import provide_token
    from botocore.exceptions import BotoCoreError

    os.environ["AWS_PROFILE"] = AWS_PROFILE
    creds = boto3.Session(profile_name=AWS_PROFILE).get_credentials()
    try:
        creds.get_frozen_credentials()  # SSO credentials load lazily; until then _expiry_time is None and the check below is skipped
    except BotoCoreError as e:
        raise SystemExit(f"AWS credentials for {AWS_PROFILE} unavailable ({type(e).__name__}). Run: aws sso login --profile {AWS_PROFILE}")
    expiry = getattr(creds, "_expiry_time", None)
    if expiry is not None:
        remaining = (expiry - datetime.now(timezone.utc)).total_seconds()
        if remaining < WALL_LIMIT_S + 300:
            raise SystemExit(
                f"AWS credentials for {AWS_PROFILE} expire in {remaining / 60:.0f} min, less than the {WALL_LIMIT_S // 60} min run limit "
                f"plus 5 min. Run: aws sso login --profile {AWS_PROFILE}"
            )
    return provide_token(region="us-east-1"), expiry.isoformat() if expiry else None


class Stack:
    def __init__(self, run_id: str, image: str, snapshot: str | None, token: str | None):
        self.run_id = run_id
        self.env = {**os.environ, "AGENT_IMAGE": image, "SNAPSHOT": snapshot or "none", "AWS_BEARER_TOKEN_BEDROCK": token or ""}
        self.profiles = ["--profile", "db"] if snapshot else []

    def cmd(self, *args: str) -> list[str]:
        return [DOCKER, "compose", "-p", self.run_id, "-f", str(COMPOSE_FILE), *self.profiles, *args]

    def run(self, *args: str, check: bool = True, **kw) -> subprocess.CompletedProcess:
        # `compose exec` forwards stdin into the container. Never inherit it: pi prepends piped stdin to the prompt
        # and blocks until it closes.
        if "input" not in kw:
            kw.setdefault("stdin", subprocess.DEVNULL)
        return subprocess.run(self.cmd(*args), env=self.env, check=check, **kw)

    def up(self) -> None:
        # The first `up` after an idle period has twice failed to resolve a local image (likely Docker Desktop waking
        # from Resource Saver); a retry a few seconds later succeeded both times. Retry once, and say so on stderr.
        for attempt in (1, 2):
            r = self.run("up", "-d", "--quiet-pull", check=False, capture_output=True, text=True)
            if r.returncode == 0:
                break
            if attempt == 2:
                raise RuntimeError(f"docker compose up failed twice ({r.returncode}):\n{r.stderr[-3000:]}")
            print(f"docker compose up failed ({r.returncode}), retrying in 10 s: {r.stderr.strip()[-400:]}", file=sys.stderr, flush=True)
            self.down()
            time.sleep(10)
        if self.profiles:
            self.wait("postgres", ["pg_isready", "-U", "medplum", "-h", "127.0.0.1"])
            self.wait("redis", ["redis-cli", "-a", "medplum", "--no-auth-warning", "ping"])

    def wait(self, service: str, probe: list[str], timeout: int = 90) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.run("exec", "-T", service, *probe, check=False, capture_output=True).returncode == 0:
                return
            time.sleep(1)
        raise RuntimeError(f"{service} not ready after {timeout}s")

    def exec(self, *args: str, check: bool = True, **kw) -> subprocess.CompletedProcess:
        return self.run("exec", "-T", "-w", "/workspace", "agent", *args, check=check, **kw)

    def sweep(self) -> None:
        """Kills every process in the agent container except init and its `sleep infinity`, so nothing the agent
        started (an orphaned test run, a background server) can change /workspace after the run."""
        script = "for p in $(ps -eo pid=,args= | awk '$1 != 1 && $2\" \"$3 != \"sleep infinity\" {print $1}'); do [ \"$p\" = $$ ] || kill -KILL \"$p\" 2>/dev/null; done; true"
        self.exec("sh", "-c", script, check=False, capture_output=True)

    def down(self) -> None:
        self.run("down", "-v", "--remove-orphans", "-t", "5", check=False, capture_output=True)


def usage_of(msg: dict) -> dict | None:
    u = msg.get("usage")
    if not isinstance(u, dict):
        return None
    return {k: int(u.get(k, 0) or 0) for k in ("input", "output", "cacheRead", "cacheWrite")}


def text_of(msg: dict) -> str:
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def pi_command(arm: dict, prompt: str, stage: str, extra_extensions: tuple[str, ...] = ()) -> list[str]:
    """The pi invocation for one arm and stage; harness/preflight.py reuses it so it checks what the runner runs.

    pi gets the stage's submission tool and no other: a run cannot submit through another stage's tool.
    """
    s = STAGES[stage]
    ext_args = [a for e in extra_extensions for a in ("--extension", e)]
    return [
        "pi", "--mode", "json", "--agent-dir", "/tmp/pi-agent", "--no-session", "--offline",
        "-nc", "-ne", "-ns", "-np", "-na", "--no-themes", "--no-mcp",
        "--provider", arm["provider"], "--model", arm["model"], "--thinking", arm["thinking"],
        "--extension", f"{PI_EXT_DIR}/{s['extension']}", "--extension", BUDGET_EXTENSION, "--tools", f"{BASE_TOOLS},{s['tool']}",
        *arm.get("extra_args", []), *ext_args, prompt,
    ]


def stage_env(stage: str, scope: str | None) -> dict[str, str]:
    """Environment for the stage's extensions: the tool that call_budget.ts keeps open at the limit, and the Stage 1
    review scope (unset for toys, where any file in the checkout is accepted)."""
    env = {"ERGO_SUBMIT_TOOL": STAGES[stage]["tool"]}
    if stage == "identification" and scope:
        env["ERGO_SCOPE"] = scope
    return env


def run_agent(stack: Stack, arm: dict, prompt: str, out: Path, run_id: str, stage: str, scope: str | None,
              extra_extensions: tuple[str, ...] = ()) -> dict:
    model = arm["model"]
    tool, key = STAGES[stage]["tool"], STAGES[stage]["key"]
    pi_cmd = pi_command(arm, prompt, stage, extra_extensions)
    env = {**arm.get("env", {}), "ERGO_TOOL_LIMIT": str(TOOL_LIMIT), "ERGO_TOOL_WARN_FRACTION": str(TOOL_WARN_FRACTION),
           "ERGO_RUN_SPEND_LIMIT_USD": f"{RUN_SPEND_LIMIT_USD:.2f}", "ERGO_SPEND_LEFT_FILE": SPEND_LEFT_FILE,
           **stage_env(stage, scope)}
    env_args = [a for k, v in env.items() for a in ("-e", f"{k}={v}")]
    stack.exec("mkdir", "-p", "/tmp/pi-agent")
    stack.exec("sh", "-c", f": > {SPEND_LEFT_FILE}")  # empty: no spend note yet

    m = {
        "tokens": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
        "cost_usd": 0.0, "llm_calls": 0, "turns": 0, "tool_calls": 0, "tool_calls_blocked": 0, "compactions": 0, "retries": 0,
        "stop_reason": None, "limit_hit": None, "events": 0, "unparsed_lines": 0,
        "submit_valid": 0, "submit_invalid": 0, "submit_reminders": 0,
    }
    m.update({"submitted_at_s": None, "tool_calls_after_submit": 0, "turns_after_submit": 0, "llm_calls_after_submit": 0})
    # spend_warned_at_usd: the run's spend when the runner first wrote SPEND_LEFT_FILE; spend_notes: tool results that
    # carried the note; spend_note_write_errors: writes of the file that failed (the note then shows an older figure).
    m.update({"spend_warned_at_usd": None, "spend_notes": 0, "spend_note_write_errors": 0})

    def note_spend_left() -> None:
        if m["spend_warned_at_usd"] is None:
            m["spend_warned_at_usd"] = round(m["cost_usd"], 6)
        left = f"{RUN_SPEND_LIMIT_USD - m['cost_usd']:.2f}"
        done = stack.exec("sh", "-c", f"printf %s {left} > {SPEND_LEFT_FILE}", check=False, capture_output=True)
        m["spend_note_write_errors"] += done.returncode != 0

    if RUN_SPEND_WARN_USD <= 0:  # a warning amount of zero notes the spend from the first tool call (smoke tests)
        note_spend_left()
    final_text = ""
    accepted: dict | None = None  # the details of the first submission the stage's tool accepted
    accepted_at: float | None = None
    events_f = open(out / "events.jsonl", "w")
    stderr_f = open(out / "stderr.log", "w")
    # pi sets process.title, which rewrites /proc/<pid>/cmdline, so it cannot be found by its arguments:
    # the wrapper records its PID before exec'ing it.
    proc = subprocess.Popen(
        stack.cmd("exec", "-T", "-w", "/workspace", *env_args, "agent", "sh", "-c", f'echo $$ > {PI_PID_FILE} && exec "$@"', "sh", *pi_cmd),
        env=stack.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr_f, text=True, bufsize=1,
    )
    lines: queue.Queue = queue.Queue()

    def reader() -> None:
        # Stamped here, not in the main loop, so the trace's receive times stay true while the loop is busy.
        for line in proc.stdout:  # type: ignore[union-attr]
            lines.put((now_iso(), line))
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    t0 = time.monotonic()

    def escalate() -> None:
        try:
            proc.wait(timeout=STOP_GRACE_S)
        except subprocess.TimeoutExpired:
            m["stop_escalated_to_kill"] = True
            stack.exec("sh", "-c", f"kill -KILL $(cat {PI_PID_FILE})", check=False, capture_output=True)

    def hit(reason: str) -> None:
        if m["limit_hit"] is None:
            m["limit_hit"] = reason
            m["limit_hit_at_s"] = round(time.monotonic() - t0, 1)

    def stop(reason: str, limit: bool = True) -> None:
        # SIGTERM lets pi abort the model call and its tools; SIGKILL follows if it has not exited after the grace period.
        # Neither blocks the loop, which keeps recording what pi emits while it shuts down.
        if limit:
            hit(reason)
        if "stopped_by" not in m:
            m["stopped_by"] = reason
            stack.exec("sh", "-c", f"kill -TERM $(cat {PI_PID_FILE})", check=False, capture_output=True)
            threading.Thread(target=escalate, daemon=True).start()

    turns_at_tool_limit: int | None = None

    while True:
        if time.monotonic() - t0 > WALL_LIMIT_S:
            stop("wall_clock")
        if accepted_at is not None and time.monotonic() - accepted_at > AFTER_SUBMIT_STOP_S:
            stop("after_submit", limit=False)
        try:
            item = lines.get(timeout=1)
        except queue.Empty:
            continue
        if item is None:
            break
        ts, line = item
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            m["unparsed_lines"] += 1
            events_f.write(json.dumps({"_recv_ts": ts, "_raw": line}) + "\n")
            continue
        rec = {"_recv_ts": ts, **ev} if isinstance(ev, dict) else {"_recv_ts": ts, "_value": ev}
        events_f.write(json.dumps(rec) + "\n")
        events_f.flush()
        m["events"] += 1
        if not isinstance(ev, dict):
            continue
        etype = ev.get("type", "")
        usage = None
        kind = "agent"
        if etype == "message_end":
            msg = ev.get("message") or {}
            if msg.get("role") == "assistant":
                usage = usage_of(msg)
                m["llm_calls"] += 1
                m["stop_reason"] = msg.get("stopReason", m["stop_reason"])
                final_text = text_of(msg) or final_text
                # A model call after the accepted submission; the stage tool aborts it before sending, so no tokens.
                if accepted is not None and usage and usage["input"] + usage["cacheRead"] + usage["cacheWrite"] > 0:
                    m["llm_calls_after_submit"] += 1
        elif etype == "compaction_end":
            m["compactions"] += 1
            usage = usage_of(ev.get("result") or {})
            kind = "compaction"
        elif etype == "turn_start":
            m["turns"] += 1
            if accepted is not None:
                m["turns_after_submit"] += 1
            # After the tool-call limit only the submission tool runs; GRACE_TURNS turns are enough to make that call.
            if turns_at_tool_limit is not None and m["turns"] > turns_at_tool_limit + GRACE_TURNS:
                stop("tool_calls_grace")
        elif etype == "tool_execution_end":
            m["tool_calls"] += 1
            error_text = text_of(ev.get("result") or {}) if ev.get("isError") else ""
            if SPEND_NOTE_MARK in text_of(ev.get("result") or {}):
                m["spend_notes"] += 1
            if error_text.startswith(BLOCK_MARK):
                m["tool_calls_blocked"] += 1
            details = (ev.get("result") or {}).get("details") or {}
            if error_text.startswith(AFTER_SUBMIT_MARK):
                m["tool_calls_after_submit"] += 1  # blocked by the stage tool: the run had already ended
            elif ev.get("toolName") == tool:
                if ev.get("isError") or details.get("stage") != stage or key not in details:
                    m["submit_invalid"] += 1
                else:
                    m["submit_valid"] += 1
                    if accepted is None:  # the first accepted submission ends the run and is the one recorded
                        accepted, accepted_at = details, time.monotonic()
                        m["submitted_at_s"] = round(accepted_at - t0, 1)
        elif etype.startswith("auto_retry") and etype.endswith("start"):
            m["retries"] += 1
        if usage:
            cost = ledger.cost_of(model, usage)
            for k in usage:
                m["tokens"][k] += usage[k]
            m["cost_usd"] += cost
            total = ledger.record(kind, run_id, model, usage, cost)
            if total >= ledger.CAP_USD:
                stop("spend_cap")
            if m["cost_usd"] >= RUN_SPEND_LIMIT_USD:
                stop("run_spend_limit")
            elif m["cost_usd"] >= RUN_SPEND_WARN_USD and accepted is None:
                # Not a stop. The write takes a moment, so a tool that ends before it shows the figure one call late.
                note_spend_left()
        if m["tool_calls"] >= TOOL_LIMIT and turns_at_tool_limit is None:
            # Not a stop: pi-ext/call_budget.ts now blocks every tool except the submission tool.
            hit("tool_calls")
            turns_at_tool_limit = m["turns"]

    proc.wait()
    m["pi_exit_code"] = proc.returncode
    m["wall_clock_s"] = round(time.monotonic() - t0, 1)
    stack.sweep()
    m["cost_usd"] = round(m["cost_usd"], 6)
    events_f.close()
    stderr_f.close()
    (out / "final.md").write_text(final_text)

    m["submit_reminders"] = count_reminders(out / "events.jsonl")
    # Only the tool's accepted submission counts; a run without one has no submission, whatever its reply says.
    (out / "submission.json").write_text(json.dumps({
        "stage": stage, "tool": tool, "accepted": accepted is not None, "submission": accepted,
        **{k: m[k] for k in ("submit_valid", "submit_invalid", "submit_reminders", "tool_calls_after_submit")},
    }, indent=1))
    m["submission_accepted"] = accepted is not None
    if stage == "identification":
        m["findings_count"] = len(accepted["findings"]) if accepted else None
    else:
        m["resolution_status"] = accepted["resolution"]["status"] if accepted else None
    return m


def count_reminders(events_path: Path) -> int:
    """Reminders the extension sent: pi reports each one as an `entry_appended` event holding a custom_message entry."""
    n = 0
    for line in events_path.read_text().splitlines():
        ev = json.loads(line)
        entry = ev.get("entry") or {}
        if ev.get("type") == "entry_appended" and entry.get("customType") == REMINDER_TYPE:
            n += 1
    return n


def baseline_repo(parent12: str) -> Path:
    """A git repo holding /workspace as built in the image (minus node_modules): the diff base."""
    repo = ROOT / "sandbox" / "build" / parent12 / "baseline.git"
    if repo.exists():
        return repo
    tree = repo.parent / "baseline_tree"
    shutil.rmtree(tree, ignore_errors=True)
    tree.mkdir(parents=True)
    tar = subprocess.run(
        [DOCKER, "run", "--rm", f"ergo-medplum:{parent12}", "tar", "-C", "/workspace", "--exclude=node_modules", "--exclude=.git", "-cf", "-", "."],
        check=True, capture_output=True,
    ).stdout
    subprocess.run(["tar", "-x", "-C", str(tree)], input=tar, check=True)
    git = ["git", *GIT_RAW, "--git-dir", str(repo), "--work-tree", str(tree)]
    subprocess.run(["git", "init", "-q", "--bare", str(repo)], check=True)
    # $GIT_DIR/info/attributes outranks the tree's .gitattributes: store every file byte for byte.
    (repo / "info").mkdir(exist_ok=True)
    (repo / "info" / "attributes").write_text("* -text\n")
    subprocess.run([*git, "add", "-A", "-f"], check=True)
    subprocess.run([*git, "-c", "user.name=ergo", "-c", "user.email=ergo@localhost", "commit", "-q", "-m", "baseline"], check=True)
    shutil.rmtree(tree)
    return repo


def extract_patch(stack: Stack, parent12: str, out: Path) -> dict:
    repo = baseline_repo(parent12)
    final = out / "_final_tree"
    shutil.rmtree(final, ignore_errors=True)
    final.mkdir()
    tar = stack.exec("tar", "-C", "/workspace", "--exclude=node_modules", "--exclude=.git", "-cf", "-", ".", capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(final)], input=tar, check=True)
    index = out / "_index"
    genv = {**os.environ, "GIT_DIR": str(repo), "GIT_WORK_TREE": str(final), "GIT_INDEX_FILE": str(index)}
    # New files that Medplum's .gitignore ignores (build output such as tsconfig.tsbuildinfo) stay out of the
    # patch; changes to files already in the baseline are kept, ignored or not. The machine's global excludes
    # file is switched off so the patch does not depend on who runs the harness.
    git = ["git", *GIT_RAW, "-c", "core.excludesFile=/dev/null"]
    subprocess.run([*git, "read-tree", "HEAD"], env=genv, check=True)
    subprocess.run([*git, "add", "-A"], env=genv, check=True)
    diff = subprocess.run([*git, "diff", "--cached", "--binary", "HEAD"], env=genv, check=True, capture_output=True).stdout
    files = subprocess.run([*git, "diff", "--cached", "--name-status", "HEAD"], env=genv, check=True, capture_output=True, text=True).stdout
    ignored = subprocess.run([*git, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory"],
                             env=genv, check=True, capture_output=True, text=True).stdout
    (out / "patch.diff").write_bytes(diff)
    shutil.rmtree(final)
    index.unlink(missing_ok=True)
    return {"changed_files": [l for l in files.splitlines() if l], "patch_bytes": len(diff),
            "ignored_new_files": [l for l in ignored.splitlines() if l]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True)
    ap.add_argument("--stage", required=True, choices=list(STAGES), help="identification (Stage 1) or resolution (Stage 2)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--task")
    g.add_argument("--toy", action="store_true")
    ap.add_argument("--access-check", action="store_true",
                    help="toy only: allow a model approved just for access checks (approved_models.json access_check)")
    ap.add_argument("--log-requests", action="store_true",
                    help="toy only: record the shape of every request pi sends in requests.jsonl (pi-ext/log_requests.ts)")
    args = ap.parse_args()
    if (args.access_check or args.log_requests) and not args.toy:
        ap.error("--access-check and --log-requests apply to --toy runs only")

    stage = args.stage
    arm = json.loads((ROOT / "harness" / "arms.json").read_text())[args.arm]
    arm = tagged(args.arm, arm)  # every run goes through its tagged inference profile, so its spend is tagged
    spent = ledger.check_can_start(f"run {args.arm}", model=arm["model"], scope="access_check" if args.access_check else "run")
    task = None if args.toy else load_task(args.task)
    image_id = None
    # Before the credentials and the run folder, so a refused prompt (an unfrozen report) leaves no trace.
    if args.toy:
        prompt, prompt_record, image, snapshot = TOY_PROMPTS[stage], {}, "ergo-pi-toy", None
    else:
        prompt, prompt_record = render_prompt(stage, task)
        image, snapshot = f"ergo-medplum:{task['parent12']}", task["parent12"]
        try:
            image_id = inspect_image(image)
        except (OSError, subprocess.SubprocessError) as exc:
            raise SystemExit(f"Cannot inspect Docker image {image}: {exc}") from exc
    token, cred_expiry = bedrock_token()  # before anything is created, so an expired session leaves no trace
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dt%H%M%S")
    run_id = f"{'toy' if args.toy else task['id']}-{STAGES[stage]['tag']}-{args.arm}-{stamp}".lower().replace(".", "-")
    out = RESULTS_ROOT / ("smoke" if args.toy else STAGES[stage]["folder"]) / run_id
    out.mkdir(parents=True)
    scope = None if args.toy or stage != "identification" else task["scope"]
    extension = ROOT / "harness" / "pi-ext" / STAGES[stage]["extension"]

    (out / "run.json").write_text(json.dumps({
        "run_id": run_id, "arm": args.arm, "arm_config": arm, "stage": stage, "submit_tool": STAGES[stage]["tool"],
        "task": task, "toy": args.toy, "access_check": args.access_check, "log_requests": args.log_requests, "tagged": True, "image": image,
        "image_id": image_id,
        "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(), **prompt_record,
        "stage_env": stage_env(stage, scope),
        "extension": STAGES[stage]["extension"], "extension_sha256": hashlib.sha256(extension.read_bytes()).hexdigest(),
        "extensions_sha256": {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted((ROOT / "harness" / "pi-ext").glob("*.ts"))},
        "limits": {"wall_s": WALL_LIMIT_S, "tool_calls": TOOL_LIMIT, "tool_warn_fraction": TOOL_WARN_FRACTION, "grace_turns": GRACE_TURNS,
                   "after_submit_stop_s": AFTER_SUBMIT_STOP_S, "run_spend_usd": RUN_SPEND_LIMIT_USD,
                   "run_spend_warn_usd": RUN_SPEND_WARN_USD, "spend_cap_usd": ledger.CAP_USD},
        "ledger_total_at_start_usd": round(spent, 6), "aws_credentials_expire": cred_expiry, "started": now_iso(),
    }, indent=1))
    print(f"run {run_id}: ledger at ${spent:.4f}", flush=True)

    print(f"bedrock key valid until the session credentials expire: {cred_expiry}", flush=True)
    stack = Stack(run_id, image, snapshot, token)
    try:
        stack.up()
        if args.toy:
            for name, content in TOY_FILES.items():
                stack.exec("sh", "-c", f"cat > {name}", input=content, text=True)
        m = run_agent(stack, arm, prompt, out, run_id, stage, scope, (REQUEST_LOG_EXTENSION,) if args.log_requests else ())
        if args.log_requests:
            r = stack.exec("cat", "/tmp/ergo-requests.jsonl", check=False, capture_output=True, text=True)
            (out / "requests.jsonl").write_text(r.stdout)
        if args.toy:
            m["toy_files"] = stack.exec("ls", "-1", capture_output=True, text=True).stdout.split()
            if stage == "identification":  # asked to change nothing
                now = {n: stack.exec("cat", n, check=False, capture_output=True, text=True).stdout for n in TOY_FILES}
                m["toy_files_unchanged"] = now == TOY_FILES
            else:  # asked to make the tests pass
                r = stack.exec("node", "--test", check=False, capture_output=True, text=True)
                m["toy_tests_pass"] = r.returncode == 0
        else:
            m.update(extract_patch(stack, task["parent12"], out))
    finally:
        stack.down()
        secured = secure_outputs(out, token)  # also after a failed run, so no folder keeps the key
    m.update(secured)
    if secured["redactions"]:
        print(f"redacted credentials from: {secured['redactions']}", flush=True)
    m["ledger_total_usd"] = round(ledger.total(), 6)
    (out / "metrics.json").write_text(json.dumps(m, indent=1))
    outcome = ("findings_count",) if stage == "identification" else ("resolution_status",)
    keys = ("stop_reason", "limit_hit", "tool_calls", "tool_calls_blocked", "turns", "cost_usd", "wall_clock_s", "submission_accepted", *outcome,
            "submit_valid", "submit_invalid", "submit_reminders", "ledger_total_usd")
    print(json.dumps({"run_id": run_id, "stage": stage, **{k: m[k] for k in keys}, "stopped_by": m.get("stopped_by")}, indent=1))


if __name__ == "__main__":
    main()
