"""Draw the pilot set from catalogue/candidates.tsv by stratified random sampling.

Strata are (category, provenance) cells. Each cell is shuffled with its own
seed, so the draw is reproducible and no person or model picks defects by hand.
The 2026-12-07 draw uses Claude's relabeled column: --labels category.

Usage: uv run catalogue/select_pilot.py [--seed N] [--labels COLUMN] [--out PATH]
"""

import argparse
import csv
import random
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent

# (category, provenance) -> (pilot picks, reserves).
# 15 picks: 9 H and 6 C, every security category, roughly proportional to the
# pool (AC 22, AUTH 18, INT 4, MIN 3). MIN has no H defects, so its pick is C.
# INT has one H defect, so its reserve is C.
ALLOCATION = {
    ("AC", "H"): (5, 1),
    ("AC", "C"): (2, 1),
    ("AUTH", "H"): (3, 1),
    ("AUTH", "C"): (3, 1),
    ("INT", "H"): (1, 0),
    ("INT", "C"): (0, 1),
    ("MIN", "C"): (1, 0),
}
SECURITY = {"AC", "AUTH", "INT", "MIN"}
# Gate G4: a fix qualifies only if it is newer than every arm's knowledge cutoff. Kimi K3.1 states no
# cutoff, so the plan's fallback uses its release date, 2026-10-23 (results/pilot/gates.md).
# Ineligible fixes keep their place in the cell's shuffle; the next eligible fix takes their role.
LATEST_CUTOFF = "2026-10-23"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", default="20261205")
    ap.add_argument("--labels", default="category")
    ap.add_argument("--candidates", type=Path, default=HERE / "candidates.tsv")
    ap.add_argument("--out", type=Path, default=HERE / "pilot_draft.tsv")
    args = ap.parse_args()

    with args.candidates.open(newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))

    cells = defaultdict(list)
    for r in rows:
        if r[args.labels] in SECURITY:
            cells[(r[args.labels], r["provenance"])].append(r)

    out = []
    for cell in sorted(cells):
        picks, reserves = ALLOCATION.get(cell, (0, 0))
        members = sorted(cells[cell], key=lambda r: r["commit"])
        eligible = [r for r in members if r["date"] > LATEST_CUTOFF]
        if len(eligible) < picks + reserves:
            print(f"cell {cell} has {len(members)} defects, needs {picks + reserves}", file=sys.stderr)
            return 1
        random.Random(f"{args.seed}:{cell[0]}:{cell[1]}").shuffle(members)
        taken = 0
        for rank, r in enumerate(members, 1):
            if r["date"] <= LATEST_CUTOFF:
                role = "excluded_g4"
            else:
                taken += 1
                role = "pilot" if taken <= picks else "reserve" if taken <= picks + reserves else "pool"
            out.append({"role": role, "cell": f"{cell[0]}-{cell[1]}", "cell_rank": rank, **r})

    order = {"pilot": 0, "reserve": 1, "pool": 2, "excluded_g4": 3}
    out.sort(key=lambda r: (order[r["role"]], r["cell"], r["cell_rank"]))
    fields = ["role", "cell", "cell_rank"] + list(rows[0].keys())
    with args.out.open("w", newline="") as f:
        f.write(f"# seed={args.seed} labels={args.labels} source={args.candidates.name} g4_latest_cutoff={LATEST_CUTOFF}\n")
        w = csv.DictWriter(f, fieldnames=fields, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out)

    for role in ("pilot", "reserve"):
        chosen = [r for r in out if r["role"] == role]
        print(f"{role}: {len(chosen)}")
        for r in chosen:
            print(f"  {r['cell']:<7} {r['commit']}  {r['subject']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
