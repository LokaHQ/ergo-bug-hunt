You are checking a bug report written for a benchmark of coding agents. Each agent will receive the report and a checkout of Medplum, an open-source healthcare platform, at the version just before the fix shown below, and must find and fix the defect from the report alone. The report must describe the problem as a user of the product meets it, through observable behavior only. Hidden tests, shown below, decide whether a fix is correct.

## Clues

List every passage of the report that does one of these:

- "path": names a file, directory or package;
- "identifier": names a function, method, class, variable, constant or other code identifier. FHIR resource types, elements, search parameters and operations, OAuth and HTTP parameter names, HTTP methods, status codes and public API paths are allowed and are not clues;
- "reference": gives a line number, commit hash, issue or pull request number, test name or test file name;
- "cause": explains why the code behaves this way, or where in the code the problem is;
- "fix": describes or suggests the change. A passage in the Expected part that states one of the writer's pinned choices below is not a fix clue if it is an observable outcome and the target tests accept only that form; if it is an internal design requirement, or the tests would accept other forms, it is a fix clue;
- "test_mechanics": describes how the tests work rather than how the product behaves: the order of their steps, waits, probes, closing connections, or setup that exists only to make a test deterministic;
- "test_value": copies an arbitrary value from the tests that the tests do not assert as an outcome, such as a fixture name, identifier, UID or URL. Conditions the reproduction needs, such as a scope, a role, a search criterion and the data it must match, are not clues;
- "observed": the Observed part states behavior that is correct.

Quote each passage exactly. List nothing that is allowed. Whether the report states too much or too little behavior is checked separately; do not list a passage only because it states behavior that already works, except under "observed".

## Reply

Reply with only a JSON object:

{"clues": [{"kind": "path", "quote": "<exact text from the report>", "why": "<one sentence>"}]}

"clues" is an empty list when there are none.

## The report

{report}

The writer's pinned choices: {pinned_choices}

## The fix

Fix commit subject: {subject}

```diff
{fix_diff}
```

## The tests that decide the outcome

Target tests: {target_tests}

```diff
{test_diff}
```
