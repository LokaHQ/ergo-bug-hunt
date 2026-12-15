# Stage 2 amendment 1: method

The Stage 2 gate ([GATE.md](GATE.md)) failed all 14 tasks on outside-reviewer findings. The pre-registration lets a Stage 2 artifact (report, hidden tests, grader) change only on such a finding, through an amendment, before any Stage 2 run. This file fixes how that amendment is made. It was written on 2026-12-09, before any change.

## Owner decisions (2026-12-09)

- Amend rather than drop.
- **Waiver:** Codex (`gpt-6.2-sol`, high reasoning, the outside reviewer's family) may write the changes to the grader, hidden tests and reports. This waives, for this amendment only, the project rule that no model edits a hidden test or task prompt. Claude (Opus 5.5, a contestant family) supervises: it writes the briefs, runs the sessions and the grader, copies files and records results. It does not write, edit or choose any change. Each brief is stored with its outputs in `~/code/aws-ergo-hidden/_coordinator/amend1/`.
- The goal set by the owner: **a fix that does what the report asks must pass, however it is written**, not only the Medplum engineers' version.

## The five rules every amended task must meet

1. The hidden tests fail at the parent (empty patch: `not_fixed`) and pass with the reference fix (`fixed`, two grades).
2. The partial fix that exposed a gap now grades `not_fixed`.
3. Two new independent fixes, written by fresh Codex sessions from the amended prompt alone (no hidden test, no reference fix, no earlier fix), grade `fixed`. The earlier independent fix is graded too and should still pass.
4. Every new or changed assertion traces to a sentence in the report. If none exists, the report gains that requirement or the assertion is dropped.
5. Tests check observable behavior (responses, stored data, access), not internal names, file layout or code structure.

## Steps

1. **Backup.** Before any change, every task folder, `grade.py` and the reports were copied to `amend1/original/`. Changes are made in `amend1/staging/` and validated there (the grader reads it through `ERGO_HIDDEN_DIR`). Nothing reaches `~/code/aws-ergo-hidden/<task>/`, `grading/grade.py` or `catalogue/reports/` before the owner signs off.
2. **Grader.** A fresh Codex session gets check 1's review, its synthetic cases and the exposure map, and fixes the `blocking` defects and any `minor` defect that can change an outcome, without changing outcomes elsewhere. It extends the synthetic cases, and all must pass. If the baseline format changes, every task's baseline is regenerated.
3. **Tasks.** One fresh Codex session per task that failed check 2 or 3 (12 tasks). It gets that task's findings (check 2 adjudication, check 3 problems), the report, the rubric, the hidden tests, the reference fix, the partial fix and the snapshot source. For each finding it decides: tighten the tests (traced to an existing report sentence), add the requirement to the report and test it, fix the report only, leave it with a reason, or recommend dropping the task. It writes the changed files, a trace table (assertion → report sentence) and its decisions. An amended report must still meet the rubric (four bold parts, 100 to 250 words, no file names, test names, hashes or copied values).
4. **Validation.** Claude runs the grader and the fresh fixer sessions for rules 1 to 3, and the report's mechanical checks. A fresh Codex reviewer checks rules 4 and 5 and runs the repository's clue and sufficiency prompts on the amended report. A task that breaks a rule goes back to its amender once; if it still fails, it is dropped.
5. **Re-gate.** The three gate checks run again on the amended artifacts with fresh sessions and the same method: check 1 on the new grader, check 2 with the rule 3 fixes and a new partial-fix attempt, check 3 on the amended prompts. **One round only:** a task that fails the re-gate is dropped for every arm.
6. **Record.** Results go into this file and GATE.md, and the amendment text into the pre-registration's Amendments section. On the owner's sign-off, the staged files are installed and the amended reports frozen (new hashes in `SHA256SUMS`).

## Simplification (owner decision, 2026-12-09 evening)

After the first validation round, the owner judged the method heavier than the question needs and chose a lighter
path. This section replaces steps 4 and 5 where they differ. It was written before any rule 1 to 3 grade of an
amended task was read. What was known when it was written: the 22 rule 4/5 reviewer sessions had finished (rules
verdicts: 3 pass, 8 fail; their reasons not read), and 6 fresh fixers had failed on a Codex usage limit.

- **Grader.** Grader v2 (`amend1/grader2/`) is accepted on this evidence: Codex's 56 synthetic cases pass, and live
  baselines on all 14 tasks ran with no error and the same test files and counts as the pre-amendment baselines
  (2a9ac9b05 has 16 more results, from raw titles now kept distinct). The re-gate's check 1 is not run.
- **Keep rule, measured only.** A task is kept only if every check passes:
  1. the empty patch grades `not_fixed`;
  2. the reference fix grades `fixed` in both of two grades;
  3. the gate's partial fix, where it exposed a gap, grades `not_fixed`;
  4. every fresh fix grades `fixed` (two per amended task; for the two unamended tasks, b76465949 and baed14789,
     the gate's independent fix).

  A fix or partial fix that misses its expected outcome gets a second grade; the check passes if either grade
  gives it. A task that fails any check is dropped for every arm. There is no send-back and no adjudication. The
  earlier independent fix of an amended task is graded and recorded, but does not decide.
- **Rule 4/5 review.** The reviewer verdicts and the clue and sufficiency results are recorded, but do not decide.
- **Re-gate (step 5).** Not run.
- **105c3f03d.** Dropped on its amender's recommendation (the partial fix still passes, and the amender found no
  reliable test for the race the report describes). The owner's "keep all 14 tasks" decision below would have kept
  it in Stage 2 with a flag. Amendment 2 of the pre-registration (2026-12-10) then stopped Stage 2 at the 11 tasks of
  batch 1, so it never ran. (Note added 2026-12-10.)
- **Fresh fixes from Opus 5.5.** Codex hit its usage limit. The owner asked that the remaining fresh fixes (both for
  5edd2accf, fbec40d38 and a1d205f2d, and both for the late amendments 3cb2de212 and fce7a9045) be written by Opus
  5.5 subagents. Each gets the same prompt as the Codex fixers (the template with the amended report and the same
  closing instructions), and no conversation context, hidden test, reference fix or earlier fix. It is told to read
  only its checkout. Each fix is named `opus_a` or `opus_b` in `amend1/val/<task>/`.

  **Bias note.** Opus 5.5 is a contestant. These fixes decide whether a task stays, so the kept set could lean
  toward tasks whose tests accept the way Claude writes fixes. The coordinating session is also Opus 5.5; the
  subagents get only the prompt. Proposed AI-only mitigation: once the Codex quota resets, write one Codex fresh fix
  for each of these five tasks with the same prompt, and keep a task only if that fix passes too.

## Owner decision: keep all 14 tasks (2026-12-09 evening)

After seeing the drops, the owner decided not to shrink Stage 2 below Stage 1's 14 tasks. This replaces "dropped
for every arm" in the simplified keep rule:

- A task that fails a check gets one targeted repair, written by Codex, aimed at that failure only. Then it is graded
  again with the same checks.
- A task that cannot be repaired stays in Stage 2 with a flag saying what its tests miss. The analysis reports
  results on all 14 tasks and again without the flagged ones.
- Stage 2 runs in batches. Batch 1 holds only tasks that pass every check, with tests and reports frozen before any
  run. Repaired tasks run in a later batch, after their repair passes.
- The shared Stage 2 prompt template is unchanged. Template changes the amenders requested are not made, so every
  batch gets the same instructions.

## Results

Measured on 2026-12-09 with grader v2, against the staged hidden tests (`amend1/val/<task>/`, table regenerated by
`amend1/tally.py --md`). Each cell lists the outcome of every grade.

| Task | Empty | Reference | Gap partial | Fresh fixes | Old indep. fix | Status |
|---|---|---|---|---|---|---|
| b76465949 | not_fixed | fixed/fixed | – | gate fix: fixed | fixed | ready |
| baed14789 | not_fixed | fixed/fixed | – | gate fix: fixed | fixed | ready |
| a1d205f2d | not_fixed | fixed/fixed | not_fixed | opus_a: fixed; opus_b: fixed | fixed | ready |
| fbec40d38 | not_fixed | fixed/fixed | not_fixed | opus_a: fixed; opus_b: fixed | fixed | ready |
| 5edd2accf | not_fixed | fixed/fixed | not_fixed | opus_a: fixed; opus_b: fixed | fixed | ready |
| 3cb2de212 | not_fixed | fixed/fixed | not_fixed | opus_a: fixed; opus_b: fixed | fixed | ready |
| fce7a9045 | not_fixed | fixed/fixed | not_fixed | opus_a: fixed; opus_b: fixed | fixed | ready |
| e74669dbc | not_fixed | fixed/fixed | – | fresh_a: fixed; fresh_b: fixed | fixed | ready |
| 92672d598 | not_fixed | fixed/fixed | – | fresh_a: fixed; fresh_b: fixed | fixed | ready |
| 2a9ac9b05 | not_fixed | fixed/fixed | not_fixed | fresh_a: fixed; fresh_b: fixed | not_fixed | ready |
| 27ba00c48 | not_fixed | fixed/fixed | not_fixed | fresh_a: fixed; fresh_b: fixed | fixed | ready |
| 72273c802 | not_fixed | fixed_with_regression ×2 | – | fresh_a, fresh_b: fixed_with_regression | fixed_with_regression | repair |
| d9f8721a9 | not_fixed | fixed/fixed | not_fixed | fresh_a, fresh_b: fixed_with_regression | fixed | repair |
| 105c3f03d | not_fixed | fixed/fixed | fixed | – | fixed | keep, flagged |

"Fresh fixes" are by Codex (`fresh_*`) or by blind Opus 5.5 subagents (`opus_*`; see the bias note above). 2a9ac9b05's
old independent fix was written from the report before the amendment, which did not state the new requirement.

- **72273c802.** Every grade, including the empty patch, reports the same regression: a test the amender removed on
  purpose (its DECISIONS.md). Grader v2 counts a missing test from a replaced hidden file as a regression unless
  task.json lists it in `superseded_tests`, which the amender's brief did not mention. Repair: Codex adds that one
  entry.
- **d9f8721a9.** Both Codex fresh fixes pass the targets, but break four existing tests on identity-less tokens from
  clients not bound to a subject. The report says a missing `sub` returns 401 without limiting it to bound clients.
  Repair: Codex clarifies the report, then two new fresh fixes are graded.
- **105c3f03d.** The tests cannot detect the concurrent-request part of the defect, so the partial fix passes.
  Kept with that flag; no repair.
- **Rule 4/5 review.** Rules verdicts: 3 pass, 8 fail; sufficiency: 9 yes, 2 no (d9f8721a9, 5edd2accf). Recorded in
  `amend1/review/`, not used to decide.

**Installed (2026-12-09).** For the 11 ready tasks, the staged hidden files and v2 baselines were copied into
`~/code/aws-ergo-hidden/<task>/`, and the 9 amended reports into `catalogue/reports/` with new hashes in
`SHA256SUMS`. Grader v2 replaced `grading/grade.py`. Checks: all report hashes verify, the 9 amended reports pass the
mechanical checks, and a live grade of fbec40d38's reference fix through the installed grader gives `fixed` with no
regression. The three repair tasks keep their pre-amendment files until their repair passes.
