"""Shows the exact Bedrock request pi would send for each arm, without sending it (no model call, no spend).

For each arm, runs the runner's own pi command (run.pi_command) in the toy image with networking disabled
(`docker run --network none`), plus a capture extension loaded last. The capture extension writes the final
ConverseStream payload, after every other extension has changed it, and exits before pi tries the network.
Prints per arm and stage: model id, inferenceConfig, additionalModelRequestFields, where cache points sit, and the tools.

Usage: uv run harness/preflight.py [--untagged] [--stage <stage>] [arm ...]   (default: every arm in harness/arms.json)
--untagged shows the request with the plain model id instead of the tagged profile ARN (offline only; every real run uses the profile).
--stage checks one stage (run.py --stage); without it, Stage 1 (identification) and Stage 2 (resolution).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import DOCKER, ROOT, STAGES, pi_command, stage_env, tagged  # noqa: E402

CAPTURE_TS = """\
import { writeFileSync } from "node:fs";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
export default function (pi: ExtensionAPI) {
\tpi.on("before_provider_request", (event) => {
\t\twriteFileSync("/out/payload.json", JSON.stringify(event.payload));
\t\tprocess.exit(0);
\t});
}
"""


def cache_points(payload: dict) -> list[str]:
    where = []
    for i, block in enumerate(payload.get("system") or []):
        if "cachePoint" in block:
            where.append(f"system[{i}]")
    for i, msg in enumerate(payload.get("messages") or []):
        for j, block in enumerate(msg.get("content") or []):
            if "cachePoint" in block:
                where.append(f"messages[{i}].content[{j}]")
    for i, tool in enumerate((payload.get("toolConfig") or {}).get("tools") or []):
        if "cachePoint" in tool:
            where.append(f"tools[{i}]")
    return where


def capture(name: str, arm: dict, stage: str) -> dict:
    payload = capture_payload(arm, stage)
    if "error" in payload:
        return {"arm": name, "stage": stage, "ok": False, "error": payload["error"]}
    tools = [t["toolSpec"]["name"] for t in (payload.get("toolConfig") or {}).get("tools") or [] if "toolSpec" in t]
    return {
        "arm": name,
        "stage": stage,
        # The stage's submission tool is offered and no other stage's is.
        "ok": STAGES[stage]["tool"] in tools and not ({s["tool"] for s in STAGES.values()} - {STAGES[stage]["tool"]}) & set(tools),
        "modelId": payload.get("modelId"),
        "inferenceConfig": payload.get("inferenceConfig"),
        "additionalModelRequestFields": payload.get("additionalModelRequestFields"),
        "cachePoints": cache_points(payload),
        "tools": tools,
    }


def capture_payload(arm: dict, stage: str) -> dict:
    """The full ConverseStream payload pi would send for this arm and stage, or {"error": ...}."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_p = Path(tmp)
        (tmp_p / "ext").mkdir()
        (tmp_p / "ext" / "capture.ts").write_text(CAPTURE_TS)
        (tmp_p / "out").mkdir()
        env = {"AWS_BEARER_TOKEN_BEDROCK": "preflight-no-network", "AWS_REGION": "us-east-1", **arm.get("env", {}), **stage_env(stage, None)}
        cmd = [
            DOCKER, "run", "--rm", "--network", "none",
            "-v", f"{ROOT / 'harness' / 'pi-ext'}:/opt/ergo/pi-ext:ro",
            "-v", f"{tmp_p / 'ext'}:/opt/preflight:ro", "-v", f"{tmp_p / 'out'}:/out",
            *[a for k, v in env.items() for a in ("-e", f"{k}={v}")],
            "-w", "/workspace", "--entrypoint", "sh", "ergo-pi-toy", "-c", 'mkdir -p /tmp/pi-agent && exec "$@"', "sh",
            *pi_command(arm, "Preflight: list the files in this directory.", stage, ("/opt/preflight/capture.ts",)),
        ]
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180)
        out = tmp_p / "out" / "payload.json"
        if not out.exists():
            return {"error": (r.stderr or r.stdout)[-800:]}
        return json.loads(out.read_text())


def main() -> None:
    arms = json.loads((ROOT / "harness" / "arms.json").read_text())
    argv = sys.argv[1:]
    use_tagged = "--untagged" not in argv
    stages = ["identification", "resolution"]
    if "--stage" in argv:
        i = argv.index("--stage")
        stages = [argv[i + 1]]
        if stages[0] not in STAGES:
            raise SystemExit(f"unknown stage {stages[0]}; expected one of {', '.join(STAGES)}")
        del argv[i:i + 2]
    names = [a for a in argv if a != "--untagged"] or list(arms)
    results = [capture(n, tagged(n, arms[n]) if use_tagged else arms[n], st) for n in names for st in stages]
    print(json.dumps(results, indent=1))
    sys.exit(0 if all(r["ok"] for r in results) else 1)


if __name__ == "__main__":
    main()
