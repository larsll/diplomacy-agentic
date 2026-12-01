# 2. Persona prompts are structurally neutral across powers by default

**Status:** Accepted

## Context

The MVP's purpose is comparing how different Bedrock models play the same game, not producing the
most colorful roleplay. If each power's persona prompt varied in tone, verbosity, or personality by
default, a model's apparent strategic behavior would be confounded with prompt-authoring
differences rather than reflecting the model itself.

## Decision

All seven power personas share one neutral template (`lib/agents/prompts/persona_template.md`),
filled in only with country name and historical starting position. Any deviation (giving one power
a distinct personality, tone, or extra instruction) must go through the explicit, logged
`additionalInstructions` field on that power's `GameConfig`, never a baked-in default.

## Consequences

- Model comparisons across a game are attributable to the model, not to uneven prompt authoring.
- `additionalInstructions` is also the sanctioned channel for patching a model-specific quirk (e.g.
  "do not attempt convoys through non-adjacent sea zones") without touching the shared template.
- The Runtime appends the text to the system prompt after the neutral template, so it never
  replaces it; each cached session is bound to the instructions it was created with. The field was
  formerly `promptOverride`; stored games may still carry that name.
