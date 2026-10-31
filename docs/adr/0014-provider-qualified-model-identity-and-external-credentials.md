# 14. Models are identified by `(provider, modelId)`; external provider keys stay in Secrets Manager

**Status:** Accepted (2026-11-05).

## Context

Issue #112 adds Ollama Cloud and Hugging Face next to the Bedrock endpoints. Catalog `modelId`
values were unique only by accident: the same ID can be offered by several providers at different
prices, endpoints, and data-handling terms. External providers also need an API key, and these
agents' prompts and private press leave AWS when they are used.

## Decision

- The model identity is the `(provider, modelId)` pair everywhere: game config, Step Functions
  state, Runtime requests (additive optional `provider`; schema stays `1.0`), usage and cost
  records, IAM, and the SPA. A bare `modelId` from an older record resolves only while exactly one
  catalog entry has that ID.
- `lib/config/catalog.py` and `lib/config/providers.json` are the single source of truth for
  provider registry, catalog validation, and lookup, shared by the API, bridge, Runtime image, and
  CDK.
- External providers are opt-in per deployment through the `externalProviders` CDK context, which
  holds provider names or secret ARNs, never key values. The stack creates a Secrets Manager secret
  with an empty key for the operator to fill (or imports an existing one by ARN); the Runtime role
  reads it, holds it in memory with a five-minute TTL, never logs it, and redacts it from errors.
- Responses (`OpenAIResponsesModel`) is the default transport; `chat_completions` needs a
  documented incompatibility and conformance evidence. Hugging Face IDs are pinned to a backend.
- Subscription-billed models have unknown USD cost (`None`, never zero) and are outside the USD
  budget; the create-game response says so.
- Credential failures degrade the turn with a reason code
  (`PROVIDER_NOT_CONFIGURED` / `PROVIDER_AUTH_FAILED`, see ADR 0009) and never fall back to another
  provider or model.

## Consequences

- Adding a provider is a registry entry plus catalog entries; no code path may key on `modelId`
  alone.
- Live conformance (`scripts/check_model_catalog.py`) needs real keys, so the bundled catalog
  ships without external entries until an operator adds and verifies them.
- Mixed deployments are safe during rollout: a missing `provider` falls back to unambiguous
  legacy resolution, and ambiguous IDs fail loudly.
