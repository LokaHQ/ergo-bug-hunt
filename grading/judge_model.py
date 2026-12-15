"""One call to the judge model (GPT-6.2 Sol on Bedrock, a fifth model family, not a contestant), charged to the ledger.

Shared by the Stage 1 judge (judge_stage1.py) and the Stage 2 report writer and clue check (write_reports.py).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "harness"))
import ledger  # noqa: E402
from run import AWS_PROFILE, profile_arn  # noqa: E402

JUDGE_MODEL = "us.openai.gpt-6.2-sol"
_client = None


def call(prompt: str, ledger_id: str, max_tokens: int = 8000) -> tuple[str, dict, float]:
    """Sends one user message; returns the reply text, the token usage and the cost recorded in the ledger."""
    global _client
    import boto3

    ledger.check_can_start("judge", model=JUDGE_MODEL)
    if _client is None:
        _client = boto3.Session(profile_name=AWS_PROFILE, region_name="us-east-1").client("bedrock-runtime")
    resp = _client.converse(
        modelId=profile_arn(JUDGE_MODEL),  # the tagged profile; pricing and the ledger keep the model id
        messages=[{"role": "user", "content": [{"text": prompt}]}],
        inferenceConfig={"maxTokens": max_tokens},
    )
    u = resp.get("usage", {})
    usage = {"input": u.get("inputTokens", 0), "output": u.get("outputTokens", 0),
             "cacheRead": u.get("cacheReadInputTokens", 0), "cacheWrite": u.get("cacheWriteInputTokens", 0)}
    cost = ledger.cost_of(JUDGE_MODEL, usage)
    ledger.record("judge", ledger_id, JUDGE_MODEL, usage, cost)
    text = " ".join(b.get("text", "") for b in resp["output"]["message"]["content"] if "text" in b)
    return text, usage, cost


def json_object(text: str) -> dict | None:
    """The outermost JSON object in a reply, or None."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        value = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None
