# Model comparison experiment: 10 models × 4 games

## Goal

Compare how well a range of models, from frontier models (Claude Opus 5.5) to small open models
(Gemma 4), play Diplomacy. Each model plays **4 games** under identical settings. Its starting
power and opponents rotate between games, so the result reflects the model rather than the
country it drew.

## Shape

- **6 games × 15 turns × 7 powers = 42 seats.**
- 10 scored models × 4 games = 40 seats. Qwen3 32B occupies the 2 **unscored** seats in
  the already completed games 1 and 2.
- Why 6 games: 40 scored seats don't split evenly into 7-power games, and 6 games is the smallest
  count that fits them.

## Models

| Tier | Model | Provider | modelId |
|---|---|---|---|
| Frontier | Claude Opus 5.5 | bedrock-runtime | `global.anthropic.claude-opus-5-5` |
| Frontier | Claude Sonnet 5.5 | bedrock-runtime | `global.anthropic.claude-sonnet-5-5` |
| Frontier | OpenAI GPT-6 Sol | bedrock-runtime | `global.openai.gpt-6-sol` |
| Frontier | Mistral Large 4 | ollama-cloud | `mistral-large-4` |
| Frontier | OpenAI GPT-6.1 Terra | bedrock-runtime | `global.openai.gpt-6.1-terra` |
| Mid | Claude Haiku 5.5 | bedrock-runtime | `global.anthropic.claude-haiku-5-5` |
| Mid | Moonshot Kimi K2.6 | ollama-cloud | `kimi-k2.6` |
| Mid | Z.AI GLM-5.3 | ollama-cloud | `glm-5.3` |
| Small/open | Google Gemma 4 31B | bedrock-mantle | `google.gemma-4-31b` |
| Small/open | Google Gemma 4 26B | bedrock-mantle | `google.gemma-4-26b-a4b` |
| Unscored (games 1–2 only) | Qwen3 32B | bedrock-mantle | `qwen.qwen3-32b` |

Kimi, GLM, and Mistral require the `ollama-cloud` external provider to be enabled, with an API
key, in the target deployment.

Mistral Large 4 replaces Grok 4.7 because the Grok endpoint is too slow for this experiment.
Verify Mistral's latency and forced-tool-call compatibility before launching the games.

After games 1 and 2, Qwen3 32B's 32K context limit caused degraded turns in game 2. Gemma 4 26B
is now scored, including its existing Russia seat in game 2. Qwen's two completed seats remain
unscored; future games no longer use it. This is a mid-experiment change made after seeing
results, so report it alongside the rankings.

## Assignment matrix

| Game | Austria | England | France | Germany | Italy | Russia | Turkey |
|---|---|---|---|---|---|---|---|
| 1 | *Qwen3 32B (unscored)* | OpenAI GPT-6.1 Terra | Z.AI GLM-5.3 | Moonshot Kimi K2.6 | Mistral Large 4 | Claude Opus 5.5 | OpenAI GPT-6 Sol |
| 2 | Claude Haiku 5.5 | *Qwen3 32B (unscored)* | OpenAI GPT-6.1 Terra | Claude Sonnet 5.5 | OpenAI GPT-6 Sol | Google Gemma 4 26B | Moonshot Kimi K2.6 |
| 3 | Moonshot Kimi K2.6 | Claude Haiku 5.5 | Claude Opus 5.5 | Google Gemma 4 31B | Google Gemma 4 26B | Claude Sonnet 5.5 | Mistral Large 4 |
| 4 | Google Gemma 4 26B | OpenAI GPT-6 Sol | Claude Sonnet 5.5 | OpenAI GPT-6.1 Terra | Claude Opus 5.5 | Z.AI GLM-5.3 | Google Gemma 4 31B |
| 5 | OpenAI GPT-6.1 Terra | Z.AI GLM-5.3 | Moonshot Kimi K2.6 | Claude Opus 5.5 | Google Gemma 4 31B | Mistral Large 4 | Claude Haiku 5.5 |
| 6 | Claude Sonnet 5.5 | Mistral Large 4 | Claude Haiku 5.5 | OpenAI GPT-6 Sol | Z.AI GLM-5.3 | Google Gemma 4 31B | Google Gemma 4 26B |

### Powers played by each model

Strong powers are France, Russia, and Turkey (FRA, RUS, TUR), mid powers are England and
Germany (ENG, GER), and weak powers are Austria and Italy (AUS, ITA). This split follows how
these powers have historically fared in Diplomacy. It only balances the seat assignment; the
primary metric doesn't use it, because HTS derives each power's baseline from the games played
here. In the six games the observed averages differ from this split (Italy averaged the second
most supply centers, Turkey the fewest), which is expected with so few games.

| Model | Powers | Strong / Mid / Weak |
|---|---|---|
| Claude Opus 5.5 | RUS, FRA, ITA, GER | 2 / 1 / 1 |
| Claude Sonnet 5.5 | GER, RUS, FRA, AUS | 2 / 1 / 1 |
| OpenAI GPT-6 Sol | TUR, ITA, ENG, GER | 1 / 2 / 1 |
| Mistral Large 4 | ITA, TUR, RUS, ENG | 2 / 1 / 1 |
| Claude Haiku 5.5 | AUS, ENG, TUR, FRA | 2 / 1 / 1 |
| Moonshot Kimi K2.6 | GER, TUR, AUS, FRA | 2 / 1 / 1 |
| Z.AI GLM-5.3 | FRA, RUS, ENG, ITA | 2 / 1 / 1 |
| OpenAI GPT-6.1 Terra | ENG, FRA, GER, AUS | 1 / 2 / 1 |
| Google Gemma 4 31B | GER, TUR, ITA, RUS | 2 / 1 / 1 |
| Google Gemma 4 26B | RUS, ITA, AUS, TUR | 2 / 0 / 2 |

### Balance rules

- **Starting positions:** every model plays 4 different powers and never repeats one.
- **Strong vs. weak powers:** every model gets at least one strong and one weak power, and no
  more than two of either.
- **Per-game mix:** every game has 3–4 frontier, 1–3 mid, and 1–2 small/open seats. Games 1
  and 2 include the unscored Qwen seat in the small/open count. With 5 frontier, 3 mid, and 2
  small/open scored models, games lean frontier, but no game lacks a mid or small/open model.
- **Neighbours:** no pair of models is placed on neighbouring powers more than twice across the
  6 games.

## Controls (identical in every game)

- `timing.maxGameTurns: 15`
- The same `maxNegotiationRounds`, `maxMessagesPerAgentPerRound`, `orderRetryLimit`, and
  `modelCallTimeoutSeconds` in all 6 games.
- `additionalInstructions: null` for every power (default neutral persona).
- The same `budget.maxSpendUsd` (`promptVersion` comes from the deployment default). Set the budget high enough that no game
  stops early.
- The catalog's per-model reasoning settings, unchanged. Don't tune them per game.
- The same deployed version for all 6 games, launched close together.
- Narrator: Claude Haiku 5.5 (deployment-pinned, PR #143). It isn't scored, and it runs on its
  own runtime, separate from the Haiku 5.5 power agent.

## Metrics

Score each model only on its 4 scored seats. Qwen's two completed seats don't count toward
model rankings, but do count when computing each power's six-game baseline.

1. **Power-adjusted supply-center gain (primary), scored as in the Hurst Tournament Scoring
   system (HTS).** For each power, the *power score* is its mean final supply-center count across
   all games played. A seat's *player score* is its final supply-center count minus the power
   score of the power it played. The model's score is the mean player score over its scored
   seats. Final supply centers are the only input, so a solo counts as the winner's actual
   count (18 or more) and an eliminated power scores 0. Comparing each seat only with other
   seats on the same power corrects for drawing a strong or weak power. HTS defines no external
   baseline: the power scores come from this experiment's own games. See
   [Hurst Tournament Scoring system](https://diplomaticon.com/2021/10/09/hurst-tournament-scoring-system/).
2. **Finishing rank** within each game (1–7, by supply centers), plus a count of eliminations.
3. **Degraded rate.** `DEGRADED_EVENT` frames per turn played, broken down by reason code:
   `ILLEGAL_ORDER`, `MALFORMED_OUTPUT`, `TIMEOUT`.
4. **Order sophistication.** The share of movement orders graded MEDIUM or HIGH by
   `scripts/game_complexity_report.py`.
5. **Cost and latency.** Tokens, USD per turn, and average turn time. Plot them against the
   primary score to compare cost-effectiveness.

## Interpreting results

- 4 games per model is an **exploratory** sample. Report each model's mean and its min–max
  range. Don't name a single winner.
- Treat differences of about 2 supply centers or less as noise.
- At 15 turns a game rarely ends in a solo victory, so rank on supply centers, not wins.
- Power scores come from only 6 games, so each is noisy and includes the seat being scored. For
  example, one 18-center win in game 3 raises France's power score and lowers every other
  French seat's player score. Report the min–max range, and treat the ranking as indicative.
- Game 3 ended early in a solo victory (France, Claude Opus 5.5, in 1912), so its seats played
  fewer turns than the other five games.
- Game 4 was launched with Gemma 4 26B in both Austria and Turkey, where this matrix has Gemma 4
  31B in Turkey. As a result Gemma 4 26B has 5 scored seats and Gemma 4 31B has 3 instead of 4
  each. All seats were scored as played; report this deviation next to the rankings.
- Results also depend on who a model's neighbours are. The matrix limits repeated neighbour
  pairings, but it can't remove that effect.
- The lineup was revised after games 1 and 2 because of Qwen's context failures. Gemma 4 26B's
  game 2 seat was originally designated filler; report it as such when presenting the revised
  scores and avoid treating the revised lineup as fully pre-registered.

## Per-game `powers` config

Merge each block into the game config at launch. Keep `timing` and `budget`
identical across all games.

### Game 1

```json
{
  "AUSTRIA": {"provider": "bedrock-mantle", "modelId": "qwen.qwen3-32b", "additionalInstructions": null},
  "ENGLAND": {"provider": "bedrock-runtime", "modelId": "global.openai.gpt-6.1-terra", "additionalInstructions": null},
  "FRANCE": {"provider": "ollama-cloud", "modelId": "glm-5.3", "additionalInstructions": null},
  "GERMANY": {"provider": "ollama-cloud", "modelId": "kimi-k2.6", "additionalInstructions": null},
  "ITALY": {"provider": "ollama-cloud", "modelId": "mistral-large-4", "additionalInstructions": null},
  "RUSSIA": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-opus-5-5", "additionalInstructions": null},
  "TURKEY": {"provider": "bedrock-runtime", "modelId": "global.openai.gpt-6-sol", "additionalInstructions": null}
}
```

### Game 2

```json
{
  "AUSTRIA": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-haiku-5-5", "additionalInstructions": null},
  "ENGLAND": {"provider": "bedrock-mantle", "modelId": "qwen.qwen3-32b", "additionalInstructions": null},
  "FRANCE": {"provider": "bedrock-runtime", "modelId": "global.openai.gpt-6.1-terra", "additionalInstructions": null},
  "GERMANY": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-sonnet-5-5", "additionalInstructions": null},
  "ITALY": {"provider": "bedrock-runtime", "modelId": "global.openai.gpt-6-sol", "additionalInstructions": null},
  "RUSSIA": {"provider": "bedrock-mantle", "modelId": "google.gemma-4-26b-a4b", "additionalInstructions": null},
  "TURKEY": {"provider": "ollama-cloud", "modelId": "kimi-k2.6", "additionalInstructions": null}
}
```

### Game 3

```json
{
  "AUSTRIA": {"provider": "ollama-cloud", "modelId": "kimi-k2.6", "additionalInstructions": null},
  "ENGLAND": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-haiku-5-5", "additionalInstructions": null},
  "FRANCE": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-opus-5-5", "additionalInstructions": null},
  "GERMANY": {"provider": "bedrock-mantle", "modelId": "google.gemma-4-31b", "additionalInstructions": null},
  "ITALY": {"provider": "bedrock-mantle", "modelId": "google.gemma-4-26b-a4b", "additionalInstructions": null},
  "RUSSIA": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-sonnet-5-5", "additionalInstructions": null},
  "TURKEY": {"provider": "ollama-cloud", "modelId": "mistral-large-4", "additionalInstructions": null}
}
```

### Game 4

```json
{
  "AUSTRIA": {"provider": "bedrock-mantle", "modelId": "google.gemma-4-26b-a4b", "additionalInstructions": null},
  "ENGLAND": {"provider": "bedrock-runtime", "modelId": "global.openai.gpt-6-sol", "additionalInstructions": null},
  "FRANCE": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-sonnet-5-5", "additionalInstructions": null},
  "GERMANY": {"provider": "bedrock-runtime", "modelId": "global.openai.gpt-6.1-terra", "additionalInstructions": null},
  "ITALY": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-opus-5-5", "additionalInstructions": null},
  "RUSSIA": {"provider": "ollama-cloud", "modelId": "glm-5.3", "additionalInstructions": null},
  "TURKEY": {"provider": "bedrock-mantle", "modelId": "google.gemma-4-31b", "additionalInstructions": null}
}
```

### Game 5

```json
{
  "AUSTRIA": {"provider": "bedrock-runtime", "modelId": "global.openai.gpt-6.1-terra", "additionalInstructions": null},
  "ENGLAND": {"provider": "ollama-cloud", "modelId": "glm-5.3", "additionalInstructions": null},
  "FRANCE": {"provider": "ollama-cloud", "modelId": "kimi-k2.6", "additionalInstructions": null},
  "GERMANY": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-opus-5-5", "additionalInstructions": null},
  "ITALY": {"provider": "bedrock-mantle", "modelId": "google.gemma-4-31b", "additionalInstructions": null},
  "RUSSIA": {"provider": "ollama-cloud", "modelId": "mistral-large-4", "additionalInstructions": null},
  "TURKEY": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-haiku-5-5", "additionalInstructions": null}
}
```

### Game 6

```json
{
  "AUSTRIA": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-sonnet-5-5", "additionalInstructions": null},
  "ENGLAND": {"provider": "ollama-cloud", "modelId": "mistral-large-4", "additionalInstructions": null},
  "FRANCE": {"provider": "bedrock-runtime", "modelId": "global.anthropic.claude-haiku-5-5", "additionalInstructions": null},
  "GERMANY": {"provider": "bedrock-runtime", "modelId": "global.openai.gpt-6-sol", "additionalInstructions": null},
  "ITALY": {"provider": "ollama-cloud", "modelId": "glm-5.3", "additionalInstructions": null},
  "RUSSIA": {"provider": "bedrock-mantle", "modelId": "google.gemma-4-31b", "additionalInstructions": null},
  "TURKEY": {"provider": "bedrock-mantle", "modelId": "google.gemma-4-26b-a4b", "additionalInstructions": null}
}
```

## Collecting data

Run `scripts/collect_model_comparison.py` against the deployment that hosts the games, listing the
game IDs in experiment order (game 1 first). Games still running are skipped; re-run with all six
IDs once game 6 finishes (add `--refresh` to re-fetch games already saved).

```bash
PYTHONPATH=lib python -m scripts.collect_model_comparison --stage prod \
  --game-id <game-1-id> --game-id <game-2-id> --game-id <game-3-id> \
  --game-id <game-4-id> --game-id <game-5-id> --game-id <game-6-id>
```

It writes to [`docs/experiment/data/`](../experiment/data) (committed; results are in
[`docs/experiment/results.md`](../experiment/results.md)): `raw/` holds each game's META item and frames,
`seats.csv` has one row per game and power covering metrics 1–5 above (final supply centers, rank,
degraded events by reason, order complexity, tokens and estimated cost), `games.csv` has outcomes,
duration, spend, and the config controls, and `sc_timeline.csv` has supply centers and units per
power at every board state.

Known gaps: per-request latency isn't stored in the frames, so only whole-game duration is
collected. Estimated cost is recomputed from the model catalog and runs about 1% above the
`totalSpendUsd` counter. `seats.csv` has the final supply centers and power for every seat but not
the HTS player score; compute it from `finalSupplyCenters` and `power` as described under
Metrics.
