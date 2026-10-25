# Proposal: Inject a Consolidated Diplomacy Rules Primer, with a Per-Model Opt-Out

Issue: #38, "Inject full Diplomacy rules into agent system prompts, with per-model opt-out flag"

## Decision summary

Ship a consolidated, LLM-optimized rules primer and inject it into every power's system prompt
by default. Add an optional boolean `injectRules` field to each entry in
`lib/config/model-catalog.json`, defaulting to `true`. When a game configures a power to a model
catalog entry with `injectRules: false`, that power's runtime omits the primer from its system
prompt; every other power is unchanged. This gives a clean A/B handle on the primer's effect on
degraded-turn rate and order legality per model.

The primer is **additive context only**. `pydip` remains the sole authority for order legality
and adjudication (ADR 0001); persona neutrality (ADR 0002) and forced tool-use extraction
(ADR 0003) are unchanged. The primer never authorizes or rejects an order.

## Correcting the issue's injection-point premise

Issue #38 names `cdk/lib/agent-stack.ts` as the place where the primer is injected. After the
Direct Strands Runtime migration (ADR 0005, proposal `issue-35-*.md`), the system prompt is no
longer assembled in the CDK stack. The actual assembly point is:

- **`runtime/diplomacy_turn_agent/main.py::_system_prompt()`** — reads
  `lib/agents/prompts/rules_layer.md` (today, a thin primer), `persona_template.md`, and the
  static map, and joins them into the system prompt for each non-narrator power. The narrator
  uses only `narrator_prompt.md` and is unaffected.
- **`cdk/lib/agent-stack.ts`** — still owns per-power Runtime creation and env vars
  (`DIPLOMACY_MODEL_ID`, `DIPLOMACY_MODEL_API_FORMAT`, `DIPLOMACY_MODEL_ADDITIONAL_PARAMS`,
  `DIPLOMACY_ROLE`, `DIPLOMACY_TOOL_NAMES`). This is where the new flag is read from the catalog
  and exported as an env var.

So the change spans three files plus the primer itself:

1. `lib/agents/prompts/rules_layer.md` — **replaced** by the consolidated primer (draft at
   `issue-38-consolidated-rules.md`, reviewed and finalized as part of this work).
2. `lib/config/model-catalog.json` — each entry gains an optional `injectRules` boolean;
   existing entries behave as `true` (the default) so no per-entry edit is strictly required to
   preserve current behavior.
3. `cdk/lib/agent-stack.ts` — `createRuntime(...)` reads
   `modelConfig?.injectRules` (defaulting to `true`) and exports it as
   `DIPLOMACY_INJECT_RULES="true"|"false"`.
4. `runtime/diplomacy_turn_agent/main.py::_system_prompt()` — reads
   `DIPLOMACY_INJECT_RULES`; when `"false"`, the primer segment is omitted from the assembled
   system prompt. When the env var is unset or `"true"`, behavior is exactly as today (primer
   included).

## Rules primer

The primer is the draft at `issue-38-consolidated-rules.md`. It is a paraphrase of the standard
Diplomacy rules (movement, coastal naming, support, convoys, dislodgement, standoffs, retreats,
and build/dismantle adjustments) written for reliable in-context reference by a broad range of
LLMs — not just frontier models. It is structured to answer the three questions models most
often get wrong: what actions exist, how coastal centers are named per unit type, and in what
order conflicting orders resolve. It explicitly defers legality to the adjudicator and never
asserts a rule that would conflict with `pydip`.

Per the issue's notes, the primer is **rewritten**, not copied verbatim, from the Avalon Hill
rulebook or the Wikibooks summary. The final file lands at `lib/agents/prompts/rules_layer.md`,
replacing the current thin primer, and is committed with this change.

## Opt-out flag design

- Location: `lib/config/model-catalog.json`, per model entry, as `injectRules?: boolean`.
- Default: `true`. Omitting the field on an entry is equivalent to `"injectRules": true`.
- Plumbing: `cdk/lib/agent-stack.ts` reads the field off the resolved catalog entry for the
  power's configured model and exports `DIPLOMACY_INJECT_RULES` on the Runtime's environment.
- Consumption: `runtime/diplomacy_turn_agent/main.py::_system_prompt()` checks the env var and
  omits the primer segment when the value is the string `"false"`.
- A/B testing: to run a game with the primer disabled for one power, point that power's
  `modelId` (in the game config) at a catalog entry whose `injectRules` is `false`, or add a new
  catalog entry mirroring the model with the flag set. Because the flag is keyed by model
  catalog entry (not by power), any number of powers can be flipped independently by choosing
  which catalog entry each power's config references.

Rationale for placing the flag on the catalog entry (rather than the per-power game config):
the issue asks for a per-model knob, the catalog is the existing single source of truth for
model-specific behavior (api format, additional params, pricing), and the A/B question is
"does model M benefit from the primer?", which is a model property. A per-power override can be
added later in `game-config.schema.json` if a game needs to mix flags across powers using the
same model.

## Invariants

- `pydip` remains the sole authority for order legality and adjudication (ADR 0001). The primer
  does not add, remove, or reinterpret any rule that `pydip` enforces.
- Forced tool-use extraction is unchanged (ADR 0003). The primer instructs the model that only
  structured orders affect the game; it does not introduce free-text order parsing.
- Persona neutrality is unchanged (ADR 0002). The primer contains no power-specific bias.
- The narrator path is unchanged. `narrator_prompt.md` does not include the rules primer and
  does not gain it from this change.
- Default behavior is preserved. A catalog entry without `injectRules` behaves exactly as one
  with `"injectRules": true`, so existing games see no system-prompt diff once the new primer
  file is in place (the primer content itself is an intentional change, but the inclusion
  semantics are unchanged).
- No workflow, branch-protection, or `prod`-namespace changes are part of this work.

## Files touched

| File | Change |
| --- | --- |
| `docs/proposals/issue-38-consolidated-rules.md` | New. Draft of the consolidated primer, reviewed before landing. |
| `lib/agents/prompts/rules_layer.md` | Replaced with the finalized consolidated primer. |
| `lib/config/model-catalog.json` | Optional `injectRules?: boolean` on each entry (default `true` when omitted). |
| `cdk/lib/agent-stack.ts` | Read `injectRules` off the resolved catalog entry; export `DIPLOMACY_INJECT_RULES` env var. |
| `runtime/diplomacy_turn_agent/main.py` | `_system_prompt()` omits the primer segment when `DIPLOMACY_INJECT_RULES === "false"`. |
| `cdk/test/agent-stack.test.ts` | New CDK test file (alongside `application-stage.test.ts`) asserting the env var is exported with the correct default and with `injectRules: false`. |
| `lib/config/tests/` (schema tests, if present) | Extend to accept `injectRules` on catalog entries. |

## Test plan

1. **Default inclusion.** For a catalog entry with no `injectRules` field, the synthesized
   Runtime environment contains `DIPLOMACY_INJECT_RULES="true"` and the assembled system prompt
   (as built by `main.py::_system_prompt()`) includes the primer body.
2. **Explicit opt-out.** For a catalog entry with `"injectRules": false`, the synthesized
   Runtime environment contains `DIPLOMACY_INJECT_RULES="false"` and the assembled system
   prompt omits the primer body while retaining the persona and map segments.
3. **Per-power independence.** Two powers configured to different catalog entries (one with
   `injectRules: false`, one without) produce different `DIPLOMACY_INJECT_RULES` values and
   different assembled prompts; all other env vars are unchanged.
4. **Schema acceptance.** The `model-catalog.json` schema (and any JSON Schema validation in
   `lib/config/tests/`) accepts entries with and without `injectRules`; rejects entries where
   `injectRules` is not a boolean.
5. **Narrator unaffected.** The narrator Runtime's env does not gain a rules-primer flag and
   its system prompt is unchanged.
6. **A/B harness.** A local smoke game (`scripts/run_smoke_game.py`) with one power on an
   `injectRules: false` entry and its neighbors on `true` entries completes a turn with no
   degradation attributable to the prompt change.

## Out of scope

- Changing `pydip` or the adjudicator (ADR 0001).
- Changing persona neutrality (ADR 0002) or forced tool-use extraction (ADR 0003).
- Adding a per-power `injectRules` override in `game-config.schema.json` (possible follow-up).
- Copying verbatim rules text from the Avalon Hill rulebook or Wikibooks.
- Any change to `.github/workflows/`, repository settings, branch protection, or the `prod`
  namespace in `cdk/lib/pipeline-stack.ts`.
