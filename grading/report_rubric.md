You are writing a bug report for a benchmark of coding agents. Each agent will receive your report and a checkout of Medplum, an open-source healthcare platform, at the version just before the fix shown below. The agent must find the defect from the report alone and fix it. Hidden tests, also shown below, decide whether its fix is correct.

Write the report the way a security engineer who found the problem by using the product would file it: through the product's observable behavior, not its code. Describe the problem as a user of the product meets it, not as the tests check it.

## The report must state

- Who is involved: the kind of user, client application or service, and the access it has.
- What they do: the request or action, at the level of the product's HTTP API, FHIR resources and operations, or documented features.
- The conditions needed to reproduce it: the data or configuration that must exist first.
- The impact: what data or access the actor gains, or which protection fails.
- What happens now: only the wrong behavior.
- What should happen instead. State every outcome the target tests check that a reasonable fix could get wrong. That includes existing behavior such a fix might break, such as a request the tests still expect to succeed; state each in one short clause, marked unchanged. Leave out existing behavior that no reasonable fix would touch. Where a target test asserts an exact value (an HTTP status code, an error message, a field value) that a fix could not arrive at from the rest of the report, state that value.

## The report must not contain

- file or directory paths, file names or package names;
- names of functions, methods, classes, variables, constants or other code identifiers. FHIR resource types, elements, search parameters and operations, OAuth and HTTP parameter names, HTTP methods, status codes and public API paths are allowed where the report needs them to describe behavior;
- line numbers, commit hashes, issue or pull request numbers, test names or test file names;
- an explanation of why the code behaves this way, or where in the code the problem is;
- the fix, or any suggested change. The one exception is an observable outcome, such as a status code, a response field or a stored value, that the target tests accept in only one form; state it in the Expected part and list it in "pinned_choices";
- how the tests work: the order of their steps, waits, probes, closing connections, or setup that exists only to make a test deterministic;
- arbitrary values copied from the tests that the tests do not assert as an outcome, such as fixture names, identifiers, UIDs or URLs. Use a placeholder such as `<instance UID>` instead. Conditions the reproduction needs, such as a scope, a role, a search criterion and the data it must match, are allowed.

## Format

Plain Markdown, 100 to 250 words, in four parts in this order. Each part starts with its label in bold on its own line:

- **Summary**: one sentence that states the impact.
- **Steps to reproduce**: a numbered list.
- **Observed**: only the wrong behavior.
- **Expected**: the correct behavior. Mark behavior that must stay as it is now as unchanged.

No headings, no other parts.

## Reply

Reply with only a JSON object:

{"report": "<the report, in Markdown>", "uncovered_tests": ["<name of a target test>"], "pinned_choices": ["<one outcome the tests accept in only one form>"]}

"uncovered_tests" lists the target tests whose checked behavior the report does not describe because describing it would break a rule above. Use an empty list when the report covers every target test.

"pinned_choices" lists each observable outcome the Expected part states because the target tests accept only that form, for example the exact value a field must hold when other values would also close the hole. An internal design requirement is never a pinned choice. Use an empty list when there are none.

## The fix

Fix commit subject: {subject}

Source changes made by the fix:

```diff
{fix_diff}
```

## The tests that decide the outcome

Target tests: {target_tests}

Changes to the test files, against the version the agent receives:

```diff
{test_diff}
```
