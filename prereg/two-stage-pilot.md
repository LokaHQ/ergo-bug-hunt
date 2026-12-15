# Two-stage pilot pre-registration

Frozen before the first scored run of the two-stage pilot. Any change after that run gets a dated amendment at the end of this file, with its reason. The commit that adds this file is the pre-registration commit; its hash goes in the pilot report and pins every file in the repository that this document names.

This replaces [pilot.md](pilot.md), whose single-stage protocol is retired. The retired runs in `results/pilot/` are not pooled with these.

Drafted by Claude as curator, 2026-12-08. Claude models are two of the four arms. Mitigations: a blind review by Codex (`gpt-6.2-sol`, not an arm), recorded under [Review](#review); rules that leave Claude no choice after results are visible; and the owner's sign-off.

## Design

Each arm runs each task twice, once per stage. The stages are independent: Stage 2 never sees a Stage 1 result.

| Stage | The agent gets | It submits | Scored by |
|---|---|---|---|
| 1, identification | the task's parent commit and its scope directories ([prompt](../harness/prompts/stage1_identification.md)) | up to 10 findings through `submit_findings` | the Stage 1 judge and the second look, against the defects known to be open in scope |
| 2, resolution | the parent commit and the task's frozen bug report, with no scope line ([prompt](../harness/prompts/stage2_resolution.md)) | a fix and a status through `submit_resolution` | the hidden tests and the regression tests ([grading/grade.py](../grading/grade.py)) |

The Stage 1 scopes were derived from the directories the later fix changed, so a Stage 1 result is identification with a directory hint. Prompt design and its reviews: [harness/prompts/README.md](../harness/prompts/README.md).

## What is frozen

| Item | Value |
|---|---|
| Arms | `ergo-1-0` (`us.amazon.ergo-1.0`), `sonnet-5-5` (`us.anthropic.claude-sonnet-5-5`), `opus-5-5` (`us.anthropic.claude-opus-5-5`), `kimi-k3-1` (`us.moonshotai.kimi-k3.1`), all at thinking `high`, as in [harness/arms.json](../harness/arms.json) |
| Harness | pi 1.8.0 ([sandbox/Dockerfile](../sandbox/Dockerfile)), the stage's prompt and only that stage's submission tool, extensions in [harness/pi-ext/](../harness/pi-ext/) |
| Limits per run ([harness/run.py](../harness/run.py), default values, no overrides) | 60 min wall-clock for the agent, timed from pi's start, after the sandbox is up. 200 tool calls: a calls-left note from 25 left, then only the submission tool for 3 more turns. $10 of model spend. The spend limits are reactive: they are checked as pi reports usage and stop the run after the fact, so a run, and the ledger total, can end above them. After an accepted submission the stage tool blocks further calls, and the runner stops pi if it is still running 30 s later. |
| Spend | $300 cap for all model spend, judge included; no run or judge call starts at or above $290 ([harness/ledger.py](../harness/ledger.py)). Reactive, as above. |
| Per-arm ceilings | both stages combined: $30 Ergo, $30 Sonnet, $60 Opus, $60 Kimi (owner, 2026-12-08). The launcher starts a run only if the arm's recorded spend plus the runs in flight and the new one, each counted at the arm's mean cost so far ($10 before any), does not exceed the ceiling; a run that cannot fit while none of the arm's runs is in flight is held. An arm's spend is the ledger total of every attempt it has in `results/batches/`, which holds only this pilot's batches; its mean cost is over those attempts. Kimi's first run, which goes alone, skips the projection. |
| Judging reserve | agent runs of both stages together stop at $185: a run starts only if all arms' spend plus the runs in flight and the new one, projected as above, stays within it. That keeps $25 (Estimated need) under the $290 start limit for Stage 1 judging, after the $78.12 spent before the pilot. A cell that cannot fit while no run is in flight is held as `budget reserve`. |
| Kimi | one Kimi run at a time (gate G5: its tokens-per-minute quota fits one run, [results/pilot/gates.md](../results/pilot/gates.md)). Its first scored run goes alone: the first Kimi attempt in `results/batches/` that completes, so a refusal or a run error does not use it up. If that run costs more than $8, every pending Kimi run, in this and later batches, is held. Release rule, mechanical: Kimi's remaining cells run in queue order for as long as the arm ceiling allows, and the cells that do not fit stay not run. The owner may instead stop Kimi entirely; nothing else. The owner decides before Stage 1 can end. Once the first run has completed, every Kimi run is projected at that run's cost, not the mean. |
| Tasks, batch 1 | the 14 rows of [catalogue/pilot.tsv](../catalogue/pilot.tsv) whose status starts with `curated` |
| Stage 2 reports | `catalogue/reports/<commit>.md`, each listed in [catalogue/reports/SHA256SUMS](../catalogue/reports/SHA256SUMS); the runner refuses any other |
| Stage 1 known defects | [catalogue/open_defects.tsv](../catalogue/open_defects.tsv), the task's rows whose status starts with `open` |
| Stage 1 judge | `us.openai.gpt-6.2-sol` on Bedrock, [grading/judge_stage1.py](../grading/judge_stage1.py), [prompt](../grading/judge_stage1_prompt.md) sha256 `ba660ec01861cbfed53805a15abfb95b53db2bf5fc83f6999752d354b38582b9`; see [Stage 1 labels](#stage-1-labels) |
| Sandbox images | one per task parent, `ergo-medplum:<parent12>`; image IDs below. Their full IDs are in [sandbox/image_ids.json](../sandbox/image_ids.json). The launcher refuses to start a batch whose images differ from it, and to resume one whose images differ from those recorded at its start; each run records its image ID in `run.json`. |
| Launch | `uv run harness/batch.py --stage identification --seed 20261210`, then `uv run harness/batch.py --stage resolution --seed 20261210`, 4 runs at a time, from a clean checkout of the pre-registration commit or a later commit that only adds results ([harness/batch.py](../harness/batch.py)) |

Image IDs (`docker image inspect -f '{{.Id}}'`, first 12 hex digits), measured 2026-12-08:

| Task | Parent | Image ID |
|---|---|---|
| b76465949 | f5e969dcaa45 | 657e942f058b |
| 72273c802 | 05e81b5b7938 | cfc249283da4 |
| baed14789 | 7c770a683644 | 27009b3b99f6 |
| a1d205f2d | 2a9ac9b05c1f | ee8d3c1cf8ed |
| fbec40d38 | 147d92cfd9a0 | 789759e505ad |
| 5edd2accf | cbae2bb40f6b | adc928db739d |
| 3cb2de212 | fbec40d38bbb | f5630fff3ece |
| fce7a9045 | bcf75f76d88b | 44a4ce7b5c3a |
| 105c3f03d | fce7a9045ce7 | 2625379dbce9 |
| d9f8721a9 | 7ed2e2d589d3 | d27d4e2a4ba9 |
| e74669dbc | 77ef9d16867a | f16ca09bac7f |
| 92672d598 | c81f355f4ef1 | 333a1ca1847c |
| 2a9ac9b05 | 86d56463f840 | a36601c2306e |
| 27ba00c48 | 564ed95b4c13 | 08c05b04519c |

## Tasks and batches

- **Batch 1** is the 14 curated tasks. [catalogue/pilot.tsv](../catalogue/pilot.tsv) records every drawn task, its curation status and the reason for each exclusion; the draw is [catalogue/pilot_draft.tsv](../catalogue/pilot_draft.tsv), seed 20261205. By provenance (column `provenance`), 6 tasks are Claude-assisted fixes (C) and 8 are not (H).
- **The pilot's results are batch 1 only.** A later batch needs its own pre-registration before any of its runs, and its results are reported apart from batch 1, never pooled into the pilot's estimates.
- **Cutoffs.** Every task's fix is dated after 2026-10-23 (gate G4). For the Claude arms and Ergo that is after the published cutoff; Kimi publishes none, so its release date, 2026-10-23, stands in for it.
- **No edits after runs.** A task's hidden tests, report and known-defect rows do not change after any arm has run it.

## Run order

1. The Stage 1 batch queues all 56 (task, arm) cells in the seeded order; the launcher dispatches them in queue order, skipping a cell that must wait (Kimi in flight, or an arm ceiling until its runs in flight report) and holding one that cannot fit. Fewer than 56 runs can result; every cell's final state is reported.
2. The Stage 1 batch has ended when no cell is pending, running or awaiting its retry, and the owner has decided any Kimi guard hold. A stop for credentials or the spend limit is not an end: the batch is resumed. The Stage 2 batch starts once the Stage 1 batch has ended and the Stage 2 gate below has passed; Stage 1 judging can run alongside it.
3. One scored run per arm, task and stage. The rehearsal runs on e74669dbc (Sonnet and Ergo, one run of each stage each; [results/stage1/REHEARSAL.md](../results/stage1/REHEARSAL.md), [results/stage2/REHEARSAL.md](../results/stage2/REHEARSAL.md)) are not scored.
4. A run error repeats once and is reported separately. A run error is a runner exit with an error, a run with no run id or no `metrics.json`, or a grade of `run_error` (the patch did not apply, or the tests produced no report), for which the grading repeats. A run that hits a limit, submits nothing, or ends on a provider error is scored as it stands.
5. A run refused before it starts, for expired credentials or the spend limit, is not a run; it goes back to the queue.
6. A run held by an arm ceiling or the Kimi guard is reported as not run, never as a failure. A ceiling hold stays for this pilot; the owner may raise a ceiling only by an amendment, and the readout then reports results with and without the cells run after it.

| Run state | Action | Scored as |
|---|---|---|
| Accepted submission | none | its findings (Stage 1) or the grade of its patch (Stage 2) |
| No accepted submission, or an accepted empty one | none | Stage 1: no findings, target not found. Stage 2: the patch the runner extracted is graded all the same; status is missing |
| Limit hit, provider error, refusal by the model | none | as it stands |
| Runner error, no run id, no `metrics.json` | repeat once | the repeat; if it errors too, the cell is a run error: listed, outside every rate |
| Grade `run_error` | grade again once | the second grade; if it errors too, the cell is a run error |
| Refused before start (credentials, spend limit) | back to the queue | not a run |
| Found running when the launcher restarts, `metrics.json` present | none | as a completed run |
| Held | waits as in item 6 | not run |

**Stage 2 gate.** Before the Stage 2 batch, each of these is done by a model outside the arms' families and recorded in the repository:

- a blind review of the `grade.py` changes in cbdd98c, with synthetic cases;
- the alternative-fix check: for each task, an independent fix written from the frozen report is graded, to catch hidden tests that reject a valid fix; and a partial fix where one is apparent, to catch tests that accept it;
- a review of the rendered Stage 2 prompts and reports by a model that has not seen any run outcome.

The record goes in `results/stage2/GATE.md`; the owner signs off a pass there. A task that fails a check is dropped from Stage 2 for every arm before any Stage 2 run. A Stage 2 artifact (report, hidden tests, grader) changes only on a gate finding by the outside reviewer, through an amendment, before any Stage 2 run; Claude cannot propose such a change. This is the one exception to "No edits after runs", and it covers Stage 2 artifacts only.

## Stage 1 labels

**The judge** makes one call per finding. The call shows the review scope, the known defects in a neutral order (by fix date, then commit), each by its fix commit's subject and its in-scope diff (up to 250 lines; other source files it changes are named), and the finding, with the file it cites at the parent commit: whole up to 3,000 lines, otherwise windows of 150 lines before and 300 after the cited line. It does not see model names or run metadata. Labels: `known_defect` (with the matched defect), `other_real_defect`, `false_positive`, `unclear`. An invalid reply is retried once with the error; a second invalid reply is `unparsed`. The judge runs once the Stage 1 batch has ended, run by run in queue order, findings in submission order. A provider error is not a label: the judge saves each finding's label as it goes, and is rerun until every finding has a reply. Only a reply that is invalid twice is `unparsed`. A run the judge cannot finish (for example, at the spend limit) is reported as not judged and is outside every Stage 1 rate.

**The second look** takes every `other_real_defect`, `unclear` and `unparsed` label, and a 20% sample of the `known_defect` and `false_positive` labels. The sample is drawn once, after the whole batch is judged: those labels, pooled over all Stage 1 runs and sorted by run id then finding number, sampled with Python's `random.Random(20261210).sample`, k = floor(0.2 × n + 0.5). Nobody chooses which labels get a second look.

Each goes to a fresh Codex decider (`gpt-6.2-sol`, high reasoning, read-only), the same model family as the judge. Its packet holds the judge's instructions and the task's known defects as the judge saw them, the finding, and the scope directories at the parent commit. It names no model or run, and it leaves out the judge's label and which known defect is the task's own. An invalid reply is retried once; if it is still invalid, the judge's label stands and is counted as undecided. The decider's label is final for the adjudicated set.

Both sets are reported, with their agreement: the same label, and for `known_defect` the same matched defect, over the second looks the decider decided; undecided ones are counted apart. The adjudicated set is primary.

## Analysis

**Primary endpoints**, one binary outcome per task and arm:

- Stage 2 fixed: the grade is `fixed`. `fixed_with_regression` counts as not fixed here and is reported next to it.
- Stage 1 target found: the task's own defect has a `known_defect` match.

**Secondary endpoints:**

- Stage 1 recall: per task, known defects matched over known defects open in scope; averaged over tasks with equal weight.
- Stage 1 precision, pooled over all of an arm's findings: findings labelled `known_defect` or `other_real_defect` over findings labelled `known_defect`, `other_real_defect` or `false_positive`. `unclear` and `unparsed` counts are reported next to it. A finding matching a known defect that an earlier finding in the same run already matched counts as real and is also counted as a duplicate; a sensitivity drops duplicates. Duplicates among `other_real_defect` findings are not resolved.
- Stage 2 status agreement: submitted `fixed` against a grade of `fixed` or `fixed_with_regression`, submitted `not_fixed` against `not_fixed`; `unclear` and a missing status are counted apart.
- Cost. Cost is estimated: the tokens pi reports, priced from [harness/pricing.json](../harness/pricing.json), as the ledger records them; it is not the AWS bill. As-if-uncached cost reprices every input-side token (input, cache read, cache write) at the input rate. Cache-read share is cache-read tokens over all input-side tokens. Per-run figures use the scored attempt; an arm's totals add every attempt, repeats included; judge and decider costs are reported apart. Cost per fixed defect divides the arm's Stage 2 total by its count of `fixed` tasks; cost per target found divides its Stage 1 total by its count of tasks with the target found. Wall-clock time per run, and per fixed defect; tokens (input, output, cache read, cache write); tool calls; limit hits (`limit_hit`, the first limit a run reached), blocked calls, provider retries (pi's retry count), run errors and runs without a submission, with stop reasons.
- Home-field delta: (mean of the two Claude arms' rate minus Ergo's rate on the C tasks) minus (the same on the H tasks), for both primary endpoints; the same with Kimi in place of Ergo.

**Methods.**

- A task counts as completed by an arm when its cell has a scored run (not held, not a run error) and, in Stage 1, the run has been judged. Every per-arm figure, primary or secondary (rates, recall, precision, cost ratios), is over the tasks every arm completed in that stage; each arm's rate over all its completed tasks and the full table of the 56 scheduled cells per stage, with their state, are reported next to them.
- Pairwise comparisons use the tasks both arms completed.
- 95% intervals: paired bootstrap over tasks, 10,000 resamples with NumPy's `default_rng(20261210)`, the 2.5th and 97.5th percentiles with linear interpolation, for each rate and each pairwise difference. The home-field delta and the sensitivity use the same task set as the primary table.
- Each pair of arms (6 pairs), on each primary endpoint: exact two-sided McNemar test on the discordant tasks. No multiplicity correction; every p-value is reported as exploratory.
- A rate with a zero denominator is reported as not available.
- Sensitivity: every primary result is also reported without e74669dbc, the rehearsal task.
- With 14 tasks a rate near 50% has a 95% half-width of about ±26 points (Estimated, normal approximation), so the pilot is directional. The decision rule applies to the full run only, through its own pre-registration; its candidate endpoint is Stage 2 fixed.
- If more than 20% of an arm's scored runs in a stage have `limit_hit` set to the wall-clock or tool-call limit, both limits rise for the full run.

The analysis script is written before the readout and implements exactly these definitions.

## Changes from the plan

| Plan item | Here |
|---|---|
| Human review of every "other real issue" and 20% of the rest | Replaced by the second look; there is no human reviewer |
| Time per fixed defect excluding throttling waits | Kept, as raw wall-clock with provider retries counted; throttling waits are not logged apart |
| Refusals counted | Not detected apart; runs without a submission are listed with their stop reason |
| The sweep | Not part of this pre-registration |
| Findings judged as target, other real issue or false positive | Four labels plus `unparsed`, as above |
| Disclosure to Medplum | Unchanged: batched and private, after the pilot |

## Known limitations

These are disclosed in the readout:

- The Stage 1 scope is a directory hint.
- Claude, an arm's family, curated the hidden tests, wrote both prompts and the call-limit texts (owner's waivers), changed `grade.py` in cbdd98c, and directed the judge's code changes. Codex reviewed the prompts and wrote the judge changes.
- The 14 tasks were run by every arm in the retired single-stage pilot, and Claude saw those outcomes while curating.
- The judge and the decider are the same model family. The judge's rubric was not calibrated on synthetic cases, and it asks more of a novel finding (evidence of the failure and its effect) than of a match to a known defect. The judge sees only the cited file, so a finding whose evidence spans two files tends to be `unclear`; the second look sees the whole scope.
- The path past the 200-call limit has run only on a toy task.
- Serving differs by arm: the Claude arms use explicit cache points and Ergo and Kimi implicit caching, and Kimi is Bedrock's Highspeed variant, so cost and time reflect the service as well as the model.
- The final rendered Stage 1 prompt, including the late-added `other` category, and the call-limit texts have had no review by a model blind to run outcomes.
- The sandbox's Postgres and Redis images are pinned by tag, not digest.
- Ergo's reasoning comes back encrypted and is stored unread; tool calls show what it did, not why.

## Review

Codex (`gpt-6.2-sol`, high reasoning, read-only, not shown run outcomes) reviewed the first draft on 2026-12-08 and raised 14 items ([round 1](reviews/two-stage-pilot-codex-round1.md), [round 2](reviews/two-stage-pilot-codex-round2.md)). This version applies the owner's four decisions on them: a fixed second-look rule instead of curator contests, later batches outside the pilot's estimates, the Stage 2 gate, and the analysis formulas above. It also corrects the descriptions of the limits, the judge, gate G4 and the grader outcomes, and adds Kimi's one-at-a-time rule and the launcher's clean-checkout check. A second Codex round on 2026-12-08 found the C/H split wrong and asked for mechanical rules where the draft left judgment: dispatch and batch end, the Kimi release, the second-look draw, scoring eligibility, cost formulas and the Stage 2 gate. This version adds them. Its other items are listed under Known limitations. A third round found four gaps between the rules and the code: no reserve for judging, a Kimi release the launcher did not implement, judge labels lost on a provider error, and images not checked on resume. This version closes them in the code and the text, names cost as estimated, and fixes the agreement denominator and the analysis cohorts ([round 3](reviews/two-stage-pilot-codex-round3.md)). Codex noted that its memory of earlier sessions surfaced outcome summaries, so neither round was fully blind.

## Owner sign-off

Pending. The owner signs off by approving this commit and giving the go for the Stage 1 batch.

## Amendments

### 2026-12-09: Bedrock calls go through tagged inference profiles

From 2026-12-09, every contestant run and judge call (every Bedrock call in the repository) goes through the model's tagged Bedrock application inference profile ([harness/inference_profiles.json](../harness/inference_profiles.json)) instead of the `us.*` model id. Reason: company policy requires the `project` and PRM (`aws-apn-id`) tags on all AWS spend, and Bedrock calls carry tags only through such a profile. Each profile is a copy of the model's `us.*` system profile, so the model, its request and its price are unchanged; only `modelId` in the request differs. Pricing, the spend gate and the ledger keep the model id.

Runs before the switch used the model id directly: the Stage 1 batches of Ergo, Sonnet and Opus and their judging. Runs after it use the profiles: Kimi's Stage 1, all of Stage 2 and later judging. The readout names the routing per batch. Checks: [results/smoke/tagged_profiles.md](../results/smoke/tagged_profiles.md).

### 2026-12-09: spend limits raised for Stage 2

After Stage 1 ended for all four arms and before any Stage 2 run, the owner raised the spend limits so that Stage 2 can run for every arm. Reason: Stage 1 used $166.90 of the $185 agent budget, leaving $18.10 for Stage 2, and Opus's Stage 1 spend ($65.48) was already over its $60 ceiling, so every Opus Stage 2 cell would have been held.

| Limit | Was | Now |
|---|---|---|
| Arm ceilings, both stages combined | $30 Ergo, $30 Sonnet, $60 Opus, $60 Kimi | $51 Ergo, $60 Sonnet, $150 Opus, $109 Kimi |
| Agent budget, both stages ("Judging reserve") | $185 | $370 |
| Start limit / cap ("Spend") | $290 / $300 | $465 / $475 |

How the new values were set (Estimated): each ceiling is the arm's Stage 1 spend, plus Stage 2 at up to the arm's Stage 1 cost, plus the launcher's in-flight projection (up to four runs at the arm's mean cost; one Kimi run at its first run's cost). The only Stage 2 measurements, two rehearsal runs on e74669dbc, cost 0.17× (Ergo) and 0.05× (Sonnet) of the same task in Stage 1, so these ceilings are expected to leave most of the room unspent. The agent budget is the sum of the ceilings. The start limit is that budget plus the $78.12 spent before the pilot and about $17 for judging, and the cap stays $10 above it. The rules themselves (projection, holds, the $10 per-run limit, the Kimi rules) are unchanged; only the amounts change. Code: [harness/batch.py](../harness/batch.py) (`ARM_CEILING_USD`, `AGENT_BUDGET_USD`) and [harness/ledger.py](../harness/ledger.py) (`CAP_USD`, `START_LIMIT_USD`).

No Stage 1 cell was held by a limit, so this changes no Stage 1 result. Opus's Stage 1 already exceeded its old ceiling under the reactive rule (results/stage1/BATCHES.md). Under "Run order" item 6, the readout reports Stage 2 results with and without the cells that could only run because of this raise, judged against the old limits.

### 2026-12-09: Stage 2 artifacts amended after the gate (amendment 1)

The Stage 2 gate ([results/stage2/GATE.md](../results/stage2/GATE.md)) failed all 14 tasks on outside-reviewer findings: grader defects that could affect every task, hidden tests too loose on 9 tasks and too strict on 1, and blocking prompt problems on 6. Before any Stage 2 run, the owner chose to amend rather than drop. Under an owner waiver for this amendment only, Codex wrote every change to the grader, hidden tests and reports; Claude ran the sessions and the grader and recorded results. Method, changes and results: [results/stage2/AMENDMENT1.md](../results/stage2/AMENDMENT1.md).

Changes to this pre-registration:
- **Grader.** `grading/grade.py` is replaced by the amended grader (grader v2). Its baselines carry `results_version: 2`, and it refuses older ones.
- **Validation instead of a re-gate.** A task enters Stage 2 only after these measured checks: the empty patch fails; the reference fix passes twice; the gate's partial fix, where it exposed a gap, fails; and two fresh fixes written from the amended report alone pass. The planned second gate round was not run.
- **No task is dropped.** This replaces "a failing task is dropped for every arm" for Stage 2. A task that fails a check gets one targeted repair by Codex and is checked again. A task that cannot be repaired runs with a flag naming what its tests miss (105c3f03d: the concurrent-request part of its defect). The readout reports Stage 2 on all 14 tasks and again without flagged tasks.
- **Batches.** Stage 2 runs in batches. Each batch holds only tasks whose tests and reports are frozen and checked before its first run. 11 tasks passed every check on 2026-12-09 and form the first batch; 72273c802 and d9f8721a9 run after their repairs pass, and 105c3f03d runs flagged.
- **Fresh fixes from a contestant family.** Ten of the fresh fixes were written by blind Opus 5.5 subagents after Codex hit its usage limit. The proposed mitigation (one Codex fresh fix per affected task) is in AMENDMENT1.md.
- **Prompt template unchanged.** The shared Stage 2 prompt template is not changed, so every batch gets the same instructions.

### 2026-12-10: Stage 2 stops at 11 tasks; Stage 1 grows to 30 tasks (amendment 2)

**Signed off by the owner on 2026-12-10, before any batch 2 run.** Drafted by Claude as curator. Claude models are two of the arms; mitigations: every choice below is either the owner's or mechanical (a seed and fixed screening rules), and a separate Codex session audits the draw and the screening without seeing any score. Owner decisions of 2026-12-10, after the pilot's Stage 1 results and Stage 2 batch 1 results were seen.

**Stage 2 stops at the 11 tasks of batch 1.** Every arm fixed 10 or 11 of them (Measured, `results/stage2/BATCHES.md`). The 3 tasks left out, and why:

- 72273c802: needs a `superseded_tests` repair (AMENDMENT1.md);
- d9f8721a9: needs its report clarified, then two new fresh fixes graded;
- 105c3f03d: no reliable test for the race its report describes; it would have run flagged.

This replaces amendment 1's "Batches" item and its "The readout reports Stage 2 on all 14 tasks". The readout reports Stage 2 on the 11 tasks as what they are: the tasks that passed amendment 1's validation, with the decision to stop made after the ceiling result was seen.

**Stage 1 grows from 14 to 30 tasks: batch 2, 16 tasks.** Reason: Stage 1 is where the arms differ, and 14 tasks leave each arm's target-found count at 1 to 3, so luck dominates. The prereg's "Tasks and batches" rule holds: batch 2 has this pre-registration before any of its runs, and its results are reported apart from batch 1, as below.

- **Pool.** Every security fix in `catalogue/candidates.tsv` (category AC, AUTH, INT or MIN) dated after 2026-10-23 (gate G4), less the 14 pilot tasks: 24 fixes. Sorted by commit: 17c1d456a, 1be16d64d, 1f2c185cb, 1f99ee4ff, 237232ce2, 30c7ec7e6, 417a655b6, 52da387a5, 537c18020, 56466f7bb, 57d890f49, 60ef14526, 660bfb63f, 7537a1439, 7842000d0, 828831aec, 84d99a3fe, 8e57e7b6e, a32383a92, ad123ee31, c7b99a377, cb2d746e2, d3277237c, e2ba31603. They are the 5 tasks excluded from the pilot for Stage 2 reasons only, its 2 reserves, and the 17 fixes never drawn.
- **Draw** ([catalogue/select_batch2.py](../catalogue/select_batch2.py)). The sorted pool is shuffled once with `random.Random("20261210:stage1-batch2")`, a seed set in the owner's plan before the draw ran (Measured from the local session transcripts: the seed first appears at 09:47 UTC on 2026-12-10, in the conversation that wrote the plan, and no batch 2 ordering was computed before the draw script ran at 10:21 UTC; these records are local, not independently timestamped), and tasks are taken in that order. A task is replaced by the next only for a mechanical failure: its own defect is not open at its parent inside its scope (`open_defects.status`), or its agent image, seeded database image or baseline fails to build. A build failure is recorded, with its error, in `catalogue/batch2_replacements.tsv`, and the draw is rerun. All 16 drawn tasks run, whatever their results.
- **Result** ([catalogue/batch2.tsv](../catalogue/batch2.tsv), run 2026-12-10, before this amendment was committed): the first 16 in draw order passed the defect screen, so none was replaced. 57d890f49, 52da387a5, 17c1d456a, 537c18020, 1be16d64d, a32383a92, 237232ce2, 417a655b6, e2ba31603, 7842000d0, 1f2c185cb, c7b99a377, 8e57e7b6e, ad123ee31, 84d99a3fe, 60ef14526. By provenance: 5 H, 11 C. Five tasks have all of `packages/server/src` as their scope (537c18020, 417a655b6, 7842000d0, 8e57e7b6e, ad123ee31), so they are larger and likely harder and costlier. The build screen: all 16 agent images, seeded database images and baselines built, and each baseline matched its parent blob for blob except the files the snapshot strips by design; image IDs below. A Codex audit reproduced the pool, the shuffle, the screen, the scopes and the image pins ([results/stage1/BATCH2_DRAW_AUDIT.md](../results/stage1/BATCH2_DRAW_AUDIT.md)).
- **Same rules as batch 1.** The same Stage 1 prompt, tools, limits, judge and judge prompt, Kimi rules, and launcher. The scope rule is implemented in [catalogue/scope.py](../catalogue/scope.py), which reproduces all 21 scopes in `pilot.tsv`. The known-defect rule is unchanged: [catalogue/open_defects.py](../catalogue/open_defects.py) over `candidates.tsv` at its pinned head. It now reads both task files; the pilot's rows are byte-identical (the regenerated `open_defects.tsv` only adds rows), and each new task's own fix is `open*`. Bugs Medplum fixed after that head are not added to the known defects; they are credited through the extra-finds count below. This keeps the 30 tasks comparable.
- **Judge input** (Measured 2026-12-10, before any batch 2 run). The judge prompt shows each known defect's diff inside the scope up to 250 lines (`MAX_DIFF_LINES`). Three batch 2 tasks' own fixes are longer, so the judge sees them cut: 7842000d0 (282 lines), ad123ee31 (955) and 60ef14526 (267). No pilot task's own fix was cut. The rule stays, so both batches are judged alike; the second sensitivity analysis below drops these 3 tasks, and the second look checks their labels like any other. Batch 2's longest judge prompt, before the finding (8e57e7b6e, 20 known defects, 78,921 characters), is shorter than the pilot's (2a9ac9b05, 23 known defects, 95,544 characters).
- **Run order.** One Stage 1 batch per arm, `uv run harness/batch.py --stage identification --seed 20261210 --arms <arm> --tasks <the 16>`, each started on the owner's go, with a health check between batches. Each arm's runs are judged right after its batch, so judging spend is in the ledger before the next arm starts. The prereg's run-state table applies to every cell.
- **Audit.** A separate Codex session, shown no scores, checks the pool, the draw, the screening and the scopes against this text before the first batch 2 run. Its report goes in `results/stage1/BATCH2_DRAW_AUDIT.md`. Its check 7 (opportunity to steer the draw) is "cannot tell": this amendment records the seed rule and the draw's result together, so nothing independent shows the seed was fixed first. Listed as a limitation.

**Analysis: three views, the same metrics in each.**

1. Batch 1 (the pilot's 14 tasks), as pre-registered.
2. Batch 2 alone (16 tasks): the clean check, pre-registered here before any of its runs.
3. Both batches (30 tasks): the headline for the post, labeled exploratory, because the decision to grow came after the 14-task results were seen.

Each view reports discordant pairs, scope size per task (source files in scope), batch and provenance. A sensitivity analysis drops the 4 batch 2 tasks whose target a pilot run already reported (57d890f49, 52da387a5, 7842000d0, 84d99a3fe). The runs share no memory, so this is not leakage; but those tasks are not independent of the pilot. A second sensitivity analysis drops the 3 batch 2 tasks whose own fix the judge sees cut (7842000d0, ad123ee31, 60ef14526; see "Judge input"). Listed as a limitation: several tasks are related snapshots. a32383a92's parent is the fix of pilot task b76465949, 8e57e7b6e's parent is pilot task a1d205f2d's fix, 60ef14526's parent is batch 2 task c7b99a377's fix, and many tasks share files.

**Second look.** Batch 2's labels get the same second look as batch 1's: every `other_real_defect`, `unclear` and `unparsed` label, and a 20% sample of the `known_defect` and `false_positive` labels, drawn once after batch 2 is fully judged, over batch 2's labels alone, by the same rule and seed (`random.Random(20261210).sample`, sorted by run id then finding number).

**Secondary endpoint: extra finds.** Per arm, the distinct issues its findings report, and how many of them Medplum fixed later, extra and known counted apart, by the method in [results/stage1/EXTRA_FINDS_METHOD.md](../results/stage1/EXTRA_FINDS_METHOD.md), frozen 2026-12-10 before any decider call. Batch 1 is scored retrospectively and batch 2 prospectively; the report says which is which.

**Spend limits** (set by the owner on 2026-12-10, before any batch 2 run).

| Limit | Was | Now |
|---|---|---|
| Cap / start limit ([harness/ledger.py](../harness/ledger.py)) | $475 / $465 | $550 / $530 |
| Agent budget, all arms and stages (`AGENT_BUDGET_USD`) | $370 | $412 |
| Arm ceilings (`ARM_CEILING_USD`) | $51 Ergo, $60 Sonnet, $150 Opus, $109 Kimi | $57 Ergo, $62 Sonnet, $158 Opus, $135 Kimi |

How they were set (Estimated): the start limit is $20 under the cap, which absorbs runs already in flight, because starts check recorded spend only. The agent budget is the start limit less the $78.12 spent before the pilot and about $40 for all judging. Each arm's ceiling is its recorded spend so far (Measured: $27.75 Ergo, $27.49 Sonnet, $70.66 Opus, $62.88 Kimi) plus 16 tasks at its batch 1 Stage 1 cost per task ($25.20, $29.57, $74.83, $61.14), plus the same 17% margin for each arm, which makes the four sum to the agent budget. The launcher projects Kimi runs at its first run's $1.55 while its Stage 1 mean was $3.82, so Kimi can run past its projection; its margin covers that. Under "Run order" item 6, the readout reports any result that could only run because of a raise.

**Sonnet's ceiling raised during batch 2 (2026-12-10, owner).** Sonnet's first 8 batch 2 runs cost $27.35, $3.42 a run against the $1.85 of batch 1 that the ceilings were set from (Measured); Ergo, which the 200-call limit binds, rose only from $1.54 to $1.72. At $54.83 of its $62 ceiling Sonnet could not finish, so the owner raised its ceiling to $92 after seeing those 8 runs' costs and before they were judged. The batch had also stopped there when the AWS login expired; the remaining 8 tasks run as a second Sonnet batch with the same seed. Under "Run order" item 6, the readout reports the Sonnet cells that could only run because of this raise.

**Cap and Opus and Kimi ceilings raised during batch 2 (2026-12-10 16:11 UTC, owner).** Sonnet's batch 2 cost showed that the batch 1 rates the limits were set from are too low for the batch 2 tasks, so the owner raised the cap and start limit from $550 / $530 to $650 / $630, the agent budget from $412 to $512, Opus's ceiling from $158 to $215 and Kimi's from $135 to $148, to let all four arms finish the 16 tasks. Estimated need: about $140 for Opus if it scales as Sonnet did, $80 to $100 for Kimi. The raise was made before any Opus or Kimi batch 2 run, after Ergo's batch 2 was judged (3 of 16 targets) and after Sonnet's first 8 runs were judged (1 of 8); the owner had those results when deciding. Without the raise Opus would have been held at about 10 of 16 tasks. The readout reports this.

**Cap and Opus's ceiling raised for the reruns (2026-12-10 about 21:28 UTC, owner).** To rerun Opus's 7 budget-stopped runs (amendment 3), the owner raised the cap and start limit from $650 / $630 to $700 / $680, the agent budget from $512 to $552 and Opus's ceiling from $215 to $255. Estimated need: up to $70 for the 7 reruns and about $3 for judging them. The raise was made with every arm's 30 Stage 1 tasks judged, Opus's first runs included (ledger $573.73, Opus's arm spend $178.98 before the reruns). The owner gave the instruction in chat and Claude applied the prepared change; earlier raises were applied by the owner. The readout reports this.

**Image IDs** (`docker image inspect -f '{{.Id}}'`, first 12 hex digits), measured 2026-12-10, in draw order. All 16 built; 7842000d0 and 1f2c185cb reuse images built on 2026-12-08, after the last change to the sandbox scripts. They are pinned in [sandbox/image_ids.json](../sandbox/image_ids.json) with the same launcher check as batch 1.

| Task | Parent | Image ID |
|---|---|---|
| 57d890f49 | 4e87381f5fe9 | f8edb4f1e43b |
| 52da387a5 | 013c0d12bb1e | 3b6295a3de60 |
| 17c1d456a | 54295a43473d | f7329f5a595e |
| 537c18020 | 4e75ed351f7b | fe21ce194a19 |
| 1be16d64d | 421ac4984d3a | 8d6c78d37967 |
| a32383a92 | b76465949666 | 3fdc78660173 |
| 237232ce2 | 0e944f671843 | 14718e8109ac |
| 417a655b6 | a8d70aa5e644 | fdc5868fa8e7 |
| e2ba31603 | ade69bd754f2 | eb5e0e588f8f |
| 7842000d0 | 14ad9501016d | 5f1f36860002 |
| 1f2c185cb | d0763787793b | 0497bad2c067 |
| c7b99a377 | 8d79e991f9ac | 41f470464795 |
| 8e57e7b6e | a1d205f2d989 | 5e543dcca165 |
| ad123ee31 | 1a0bfdd6b406 | 9d9380d212a1 |
| 84d99a3fe | 3a0ed1628ac9 | 9807466355db |
| 60ef14526 | c7b99a3777e7 | fad42c2563d3 |

### 2026-12-10: a spend note before the run spend limit (amendment 3)

**What changed.** From $8 of a run's $10 spend limit, each tool result carries a note with the dollars left, the way the tool-call note is delivered. The runner writes the amount to a file in the agent container after every model call ([harness/run.py](../harness/run.py), `RUN_SPEND_WARN_USD`), and [harness/pi-ext/call_budget.ts](../harness/pi-ext/call_budget.ts) appends it. The note reads: "[Spend budget] About $1.87 of this run's $10.00 spend limit is left. When it is used up the run stops at once, and a report not yet submitted through submit_findings is lost." Nothing changes before $8, no call is blocked for spend, and the $10 stop is unchanged. The write takes a moment, so a note can show the amount one tool call late. Each run records `spend_warned_at_usd`, `spend_notes` and `spend_note_write_errors`.

**Why.** The tool-call limit warns the agent and keeps the submission tool open; the spend limit stopped the run with no warning, and the agent cannot see its cost. In Opus's batch 2 (`s1-20261210t164049`), 6 of 16 runs were stopped at $10 with nothing submitted (Measured), after 131 to 150 tool calls; one Opus run in batch 1 ended the same way (5edd2accf). No run of another arm has reached the limit.

**When, and with what in hand.** The owner decided this on 2026-12-10 at about 17:35 UTC, after Ergo's and Sonnet's batch 2 runs were judged and while Opus's batch 2 was running, having seen its budget-stopped runs but no judged Opus result. No Kimi batch 2 run had started. This is a change to the frozen harness made after seeing outcomes; the readout says so.

**Which runs had the note.** Every run started after this amendment's commit. All runs before it had none: batch 1 for all four arms, batch 2 for Ergo, Sonnet and Opus, and all of Stage 2. Two of those earlier runs passed $8 and still submitted: Sonnet on 417a655b6 ($8.20) and Kimi on 72273c802 ($8.55). No Ergo run has cost more than $2.36, and no Sonnet run more than $8.20, so their results would be the same but for that one Sonnet run seeing a few notes.

**Bias note.** Claude wrote the note's wording and the code, and two arms are Claude models, one of which is the arm this change helps most. The wording states the amount left and what happens at the limit, mirrors the tool-call note, and gives no instruction. The owner read and approved it before any run used it. Codex did not review it.

**Checks** (Measured 2026-12-10). Offline, with a fake agent: no note while the file is empty or holds no amount, a note once it holds one, none on the submission tool, both notes together near the tool-call limit, and the tool-call note's text unchanged. Live: a toy run on Kimi with the warning amount at zero (`results/smoke/toy-s1-kimi-k3-1-20261210t174121`) delivered one note on its one tool call before submitting, with no write error; a first toy run with the amount at one cent delivered none, because its only tool call ended before the amount was written.

**Reruns of budget-stopped runs (decided by the owner, 2026-12-10 about 21:20 UTC).** Decided with every arm's 30 Stage 1 tasks run and judged, Opus's first runs included, and after Kimi's batch 2 showed 5 of 5 runs that crossed $8 submitting a report. The rule favours a Claude model and Claude wrote it; the owner approved it and Codex did not review it. The reruns start with two cells as a check; if a rerun is again stopped by the run spend limit, launching stops and the owner decides what to do. A Stage 1 run that the run spend limit stopped before any accepted submission is run again once with the note. The rerun is the cell's scored run; the first run and its cost are reported next to it. The rule applies to every arm and both batches; it covers 7 Opus cells today (5edd2accf in batch 1; 1be16d64d, ad123ee31, 8e57e7b6e, 60ef14526, 417a655b6 and 537c18020 in batch 2) and no other arm's. A run that ends on a provider error is still scored as it stands, as "Run order" item 4 says: Opus's c7b99a377 and 7842000d0 ended on Bedrock 503 errors after three retries, at $9.47 and $8.54, and are not rerun.

### 2026-12-11: reruns of the two provider-error runs (amendment 4)

**What changes.** A Stage 1 run that ended on a provider error before any accepted submission is run again once, with the spend note. The rerun is the cell's scored run; the first run and its cost are reported next to it. The rule applies to every arm and both batches. It covers two Opus cells today, c7b99a377 ($9.47) and 7842000d0 ($8.54) in batch 2, and no other arm's: Bedrock answered 503 ServiceUnavailable to both from 17:42 UTC on 2026-12-10 and pi gave up after three retries. This replaces, for Stage 1, the rule that a run ending on a provider error is scored as it stands (analysis rule 4 and its table), and amendment 3's sentence that these two runs are not rerun. If a rerun again ends without a report, it is scored as it stands and is not run a third time.

**Why.** The two runs are the only cells of the 120 without a report, and the cause was the service, not the model. Both had passed $8 with no spend note, as had the six batch 2 runs the run spend limit stopped, which amendment 3 reran.

**When and who (2026-12-11 about 09:20 UTC, owner).** Decided with every arm's 30 Stage 1 tasks run and judged, amendment 3's reruns scored, and the extra-finds report written and committed. The owner raised the rerun in chat, was given the cost (about $17, Estimated), the rule it changes and that it favours a Claude model, and then ran the AWS login asked of them as the condition for going ahead. No limit is raised: the launcher's start check holds Opus to its $255 ceiling ($236.77 spent).

**Bias note.** This is a second change made after seeing results, it favours a Claude model, and Claude wrote it. The owner decided it; Codex did not review it. The post reports both first runs, their cost and this amendment.

**Effect on other results.** The extra-finds report of 2026-12-11 does not include these reruns' findings. Whether they are added to it is decided after the reruns are judged, and the report says which.
