# Architecture

**Purpose:** seven managed AI agents (one per Diplomacy Great Power) play the board game through
free-form negotiation, mediated by an orchestrator, with a deterministic engine handling order
adjudication. This is an evaluation of Amazon Bedrock AgentCore Harness and private AgentCore
Memory compared across standard Bedrock models — not a research-grade Diplomacy AI.

**Stack:** AWS CDK (TypeScript), Step Functions, Lambda, DynamoDB, Cognito, API Gateway, Amazon
Bedrock AgentCore Harness + Memory, Amazon Bedrock models, `pydip` for adjudication, Cloudscape for
the UI. Region: `eu-central-1`.

## Two concerns, kept apart

- **Negotiation** — pure LLM-to-LLM communication, mediated by an orchestrator (agents never talk
  directly to each other; they emit `send_messages` actions that the orchestrator routes). This is
  where model comparison happens.
- **Adjudication** — deterministic, rules-exact resolution of simultaneous orders via `pydip`.
  Never delegated to an LLM (see [adr/0001-pydip-sole-adjudication-authority.md](../adr/0001-pydip-sole-adjudication-authority.md)).

A **Step Functions state machine** drives one game from start to resolution across seasons/years.
Execution is headless and fast; the Cloudscape UI is a **replay viewer** over a persisted,
frame-by-frame transcript in DynamoDB — not a live socket into an in-progress game.

```
┌─────────────┐     ┌──────────────────┐     ┌─────────────────┐
│  Cloudscape │────▶│  API Gateway +    │────▶│  Step Functions  │
│  (New Game, │     │  Lambda (config   │     │  state machine   │
│  Replay)    │◀────│  merge/validate)  │     │  (the game)      │
└─────────────┘     └──────────────────┘     └───────┬─────────┘
                                                       │
                          ┌────────────────────────────┼─────────────────┐
                          ▼                            ▼                 ▼
                  ┌───────────────┐          ┌──────────────────┐ ┌─────────────┐
                  │ AgentCore     │          │  pydip engine     │ │ DynamoDB    │
                  │ Harness +     │          │  Lambda (tool)    │ │ (frames,    │
                  │ Memory        │          │                   │ │ config,     │
                  └───────────────┘          └──────────────────┘ │ spend)      │
                                                                   └─────────────┘
```

### AWS service view

![AWS architecture](aws-architecture.png)

Generated from [diagrams/aws_architecture.py](diagrams/aws_architecture.py) with the official AWS
icons (needs Pillow, cairosvg, and `AWS_ICON_DIR`; see the script docstring); regenerate it when
the CDK stacks change.

## Component docs

- [data-model.md](data-model.md) — `GameConfig`, DynamoDB tables, frame types.
- [engine.md](engine.md) — `pydip` fork/port, `adjudicator.py`, `map_render.py`.
- [agents-and-prompts.md](agents-and-prompts.md) — prompt design, AgentCore Harness +
  Memory, tool contracts, model-catalog lessons.
- [orchestration.md](orchestration.md) — the Step Functions state machine, retry/degraded-event
  handling, the narrator agent.
- [api-and-web.md](api-and-web.md) — API Gateway routes, Cognito, the Cloudscape SPA.

See [../testing-strategy.md](../testing-strategy.md) for the test pyramid and
[../development.md](../development.md) for the devcontainer/local build setup. Preserved design
decisions with their rationale live in [../adr/](../adr/) as individual Architecture Decision
Records, not restated here.

## Repository layout

```
ai-diplomacy/
├── cdk/                    # CDK app: one stack per concern (data/engine/agent/orchestration/api/web)
│   ├── bin/ai-diplomacy.ts
│   ├── lib/*.ts
│   └── test/               # aws-cdk-lib/assertions tests
├── engine/                 # forked+ported pydip, wrapped for a container-image Lambda
│   ├── vendor/pydip/
│   ├── adjudicator.py
│   ├── map_render.py
│   └── tests/
├── lib/                     # Python packages, imported with PYTHONPATH=lib
│   ├── agents/               # Harness prompts, tool/adapter contracts
│   ├── api/                  # API Gateway Lambda handlers
│   ├── config/                # GameConfig schema/merge, model catalog
│   └── orchestration/          # frame/negotiation writers, Step Functions glue
├── scripts/                 # operational scripts (smoke game, report/watch a game, local API server)
├── web/                     # React + Cloudscape SPA
├── docs/                    # this directory
├── AGENTS.md                # tool-agnostic agent instructions (source of truth for workflow)
├── CLAUDE.md                # "@AGENTS.md" import + Claude-specific notes
└── PROGRESS.md              # append-only session log (decisions, bugs found, validation evidence)
```
