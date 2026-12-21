# AGENTS.md

## Project
AI Diplomacy demo: seven LLM agents play Diplomacy through AWS CDK, Step Functions, and Bedrock.
Architecture, data model, and component docs live under `docs/architecture/` (start at
`docs/architecture/README.md`); preserved design decisions with rationale are individual ADRs under
`docs/adr/`. `PLAN.md` is superseded by these and kept only as a historical pointer. Work is
tracked as GitHub issues and pull requests, not in `PLAN.md`/`PROGRESS.md`.

## Build and test
- Prefer working inside the devcontainer (`.devcontainer/`): it provisions Python 3.14, Node LTS,
  Docker-in-Docker, and the AWS/CDK CLIs, and scopes AWS credentials to a sandbox role, giving agents
  a lower-risk environment to run builds/tests/deploys in.
- CDK: `cd cdk && npm install && npm test && npx cdk synth`
- Python setup: `python3.14 -m venv .venv`, activate it, then `pip install -r requirements-dev.txt`
- Python Levels 0-1: `make test.python test.scripts`
- Orchestration flow tests against AWS Emulator (Linux, no AWS credentials or Docker; CI job
  `emulator`): `make test.emulator`; see `tests/emulator/README.md`.
- Python quality checks: `make format-check.python`, `make lint.python`, and `make typecheck.python`
  (agents/api/config/orchestration live under `lib/`; `PYTHONPATH=lib` is exported automatically
  by the root Makefile).
- Install all Python packages in `.venv`; never use global `pip`, `pip --user`, or globally installed Python tools.
- Run Python tools by name (`pytest`, `ruff`, `mypy`, `pip`) after `.venv` is activated; VS Code terminals activate the selected workspace environment automatically.
- In a persistent terminal, activate `.venv` once as a separate command. Run subsequent commands without a `source ... &&` prefix so command auto-approval remains stable.
- Add `--no-cli-pager` to every `aws` CLI command so agent-run commands never open an interactive pager.
- The scoped `ai-diplomacy` profile deliberately denies most account-wide `List*`/`Describe*` calls
  (for example `dynamodb:ListTables`, `bedrock-agentcore-control` `ListMemories`/`ListHarnesses`);
  a denial there is expected, not a bug to work around. Find resources by reference instead: read
  logical IDs and explicitly set names (state machine, log groups) from the synthesized templates in
  `cdk/cdk.out/assembly-<namespace>/` (run `npx cdk synth -c namespace=<ns>` if missing), and resolve
  physical IDs (table names, memory IDs) with `aws cloudformation describe-stack-resource(s)` or stack
  outputs on `AiDiplomacy-<Stack>-<namespace>`, as `scripts/inspect_agentcore_memory.py` does.
- `moto` tests run in-process and need neither Docker nor AWS credentials.

## Workflow
- Every fix or feature starts from an up-to-date `main`, on a new branch (never commit directly to
  `main`): `git checkout main && git pull && git checkout -b <short-topic>`.
- Open a pull request for the branch (`gh pr create`) once the change is ready for review; link the
  GitHub issue it addresses (e.g. `Fixes #123`) instead of writing a `PROGRESS.md` entry.
- Use GitHub issues to track bugs and work items; use PR descriptions and commit messages to record
  decisions, validation evidence, and follow-up work instead of appending to `PROGRESS.md`.

## Before marking work done
- Run the specific tests named by the task's acceptance criteria and report their output.
- Review the diff against `docs/checklists/code-review.md`.
- Summarize decisions, validation results, and unfinished work in the pull request description.

## Preserved decisions
- `pydip` is the sole authority for order legality and adjudication; never delegate either to an LLM.
- Keep default personas structurally neutral across powers.
- Merge and validate configuration once in the API layer before state-machine execution.
- Treat degraded behavior and rules compliance as one reason-coded signal.
- Extract messages and orders through forced tool use; never parse them from free text.
- Use AgentCore Harness + private per-power AgentCore Memory for agent execution; keep Step Functions and pydip authoritative for game state and rules.
- Strategic deception between agents is expected game behavior, not a safety failure.

## Approval required
- Do not change `.github/workflows/`, repository settings, or branch protection without explicit human approval.
- Do not change `cdk/lib/pipeline-stack.ts` in a way that affects the `prod` namespace without explicit human approval.
- Never commit credentials, account identifiers, secrets, or generated local environment files.