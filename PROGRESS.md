# Progress

Append concise session notes here. Record decisions, validation evidence, blockers, and the next concrete step; do not duplicate issue checklists.

## 2026-08-26 - Milestone 0 agent setup complete

- Added cross-tool instructions in `AGENTS.md` and the Claude-specific import shim.
- Added the shared code-review checklist and thin Claude command wrapper.
- The human-only bootstrap actions in `PLAN.md` section 18.7 remain prerequisites for AWS deployment and GitHub governance.
- Adopted Python 3.14 as the development, CI, and Lambda runtime.
- Required all Python packages and tools to live in the repository-local `.venv`; global and user-site installs are prohibited.
- Created `.venv` with Python 3.14.4 and verified pip resolves from `.venv/lib/python3.14/site-packages`.
- Validation: `git diff --check` passed, no stale Python-version references remain, and Git ignores `.venv`.
- Review: the shared checklist found no applicable correctness, orchestration, configuration, AWS, or executable-test findings for this documentation-only change.
- Remaining Milestone 0 work is human-only: complete the GitHub and AWS prerequisites in `PLAN.md` section 18.7 before deployment work.
- Began Milestone 1 by importing `taparkins/pydip` commit `6144170e619af44d20f4eec69a2a5730553d56e3` with its MIT license and full inherited test suite.
- Ported the map adjacency invariant away from deprecated boolean bitwise inversion and added a negative regression case.
- Fixed upstream equality typos in support and convoy transport commands and added equality regressions.
- Validation: `pytest engine/vendor/pydip/pydip/test -q` passes all 202 tests on Python 3.14 with no warnings.
- Verified the vendored package installs editable through `.venv` and imports from `engine/vendor/pydip/pydip`.
- Standardized Python commands on direct tool invocation after `.venv` activation; VS Code terminals use the selected workspace environment automatically.
- Added the JSON-facing adjudicator wrapper for standard-game initialization, movement, retreats, winter adjustments, deterministic fallbacks, and phase progression; pydip remains authoritative for legality and resolution.
- Added compact deterministic static-map and dynamic-state rendering for agent prompts.
- Added the Python 3.14 Lambda container image and verified its packaged handler initializes all 22 standard units.
- Validation: all 220 first-party and inherited pydip tests pass; Ruff lint and format checks pass; strict mypy passes for all 5 first-party engine files.
- Validation: `docker build -t ai-diplomacy-engine:test engine` passes and the built image handler returns `standard 1901-SPRING-MOVEMENT 22` for initialization.
- Review: no Milestone 1 correctness blockers found. Standalone `validate_order` currently covers movement; retreat and adjustment legality is enforced by pydip during their adjudication calls and must be accounted for by later retry orchestration.
- Added the Milestone 2 CDK skeleton with shared `dev` and `demo` application stages, six stage-aware empty stacks per environment, and stack-name isolation.
- Added local CDK, TypeScript, Jest, cdk-nag, ESLint, and Prettier dependencies with a committed npm lockfile; aligned Jest 29, ts-jest 29, and TypeScript 5.9 for compiler API compatibility.
- Added repository-wide ignores for Node dependencies, TypeScript/build/test outputs, logs, and `cdk.out`; npm lockfiles remain tracked.
- Validation: `npm test --prefix cdk` passes both stage assertion tests and verifies all six stacks per stage.
- Validation: `npm run lint --prefix cdk`, `npm run format:check --prefix cdk`, and `npm run build --prefix cdk` pass; `npm audit --prefix cdk` reports zero vulnerabilities.
- Validation: `npm run synth --prefix cdk` synthesizes the complete `dev` and `demo` application through the local CDK CLI with cdk-nag attached.
- Next: review and commit Milestone 2 before adding data-layer resources in Milestone 3.
- Explicitly included Node and Jest ambient types in the CDK TypeScript project so editor diagnostics resolve Jest globals such as `describe`, `test`, and `expect` consistently.
- Validation: `npm run build --prefix cdk` passes after the type-configuration change.