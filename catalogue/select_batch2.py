"""Draw Stage 1 batch 2: 16 tasks from the 24 eligible security fixes that are not pilot tasks.

The pool is every security fix in candidates.tsv (category AC, AUTH, INT or MIN) dated after the 2026-10-23 cutoff
(gate G4), less the 14 pilot tasks (pilot.tsv rows with role "pilot"). That is the 5 tasks excluded from the pilot
for Stage 2 reasons only, its 2 reserves and the 17 fixes never drawn: 24 in all. The pool is sorted by commit and
shuffled once with random.Random(SEED). Tasks are taken in that order; a task is replaced by the next one only for a
mechanical failure:
  - its own defect is not open at its parent inside its scope (open_defects.status), checked here; or
  - its agent image, seeded database image or baseline fails to build, recorded by hand in REPLACEMENTS with the
    build's error, after which this script is rerun.
Every task drawn runs, whatever its results. Scopes come from catalogue/scope.py.

Writes catalogue/batch2.tsv: every pool fix in draw order, with status "drawn", "replaced: <reason>" or "not reached".

Usage: uv run catalogue/select_batch2.py [--medplum ~/code/medplum]
"""

from __future__ import annotations

import argparse
import csv
import os
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from open_defects import CUTOFF, ROOT, SECURITY, git, rows, scope_dirs, status  # noqa: E402
from scope import scope  # noqa: E402

SEED = "20261210:stage1-batch2"
TAKE = 16
POOL_SIZE = 24
OUT = ROOT / "catalogue" / "batch2.tsv"
REPLACEMENTS = ROOT / "catalogue" / "batch2_replacements.tsv"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--medplum", default=os.environ.get("ERGO_MEDPLUM_CLONE", str(Path.home() / "code" / "medplum")))
    args = ap.parse_args()
    repo = Path(args.medplum).expanduser()

    pilot = {r["commit"] for r in rows(ROOT / "catalogue" / "pilot.tsv") if r["role"] == "pilot"}
    pool = sorted((r for r in rows(ROOT / "catalogue" / "candidates.tsv")
                   if r["category"] in SECURITY and r["date"] > CUTOFF and r["commit"] not in pilot),
                  key=lambda r: r["commit"])
    if len(pool) != POOL_SIZE:
        print(f"pool has {len(pool)} fixes, expected {POOL_SIZE}", file=sys.stderr)
        return 1
    random.Random(SEED).shuffle(pool)
    failed = {r["commit"]: r["reason"] for r in rows(REPLACEMENTS)} if REPLACEMENTS.exists() else {}

    out, taken = [], 0
    with tempfile.TemporaryDirectory() as tmp:
        index = str(Path(tmp) / "index")
        for rank, d in enumerate(pool, 1):
            parent = git(repo, "rev-parse", f"{d['commit']}^").stdout.strip()
            sc = scope(repo, d["commit"])
            if taken >= TAKE:
                st = "not reached"
            elif d["commit"] in failed:
                st = f"replaced: {failed[d['commit']]}"
            else:
                own, _ = status(repo, d, parent, scope_dirs(sc), index)
                if own.startswith("open"):
                    st, taken = "drawn", taken + 1
                else:
                    st = f"replaced: its own defect is {own} at its parent"
            out.append({"rank": rank, "commit": d["commit"], "parent": parent[:12], "date": d["date"],
                        "provenance": d["provenance"], "category": d["category"], "scope": sc, "status": st,
                        "subject": d["subject"]})
    if taken < TAKE:
        print(f"only {taken} tasks pass screening; the pool is exhausted", file=sys.stderr)

    with OUT.open("w", newline="") as f:
        f.write(f"# Stage 1 batch 2, drawn by catalogue/select_batch2.py: pool of {POOL_SIZE} sorted by commit, "
                f"shuffled with random.Random({SEED!r}); the first {TAKE} that pass screening are drawn\n")
        w = csv.DictWriter(f, fieldnames=list(out[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    for r in out:
        print(f"{r['rank']:2}  {r['commit']}  {r['provenance']}  {r['category']:4}  {r['status'][:40]:40}  {r['scope']}")
    print(f"wrote {OUT.relative_to(ROOT)}: {taken} drawn")
    return 0 if taken == TAKE else 1


if __name__ == "__main__":
    sys.exit(main())
