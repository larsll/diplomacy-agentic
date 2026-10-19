# 11. Runtimes share one role granting every catalog model; models are selected per game

**Status:** Accepted (2026-10-19). Supersedes the per-power IAM scoping described in
`docs/architecture/agents-and-prompts.md` before issue #108.

## Context

Each national Runtime previously had its own execution role scoped to the one `modelId` assigned
at deploy time. The model, API format, and request parameters were baked into the Runtime's
environment, and `create_game` rejected per-game model changes. Trying a different model therefore
required a redeploy.

The catalog also didn't say which Bedrock endpoint serves a model. Routing was inferred from
`apiFormat`, so `global.openai.gpt-5.6-terra` was sent to Mantle (which has no cross-region IDs) and
every GERMANY turn degraded in game `485707e7`.

## Decision

- `provider` in the catalog names the endpoint: `bedrock-runtime` or `bedrock-mantle`. Tests
  enforce the valid `provider`/`apiFormat`/model-ID combinations.
- The Runtime image bundles the catalog. Each request carries the game's `modelId`, and the
  Runtime builds its Strands model from the catalog entry.
- One shared Runtime role grants invoke access to every catalog model, generated from the catalog
  as an explicit resource list. Endpoint-specific grants are added only when the catalog needs
  them.
- `create_game` accepts any catalog model per power.

## Consequences

- Changing a power's model needs no deploy. Adding a model to the catalog still needs one, to
  update IAM and the bundled catalog.
- Any Runtime can invoke any catalog model, including expensive ones. All Runtimes are in one
  trust domain. Spend is still tracked per `modelId`, and the per-game budget watchdog still
  applies.
- Bedrock model access must be enabled in the deployment region for every catalog model.
  Otherwise the failure appears at runtime as `AccessDeniedException`.
