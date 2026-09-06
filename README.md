# AI Diplomacy

A demo where seven LLM agents play the board game Diplomacy through free-form negotiation,
mediated by an orchestrator, with a deterministic engine handling order adjudication. Built on AWS
CDK (TypeScript), Step Functions, Lambda, DynamoDB, Cognito, API Gateway, Amazon Bedrock AgentCore
Harness + Memory, and `pydip` for rules-exact adjudication.

## Repository layout

- `cdk/` — CDK app (TypeScript): data, engine, agent, orchestration, api, and web stacks.
- `engine/` — forked/ported `pydip`, the sole authority for order legality and adjudication.
- `lib/agents/`, `lib/api/`, `lib/config/`, `lib/orchestration/` — Python Lambda source.
- `web/` — Cloudscape React SPA (New Game, Replay, Scoreboard).
- `scripts/` — operational scripts (local API server, smoke game, log/memory inspection).
- `docs/` — architecture docs, ADRs, testing strategy, IAM setup, and the code review checklist;
  see [docs/architecture/README.md](docs/architecture/README.md) to start.
- `PLAN.md` — superseded; kept as a historical pointer into `docs/`.

## Getting started

See [AGENTS.md](AGENTS.md) for the full build, test, and workflow guide, including devcontainer
setup, running the Python/CDK test suites, and the branch + pull request workflow. The `Makefile`
at the repo root documents the common commands (`make help`).

## Tracking work

Bugs and features are tracked as GitHub issues; decisions, validation evidence, and follow-up work
are recorded in pull request descriptions rather than in a standalone progress log.
