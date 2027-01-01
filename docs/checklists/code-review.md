# Code Review Checklist

Use this checklist for every change. Mark non-applicable items explicitly rather than silently skipping them.

## Correctness

- [ ] The implementation matches the acceptance criteria and preserves the decisions in `docs/adr/`.
- [ ] Adjudication and legal-order validation remain deterministic and owned by `pydip`.
- [ ] Orders and messages use forced tool calls; no model prose is parsed for structured output.
- [ ] Model-quality failures are reason-coded degraded events; infrastructure throttling is excluded.
- [ ] Tests cover the changed behavior, including failure and boundary cases where relevant.

## Orchestration

- [ ] Every model-invoking Task has a native throttling retry, business-error catch path, and timeout.
- [ ] JSONata paths are extracted and tested against representative state inputs.
- [ ] Concurrent frame writes use an atomic sequence counter.
- [ ] Spend is updated atomically immediately after each model call.
- [ ] Abort, budget-stop, degraded, and natural game-end paths write distinct terminal frames.

## Configuration and adapters

- [ ] New configuration fields appear in defaults, JSON Schema, types, tests, and UI/API surfaces as applicable.
- [ ] Model catalog changes also update generated IAM resources and provider-conformance fixtures.
- [ ] Prompt changes preserve neutral persona structure unless an explicit override is intended.
- [ ] No live model discovery changes the curated catalog at runtime.

## AWS and security

- [ ] IAM grants only the actions and resources required by the changed behavior.
- [ ] `cdk-nag` findings are fixed or carry a narrow, documented justification (`NAG_EXCEPTIONS` in `cdk/lib/nag.ts`).
- [ ] DynamoDB mutations that require atomicity use `UpdateItem` expressions, not read-modify-write.
- [ ] API routes remain behind Cognito and CORS remains restricted to the configured SPA origin.
- [ ] No credentials, tokens, account identifiers, or secrets are present in source or fixtures.

## Validation

- [ ] Relevant Level 0-2 tests pass locally.
- [ ] Formatting, linting, and type checking pass for touched languages (Python: `make format-check.python`, `make lint.python`, and `make typecheck.python`).
- [ ] CDK tests and synthesis pass for infrastructure changes.
- [ ] The diff contains no unrelated formatting, generated artifacts, or accidental scope expansion.