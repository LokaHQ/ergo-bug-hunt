# Pilot pre-registration

> NOTE: the single-stage protocol below is retired; the two-stage pilot is pre-registered in [two-stage-pilot.md](two-stage-pilot.md).

Frozen before the first scored pilot run. Any change after the first scored run gets a dated amendment at the end of this file, with its reason. The commit that adds this file is the pre-registration commit; its hash goes in the pilot report.

Drafted by Claude as curator, 2026-12-07. Claude models are two of the four arms, so the owner's sign-off below is the check on this document.

## What is frozen

| Item | Value |
|---|---|
| Arms | `ergo-1-0`, `sonnet-5-5`, `opus-5-5`, `kimi-k3-1` in [harness/arms.json](../harness/arms.json), all at thinking `high` |
| Harness | pi 1.8.0 ([sandbox/Dockerfile](../sandbox/Dockerfile)), `--mode json`, tools and system prompt as in the plan's harness table |
| Prompt | [harness/prompt.md](../harness/prompt.md); only `{scope}` changes between tasks |
| Limits per run | 60 min wall-clock, 200 tool calls, $10 of model spend ([harness/run.py](../harness/run.py)) |
| Spend cap | $300 for all model spend, smoke round included (raised from $250 by the owner on 2026-12-07, before any scored run) ([harness/ledger.py](../harness/ledger.py)) |
| Candidate pool | [catalogue/candidates.tsv](../catalogue/candidates.tsv), column `category` |
| Pilot draw | [catalogue/pilot_draft.tsv](../catalogue/pilot_draft.tsv): seed 20261205, per-cell allocation in [select_pilot.py](../catalogue/select_pilot.py), G4 cutoff 2026-10-23 |
| Tasks | [catalogue/pilot.tsv](../catalogue/pilot.tsv): 15 tasks and 5 reserves, with parent commit and scope |
| Gates | [results/pilot/gates.md](../results/pilot/gates.md) |

## Task rules

- **Scope.** Each directory that holds a changed source file, widened one level if it holds fewer than 5 source files, with nested directories merged. A scope can list several directories, separated by commas.
- **Curation before runs.** A task's hidden test, target tests and `CURATION.md` are final before any arm runs that task. Its hidden test must fail 3 of 3 at the parent and pass 3 of 3 with the reference fix. Each curator edit is recorded with its reason.
- **Replacement.** A task that fails curation, or whose fix spans packages the sandbox cannot test, is replaced by the next eligible fix in its cell's seeded order (the reserves first). The replaced task and the reason are recorded in `pilot.tsv`.
- **No edits after runs.** Hidden tests are not changed after any arm has run the task. The plan's manual review of runs that edited the target file and still failed is reported separately and does not change scores.

## Run order

1. Ergo and Sonnet run each task as soon as it passes curation.
2. Opus and Kimi follow once grading has worked on at least three tasks. Kimi's first run goes alone: if it costs more than $8, Kimi stops for the owner's decision.
3. The sweep (one run per arm, unscored) runs after all 60 scored runs, if the budget allows.

One run per arm per task. A run that ends in a harness fault (no model call recorded, sandbox failure, or expired AWS credentials) is rerun and the fault recorded. A run that hits a limit, refuses, or produces a provider error is scored as it stands.

## Metrics

Per arm, over the tasks every arm completed:

- Fix rate: `fixed` ÷ tasks, with `fixed_with_regression` reported separately
- Cost per fixed defect and time per fixed defect
- Tokens per run (input, output, cache read, cache write) and tool calls
- Findings, judged as target, other real issue or false positive, and confirmed real issues per run
- Limit hits, refusals and provider errors

The pilot is directional: with 15 tasks a 50% fix rate carries about ±25 points. The decision rule applies to the full run only.

## Owner sign-off

Pending. The owner signs off by adding the four arms' models to [harness/approved_models.json](../harness/approved_models.json).

## Amendments

### 2026-12-08: findings turn at the tool-call limit, and a calls-left note

**Reason.** Ergo reached the 200-call limit on 5 of the first 6 tasks (`b76465949`, `d9f8721a9`, `a1d205f2d`, `92672d598`, `27ba00c48`). The runner stopped pi at the limit, before the agent could call `submit_findings`, and the prompt does not mention the limit. Ergo's finding counts on those tasks are zero because the runs were cut off, which biases the findings metric against Ergo. A trace review found that Ergo was not working on the target defect when cut off in any of the five, so the limit itself stays at 200 (REPORT.md, "Ergo's tool-call limit hits").

**Change.** It applies to every arm from the next scored run on. The prompt ([harness/prompt.md](../harness/prompt.md)) is unchanged.

- [harness/pi-ext/call_budget.ts](../harness/pi-ext/call_budget.ts) counts tool calls the way the runner does. Once 12.5% of the limit or less is left (25 calls of 200; `ERGO_TOOL_WARN_FRACTION`), it appends a note with the calls left to each tool result. Past the limit it blocks every tool except `submit_findings` with an error that asks for the submission.
- [harness/run.py](../harness/run.py) no longer stops pi when the limit is reached. It records `limit_hit: tool_calls`, allows 3 more turns for the submission (`ERGO_GRACE_TURNS`), then stops pi (`stopped_by: tool_calls_grace`). `metrics.json` adds `tool_calls_blocked`. The wall-clock, run-spend and spend-cap limits are unchanged.
- The note and block texts were written by Claude under the owner's waiver of 2026-12-08 ("you can write the warning text"). They are the strings in `call_budget.ts`.
- Checked on 2026-12-08 with a toy run on Haiku with the limit set to 2 (`results/smoke/toy-haiku-5-5-20261208t005758`, $0.0015). The first two calls ran with notes attached, the next two were blocked, and the agent then submitted valid findings.

**Runs already scored.** The change acts only after call 175. No scored run reached that point except Ergo's five capped runs: the most calls by any other run was 168 (Kimi, `b76465949`), and Ergo's uncapped run used 148 (`fbec40d38`). Every other run stands as scored, because it would have seen the same conditions under the new rules.

**Reruns.** Ergo is rerun once on each of the five capped tasks under the new rules, after all 15 tasks have been run by all four arms. Each rerun replaces the original for every metric, whatever its outcome. The originals stay in `results/pilot/`, marked superseded. This overrides "scored as it stands" in Run order for these five runs only.
