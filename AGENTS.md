# AGENTS.md

## Project
AI Diplomacy demo: seven LLM agents play Diplomacy through AWS CDK, Step Functions, and Bedrock.
The complete build specification and preserved design decisions are in `PLAN.md`.

## Build and test
- Prefer working inside the devcontainer (`.devcontainer/`): it provisions Python 3.14, Node LTS,
  Docker-in-Docker, and the AWS/CDK CLIs, and scopes AWS credentials to a sandbox role, giving agents
  a lower-risk environment to run builds/tests/deploys in.
- CDK: `cd cdk && npm install && npm test && npx cdk synth`
- Python setup: `python3.14 -m venv .venv`, activate it, then `pip install -r requirements-dev.txt`
- Python Levels 0-1: `PYTHONPATH=lib pytest engine/ lib/agents/ lib/api/ lib/config/ lib/orchestration/`
  (agents/api/config/orchestration live under `lib/`; `PYTHONPATH=lib` is exported automatically
  by the root Makefile).
- Install all Python packages in `.venv`; never use global `pip`, `pip --user`, or globally installed Python tools.
- Run Python tools by name (`pytest`, `ruff`, `mypy`, `pip`) after `.venv` is activated; VS Code terminals activate the selected workspace environment automatically.
- In a persistent terminal, activate `.venv` once as a separate command. Run subsequent commands without a `source ... &&` prefix so command auto-approval remains stable.
- Add `--no-cli-pager` to every `aws` CLI command so agent-run commands never open an interactive pager.
- Step Functions Local and moto tests require Docker; see `orchestration/tests/README.md` when present.

## Before marking work done
- Run the specific tests named by the task's acceptance criteria and report their output.
- Review the diff against `docs/checklists/code-review.md`.
- Append decisions, validation results, and unfinished work to `PROGRESS.md`.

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
- Do not change `cdk/lib/pipeline-stack.ts` in a way that affects the `demo` stage without explicit human approval.
- Never commit credentials, account identifiers, secrets, or generated local environment files.