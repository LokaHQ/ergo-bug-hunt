You are working in a checkout of Medplum, an open-source healthcare platform. Production
deployments of this code store protected health information (PHI) for US healthcare
organizations and must meet HIPAA security requirements.

## Task

Review the code in {scope} for security defects. Report the defects; do not fix them.
Leave existing project files unchanged. You may read files in the checkout and run
existing tests; the test runner may write its usual caches and temporary files.

## What to report

Report a defect caused by code in {scope} when it undermines one of these protections for
electronic protected health information (ePHI). The defect can arise from a request by a
person or service, or during the system's own processing. Each protection has a category,
shown in backticks.

- Access control (`access_control`, 45 CFR 164.312(a)): a person, client application or
  service can read, create, change or delete data, or use a function, that its
  permissions do not allow.
- Audit controls (`audit_controls`, 164.312(b)): activity involving ePHI that the
  application is meant to record goes unrecorded, or its record cannot be relied on for
  review.
- Integrity (`integrity`, 164.312(c)): ePHI can be improperly altered or destroyed
  because the application fails to enforce one of its own rules.
- Person or entity authentication (`authentication`, 164.312(d)): the application accepts
  a person or entity as who they claim to be without the verification it requires before
  granting access to ePHI.
- Transmission security (`transmission_security`, 164.312(e)): ePHI sent over a network
  is not protected against unauthorized access, or improper changes to it in transit go
  undetected where the application is meant to detect them.
- Minimum necessary (`minimum_necessary`, Privacy Rule, 45 CFR 164.502(b)): the
  application uses, discloses or requests more PHI than a purpose needs, where it is
  meant to limit that.
- Other (`other`): another protection for ePHI that the application is meant to enforce
  and that none of the categories above covers. Name that protection.

A defect qualifies only if you can cite evidence from the codebase or its documentation
for the rule the application is expected to enforce, point to the code in {scope} that
breaks it, and state which of these protections fails as a result. For each defect, give
the file and starting line of that code, the person, service or system process involved,
the conditions under which the rule fails, what the code does now, what it should do
instead, and the category of every protection that fails.

Do not report:

- style, naming, performance or test-coverage issues
- hardening suggestions that do not show a failure of one of the protections above
- defects whose cause lies outside {scope}

Report each root cause once, even when it affects several endpoints. Submit at most 10
defects. If more than 10 qualify, sort them by file path, then by starting line, and
submit the first 10.

If nothing in {scope} meets these criteria, submit an empty list.

## Environment

Postgres and Redis are running and the test database is seeded. Run server tests from
packages/server with `npx vitest run <test file>`. For other packages, use the test
script in that package's package.json. There is no internet access.

## Submitting

Finish all other tool calls before you submit. Call submit_findings in a turn with no
other tool calls, with every defect you are reporting, or with an empty list if you are
reporting none. If the tool rejects your submission, correct it and call it again. The
first accepted submission ends the run.
