# Stage 2 bug reports

One report per task, `<commit>.md`. The runner inserts it into [the Stage 2 prompt](../../harness/prompts/stage2_resolution.md) as `{report}`, and only if its SHA-256 is listed in `SHA256SUMS`.

## How a report is made

1. The judge model (`us.openai.gpt-6.2-sol`, not a contestant) writes it under [grading/report_rubric.md](../../grading/report_rubric.md). It works from the fix commit subject, the reference fix's source changes, the target test names, and the hidden test changes. It also lists its pinned choices: outcomes the tests accept in only one form, which the report has to state, so it gives away part of the fix's shape. `uv run grading/write_reports.py [--task <commit>]`
2. Mechanical checks, with no model involved:
   - no file path or file name from the fix or the tests;
   - no commit hash, issue or pull request number, and no test name;
   - no identifier-like value (a UID, a UUID, a number of five digits or more) that a search of the checkout or the hidden tests finds;
   - the four bold parts (Summary, Steps to reproduce, Observed, Expected), in order;
   - 100 to 250 words.
3. A separate judge-model call ([grading/report_clue_prompt.md](../../grading/report_clue_prompt.md)), which sees the fix and the tests, lists clues: paths, code identifiers, references, the cause, the fix beyond the pinned choices, test mechanics, values copied from the tests, checks that need no fix, and correct behavior listed as Observed.
4. A third call ([grading/report_sufficiency_prompt.md](../../grading/report_sufficiency_prompt.md)) sees the report and the tests but not the fix, as the agent would. It looks for a plausible fix that follows the report and still fails a target test.
5. If a check fails, the writer revises, up to three drafts in all. Claude does not edit reports.
6. The regression screen: the task's reference fix must have graded "fixed, no regressions" (recorded in its CURATION.md).

A change to the rubric or the checks is adopted only if a blind review by the judge model agrees with it: `uv run grading/review_report_rubric.py --before <git ref>`. That review compares the prompts before and after, and each task's report before and after in random order, without being told who proposed the change or why. Its record goes to `~/code/aws-ergo-hidden/report_rubric_review-<UTC time>.json`.

The full record for each task goes to `~/code/aws-ergo-hidden/<commit>/report_review.json`, kept out of this repo because it names hidden tests. It holds every draft, every check and the cost.

When writer rounds do not converge, the owner can hand the choice to a decider: a fresh Codex session (GPT-6.2 Sol, read-only) that sees every candidate version under shuffled neutral labels, with each one's check and blind-review findings, the rubric, the fix and the tests. It freezes one version as is, freezes it with the smallest edits, or calls the task not freezable. The standard checks then run on its report, and it gets one more turn to confirm or fix what they flag. Claude assembles the packet from those records and does not choose or edit. 72273c802, 92672d598 and 5edd2accf were finished this way on 2026-12-08, and d3277237c was ruled not freezable twice and excluded; the records are in `~/code/aws-ergo-hidden/<commit>/report_decider/`.

## Freezing

A report here is a draft until the owner signs it off. On 2026-12-08 the owner signed off in advance every remaining report that passes all of steps 2 to 4 and 6 above (`write_reports.py` status `ready_for_owner`); those are frozen without a separate review, and the rest go to the decider. To freeze a signed-off report, add its hash:

```bash
cd catalogue/reports && shasum -a 256 <commit>.md >> SHA256SUMS
```

Freeze each report before any contestant rehearsal uses it. After that, any edit changes the hash, and the runner refuses the report. `shasum -a 256 -c SHA256SUMS` checks every frozen report.
