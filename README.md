# Ergo bug hunt

Code, plan and per-run records behind Loka's post [We tested Amazon's Ergo](https://techblog.loka.com/ergo-bug-hunt/). Four models (Amazon Ergo, Kimi K3.1, Claude Sonnet 5.5 and Claude Opus 5.5) looked for 30 real security bugs in [Medplum](https://github.com/medplum/medplum), an open-source healthcare platform, and then tried to fix 11 of them from a written bug report.

Each bug is one that Medplum's engineers had already found and fixed. We checked out the code from just before each fix, so the bug was still there, and gave the model the folders to review. It ran in the [pi](https://www.npmjs.com/package/@earendil-works/pi-coding-agent) coding agent on Amazon Bedrock, inside a sandbox with no internet access apart from Bedrock.

## What's here

| Path | What it holds |
|---|---|
| `prereg/` | The plan we registered before the first run (`pilot.md`, then `two-stage-pilot.md`) and the one amendment made during Stage 2 (`amendment-1.md`) |
| `harness/` | The runner, spend ledger, model settings, prices, pi extensions and the two prompts the models received |
| `sandbox/` | The Medplum snapshot image, the compose stack and the proxy that blocks everything except Bedrock |
| `grading/` | The Stage 2 grader, the Stage 1 judge and its prompt, and the scripts that wrote and checked the Stage 2 bug reports |
| `catalogue/` | How the 30 bugs were chosen, and the 11 Stage 2 bug reports |
| `results/tasks.tsv` | The 30 bugs: Medplum's fix commit, the snapshot we tested, the folders under review and whether the bug was in Stage 2 |
| `results/find_runs.tsv` | One row per Stage 1 run (120): cost, time, tool calls, output tokens and how its findings were labelled |
| `results/fix_runs.tsv` | One row per Stage 2 run (44): cost, time, tool calls, output tokens and the grade |
| `results/stage1/<run>/` | Each Stage 1 run's metrics |
| `results/stage2/<run>/` | Each Stage 2 run's metrics and grade |
| `results/data.json` | The data behind the post's figures; `post/build_data.py` built it from our private run records |

## How the plan was registered

The plan was written and committed in our private working repository before any scored run: `prereg/pilot.md` in commit `02b37bb` on 7 December 2026, and `prereg/two-stage-pilot.md` in commit `b90617d` on 8 December 2026. This public repository starts with a new history, so those dates can't be checked from here. The plan and its amendments link to some working files we haven't published here (gate and batch logs, reviews, method notes); those links don't resolve.

## What's left out, and why

- **Stage 1 findings.** Besides the bug each task was built on, the models reported issues that nobody has confirmed. Some could be real holes in software that holds patients' records, so they go to Medplum's security team first, once we've checked them. The run tables keep only the counts: how many findings matched the task's bug, another known bug or a fix Medplum made later, how many nobody confirmed, and how many were false positives. The scripts that matched findings to Medplum's later commits work only on the findings, so they stay private too.
- **The Stage 2 patches.** Some patches change code beyond the bug in the report, and we haven't checked those changes yet, so the patches stay private with the Stage 1 findings. The grades show how each patch did against the tests.
- **The hidden tests and reference fixes.** Stage 2 graded each patch with Medplum's own tests for that fix, edited so that any correct fix passes. We keep the edited tests private so the 30 tasks can be reused for later models. Medplum's original fixes and tests are public at the links in `results/tasks.tsv`, and we'll share the edited tests with researchers on request.
- **Raw traces, logs and model answers**, which quote the findings.
- **Our working notes**, review transcripts, and the smoke, pilot and exploratory runs.

## Running it

You need Docker, [uv](https://docs.astral.sh/uv/), the pi agent, a clone of Medplum at `~/code/medplum` and access to the four models on Amazon Bedrock. The runner sends every call through an application inference profile: copy `harness/inference_profiles.example.json` to `harness/inference_profiles.json` and fill in your own ARNs. The grader expects the hidden tests in `~/code/aws-ergo-hidden/`, which this repository doesn't include.

```bash
uv run harness/run.py --arm <arm> --stage identification --task <task_id>
uv run harness/run.py --arm <arm> --stage resolution --task <task_id>
uv run grading/grade.py --task <task_id> --patch <run_dir>/patch.diff --out <run_dir>/grade.json
```

Arm names are the keys of `harness/arms.json`. Costs in the tables come from Bedrock's list prices in `harness/pricing.json`, applied to the tokens each run reported.

## License

Apache-2.0; see [LICENSE](LICENSE). Medplum, which the sandbox builds and the bug reports describe, is also Apache-2.0.
