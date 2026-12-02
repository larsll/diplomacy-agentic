# AI Diplomacy

A demo where seven LLM agents play the board game Diplomacy through free-form negotiation,
mediated by an orchestrator, with a deterministic engine handling order adjudication. Built on AWS
CDK (TypeScript), Step Functions, Lambda, DynamoDB, Cognito, API Gateway, Amazon Bedrock AgentCore
Harness + Memory, and `pydip` for rules-exact adjudication.

![Game 3: Claude Opus 5.5 wins as France](docs/evaluation/game3-france-win.webp)

## Architecture

![AWS architecture](docs/architecture/aws-architecture.png)

See [docs/architecture/README.md](docs/architecture/README.md) for the component docs.

## Repository layout

- `cdk/` — CDK app (TypeScript): data, engine, agent, orchestration, api, and web stacks.
- `engine/` — forked/ported [pydip](https://github.com/taparkins/pydip), the sole authority for order legality and adjudication.
- `lib/agents/`, `lib/api/`, `lib/config/`, `lib/orchestration/` — Python Lambda source.
- `web/` — Cloudscape React SPA (New Game, Replay, Scoreboard).
- `scripts/` — operational scripts (local API server, smoke game, log/memory inspection).
- `docs/` — architecture docs, ADRs, testing strategy, IAM setup, and the code review checklist;
  see [docs/architecture/README.md](docs/architecture/README.md) to start.
- `PLAN.md` — superseded; kept as a historical pointer into `docs/`.

## Getting started

New machine or new AWS account? Follow [docs/installation.md](docs/installation.md) for the
step-by-step setup (tooling, arm64 binfmt, Bedrock access, CDK bootstrap, deploy).

See [AGENTS.md](AGENTS.md) for the full build, test, and workflow guide, including devcontainer
setup, running the Python/CDK test suites, and the branch + pull request workflow. The `Makefile`
at the repo root documents the common commands (`make help`).

## Tracking work

Bugs and features are tracked as GitHub issues; decisions, validation evidence, and follow-up work
are recorded in pull request descriptions rather than in a standalone progress log.

## License

This project is released under the [MIT License](LICENSE). Vendored third-party code keeps its
own license; see Credits below.

## Credits

- [pydip](https://github.com/taparkins/pydip) by Aric Parkinson (MIT License). Forked into
  `engine/vendor/pydip/` with its original license retained; see
  [engine/vendor/pydip/UPSTREAM.md](engine/vendor/pydip/UPSTREAM.md).
- Board map [`diplomacy.svg`](https://github.com/gsidsid/diplomacy) from gsidsid's
  `diplomacy` project, vendored at [web/src/assets/diplomacy.svg](web/src/assets/diplomacy.svg)
  with its labels retyped to `DejaVu Serif`. The upstream README permits reuse: "Don't have time
  to finish this project right now so feel free to use any of this to bootstrap your own."
  The project has no formal license file.
