"""Spend ledger and hard cap shared by the probe, runner and judge.

Every model call is priced from harness/pricing.json and appended to the ledger file.
The cap is enforced before a call starts (refuse at or above START_LIMIT) and during a
run (the runner stops the run once the ledger total plus the run's live cost reaches CAP).
"""

from __future__ import annotations

import fcntl
import json
import os
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRICING_PATH = ROOT / "harness" / "pricing.json"
APPROVED_PATH = ROOT / "harness" / "approved_models.json"
# New entries go to the pilot ledger; the cap counts every ledger, so the smoke round's spend stays inside it.
LEDGER_PATH = Path(os.environ.get("ERGO_LEDGER", ROOT / "results" / "pilot" / "spend.json"))
PRIOR_LEDGERS = [ROOT / "results" / "smoke" / "spend.json"]

# $700 for all model spend, smoke round included: the experiment owner's cap (raised from $250 on 2026-12-07, from $300
# on 2026-12-09 for Stage 2, from $475, $550 and then $650 on 2026-12-10 for Stage 1 batch 2; prereg amendments of those dates).
CAP_USD = float(os.environ.get("ERGO_CAP_USD", "700"))
# No run starts within $20 of the cap, which absorbs runs already in flight (prereg amendment 2).
START_LIMIT_USD = float(os.environ.get("ERGO_START_LIMIT_USD", "680"))


class CapExceeded(RuntimeError):
    pass


class NotApproved(RuntimeError):
    pass


def _pricing() -> dict:
    return json.loads(PRICING_PATH.read_text())["models"]


def cost_of(model: str, usage: dict) -> float:
    """Price one call. usage keys: input, output, cacheRead, cacheWrite (token counts)."""
    table = _pricing()
    if model not in table:
        raise KeyError(f"no price for {model} in {PRICING_PATH}")
    entry = table[model]
    inp = int(usage.get("input", 0) or 0)
    out = int(usage.get("output", 0) or 0)
    cr = int(usage.get("cacheRead", 0) or 0)
    cw = int(usage.get("cacheWrite", 0) or 0)
    rates = entry["long_ctx"] if inp + cr + cw > entry["long_context_threshold"] else entry["standard"]
    return (inp * rates["input"] + out * rates["output"] + cr * rates["cacheRead"] + cw * rates["cacheWrite"]) / 1e6


def _read(path: Path | None = None) -> list[dict]:
    path = path or LEDGER_PATH
    if not path.exists():
        return []
    return json.loads(path.read_text() or "[]")


def _prior_total() -> float:
    return sum(e["cost_usd"] for p in PRIOR_LEDGERS if p != LEDGER_PATH for e in _read(p))


def total() -> float:
    return _prior_total() + sum(e["cost_usd"] for e in _read())


def check_can_start(label: str, *, model: str, scope: str = "run") -> float:
    """Refuse a model call unless the model is approved for spending and the ledger is under the start limit.

    scope "access_check" also accepts the models approved only for harness/access_check.py's capped calls.
    """
    data = json.loads(APPROVED_PATH.read_text())
    approved = data["models"] + (data.get("access_check", []) if scope == "access_check" else [])
    if model not in approved:
        raise NotApproved(f"{label}: {model} is not in {APPROVED_PATH.name}; the experiment owner approves models for spending")
    spent = total()
    if spent >= START_LIMIT_USD:
        raise CapExceeded(f"{label}: ledger total ${spent:.4f} is at or above the start limit ${START_LIMIT_USD:.2f}")
    return spent


def record(kind: str, run_id: str, model: str, usage: dict, cost_usd: float | None = None, note: str = "") -> float:
    """Append one entry and return the new total."""
    if cost_usd is None:
        cost_usd = cost_of(model, usage)
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LEDGER_PATH.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        entries = _read()
        entries.append(
            {
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "kind": kind,
                "run_id": run_id,
                "model": model,
                "usage": usage,
                "cost_usd": round(cost_usd, 6),
                "note": note,
            }
        )
        LEDGER_PATH.write_text(json.dumps(entries, indent=1))
    return _prior_total() + sum(e["cost_usd"] for e in entries)


if __name__ == "__main__":
    print(f"ledger {LEDGER_PATH}: {len(_read())} entries; total with prior ledgers ${total():.4f} (cap ${CAP_USD:.2f}, start limit ${START_LIMIT_USD:.2f})")
