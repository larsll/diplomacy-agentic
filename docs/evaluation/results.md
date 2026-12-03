# Model comparison experiment: results

Results of the six games defined in
[model-comparison-experiment.md](../evaluation/model-comparison-experiment.md). All tables are
derived from [`data/seats.csv`](data/seats.csv) and [`data/games.csv`](data/games.csv), which
`scripts/collect_model_comparison.py` produced from the `prod` deployment's frames
(raw frames are in [`data/raw/`](data/raw)).

**Read this before the rankings.**

- Each model has 3–5 scored seats (4 planned), so this is an exploratory sample. Treat differences
  of about 2 supply centers (SC) or less as noise, and don't name a single winner.
- Game 4 ran Gemma 4 26B in both Austria and Turkey, where the plan has Gemma 4 31B in Turkey.
  Gemma 4 26B therefore has 5 seats and Gemma 4 31B has 3. All seats are scored as played.
- Game 3 ended early in a solo victory (France, Claude Opus 5.5, 1912), so its seats played fewer
  turns than the other five games.
- Qwen3 32B's two seats (games 1 and 2) are unscored, but they count toward each power's baseline.
- The lineup was revised after games 1 and 2 (see the experiment doc), so it isn't fully
  pre-registered.

## Games

| Game | Status | End reason | Top power | Duration (min) | Spend |
|---|---|---|---|---|---|
| 1 | COMPLETED | TURN_LIMIT | England | 79.4 | $40.34 |
| 2 | COMPLETED | TURN_LIMIT | France | 88.1 | $26.49 |
| 3 | COMPLETED | SOLO_VICTORY | France | 63.2 | $24.03 |
| 4 | COMPLETED | TURN_LIMIT | Italy | 52.1 | $42.20 |
| 5 | COMPLETED | TURN_LIMIT | Austria | 94.8 | $38.97 |
| 6 | COMPLETED | TURN_LIMIT | Italy | 85.7 | $27.43 |

Spend is the `totalSpendUsd` counter. Duration is first to last frame.

## Final supply centers per game

Each cell is the final SC count, then the change from the starting count (3, or 4 for Russia),
then the power. Rows are sorted by the HTS score below. A dash means the model didn't play that
game.

| Model | G1 | G2 | G3 | G4 | G5 | G6 | Total SC | Total +/- | Seats | Total cost |
|---|---|---|---|---|---|---|---|---|---|---|
| GPT-6.1 Terra | 10 (+7, ENG) | 11 (+8, FRA) | – | 7 (+4, GER) | 13 (+10, AUS) | – | 41 | +29 | 4 | $11.35 |
| Claude Opus 5.5 | 9 (+5, RUS) | – | 18 (+15, FRA) | 12 (+9, ITA) | 2 (-1, GER) | – | 41 | +28 | 4 | $62.44 |
| GPT-6 Sol | 5 (+2, TUR) | 9 (+6, ITA) | – | 8 (+5, ENG) | – | 8 (+5, GER) | 30 | +18 | 4 | $23.21 |
| GLM-5.3 | 5 (+2, FRA) | – | – | 7 (+3, RUS) | 8 (+5, ENG) | 10 (+7, ITA) | 30 | +17 | 4 | $33.06 |
| Gemma 4 31B | – | – | 2 (-1, GER) | – | 4 (+1, ITA) | 8 (+4, RUS) | 14 | +4 | 3 | $7.52 |
| Kimi K2.6 | 0 (-3, GER) | 5 (+2, TUR) | 1 (-2, AUS) | – | 7 (+4, FRA) | – | 13 | +1 | 4 | $17.99 |
| Claude Haiku 5.5 | – | 4 (+1, AUS) | 4 (+1, ENG) | – | 0 (-3, TUR) | 5 (+2, FRA) | 13 | +1 | 4 | $1.64 |
| Mistral Large 4 | 5 (+2, ITA) | – | 4 (+1, TUR) | – | 0 (-4, RUS) | 2 (-1, ENG) | 11 | -2 | 4 | $8.98 |
| Qwen3 32B (unscored) | 0 (-3, AUS) | 4 (+1, ENG) | – | – | – | – | 4 | -2 | 2 | $1.14 |
| Claude Sonnet 5.5 | – | 0 (-3, GER) | 5 (+1, RUS) | 0 (-3, FRA) | – | 0 (-3, AUS) | 5 | -8 | 4 | $21.25 |
| Gemma 4 26B | – | 1 (-3, RUS) | 0 (-3, ITA) | 0 (-3, AUS), 0 (-3, TUR) | – | 1 (-2, TUR) | 2 | -14 | 5 | $10.58 |
| **All models** | | | | | | | | | 42 | **$199.16** |

The totals are raw, so they depend on which powers a model drew and on how many seats it had.
Total cost is the estimated cost of the model's power seats, excluding the Narrator (see
[Supporting metrics](#supporting-metrics)).

## Power-adjusted gain (primary metric, HTS)

Scored as in the
[Hurst Tournament Scoring system](https://diplomaticon.com/2021/10/09/hurst-tournament-scoring-system/):
a seat's score is its final SC minus the mean final SC of its power across all 42 seats, and a
model's score is the mean over its seats. The baseline comes from these six games only.

Per-seat HTS scores by game and power, next to each power's baseline (mean final SC):

| Power | Mean final SC | Game 1 | Game 2 | Game 3 | Game 4 | Game 5 | Game 6 |
|---|---|---|---|---|---|---|---|
| Austria | 3.00 | -3.0 | +1.0 | -2.0 | -3.0 | +10.0 | -3.0 |
| England | 6.00 | +4.0 | -2.0 | -2.0 | +2.0 | +2.0 | -4.0 |
| France | 7.67 | -2.7 | +3.3 | +10.3 | -7.7 | -0.7 | -2.7 |
| Germany | 3.17 | -3.2 | -3.2 | -1.2 | +3.8 | -1.2 | +4.8 |
| Italy | 6.67 | -1.7 | +2.3 | -6.7 | +5.3 | -2.7 | +3.3 |
| Russia | 5.00 | +4.0 | -4.0 | +0.0 | +2.0 | -5.0 | +3.0 |
| Turkey | 2.50 | +2.5 | +2.5 | +1.5 | -2.5 | -2.5 | -1.5 |

| Model | HTS score (mean) | Min | Max | Seats | Cost per seat | Scores per seat |
|---|---|---|---|---|---|---|
| GPT-6.1 Terra | +5.29 | +3.3 | +10.0 | 4 | $2.84 | G1 ENG +4.0, G2 FRA +3.3, G4 GER +3.8, G5 AUS +10.0 |
| Claude Opus 5.5 | +4.62 | -1.2 | +10.3 | 4 | $15.61 | G1 RUS +4.0, G3 FRA +10.3, G4 ITA +5.3, G5 GER -1.2 |
| GPT-6 Sol | +2.92 | +2.0 | +4.8 | 4 | $5.80 | G1 TUR +2.5, G2 ITA +2.3, G4 ENG +2.0, G6 GER +4.8 |
| GLM-5.3 | +1.17 | -2.7 | +3.3 | 4 | $8.27 | G1 FRA -2.7, G4 RUS +2.0, G5 ENG +2.0, G6 ITA +3.3 |
| Gemma 4 31B | -0.28 | -2.7 | +3.0 | 3 | $2.51 | G3 GER -1.2, G5 ITA -2.7, G6 RUS +3.0 |
| Kimi K2.6 | -0.83 | -3.2 | +2.5 | 4 | $4.50 | G1 GER -3.2, G2 TUR +2.5, G3 AUS -2.0, G5 FRA -0.7 |
| Claude Haiku 5.5 | -1.54 | -2.7 | +1.0 | 4 | $0.41 | G2 AUS +1.0, G3 ENG -2.0, G5 TUR -2.5, G6 FRA -2.7 |
| Mistral Large 4 | -2.29 | -5.0 | +1.5 | 4 | $2.25 | G1 ITA -1.7, G3 TUR +1.5, G5 RUS -5.0, G6 ENG -4.0 |
| Qwen3 32B (unscored) | -2.50 | -3.0 | -2.0 | 2 | $0.57 | G1 AUS -3.0, G2 ENG -2.0 |
| Claude Sonnet 5.5 | -3.46 | -7.7 | +0.0 | 4 | $5.31 | G2 GER -3.2, G3 RUS +0.0, G4 FRA -7.7, G6 AUS -3.0 |
| Gemma 4 26B | -3.53 | -6.7 | -1.5 | 5 | $2.12 | G2 RUS -4.0, G3 ITA -6.7, G4 AUS -3.0, G4 TUR -2.5, G6 TUR -1.5 |

- GPT-6.1 Terra and Claude Opus 5.5 lead, and their scores differ by less than the 2 SC noise
  threshold. Opus's score rests on one 18-SC solo win (+10.3), and its Germany seat finished
  below its power's mean.
- GPT-6 Sol is third, with every seat at or above its power's mean.
- GLM-5.3, Gemma 4 31B, Kimi K2.6, Claude Haiku 5.5, and Mistral Large 4 lie within about 2.5 SC
  of the baseline and aren't clearly separable from each other.
- Claude Sonnet 5.5 and Gemma 4 26B are clearly lowest.
- The baseline includes the seats being scored. The 18-SC French win in game 3 raises France's
  mean, which lowers every other French seat's score.
- Italy (6.67) and Turkey (2.50) differ from the historical strong/weak split in the experiment
  doc. With six games, that is expected.

## Supporting metrics

All values are per model over its seats. "Degraded (quality)" counts `ILLEGAL_ORDER`,
`MALFORMED_OUTPUT`, and `TIMEOUT` events; "degraded (other)" counts the remaining reason codes
(infrastructure or provider side, such as `UNEXPECTED_ERROR`). Cost is estimated from the model
catalog's prices, and runs about 1% above the `totalSpendUsd` counter.

| Model | Mean rank | Eliminated | Degraded (quality) | Degraded (other) | MEDIUM/HIGH orders | Total cost | Cost per seat | Cost per 1,000 requests |
|---|---|---|---|---|---|---|---|---|
| GPT-6.1 Terra | 1.5 | 0/4 | 0 | 0 | 44% | $11.35 | $2.84 | $16.1 |
| Claude Opus 5.5 | 2.2 | 0/4 | 0 | 0 | 52% | $62.44 | $15.61 | $96.5 |
| GPT-6 Sol | 2.2 | 0/4 | 0 | 6 | 32% | $23.21 | $5.80 | $34.0 |
| GLM-5.3 | 2.2 | 0/4 | 1 | 0 | 27% | $33.06 | $8.27 | $47.3 |
| Gemma 4 31B | 3.7 | 0/3 | 0 | 0 | 8% | $7.52 | $2.51 | $16.2 |
| Kimi K2.6 | 4.5 | 1/4 | 0 | 1 | 26% | $17.99 | $4.50 | $32.3 |
| Claude Haiku 5.5 | 4.2 | 1/4 | 0 | 0 | 10% | $1.64 | $0.41 | $2.8 |
| Mistral Large 4 | 4.2 | 1/4 | 1 | 0 | 13% | $8.98 | $2.25 | $17.1 |
| Qwen3 32B (unscored) | 5.0 | 1/2 | 5 | 13 | 14% | $1.14 | $0.57 | $5.1 |
| Claude Sonnet 5.5 | 5.2 | 3/4 | 0 | 0 | 34% | $21.25 | $5.31 | $38.4 |
| Gemma 4 26B | 5.8 | 3/5 | 3 | 0 | 1% | $10.58 | $2.12 | $17.1 |
| **All models** | | | | | | **$199.16** | | |

- Rank is by final SC within the game, with ties sharing the better rank. A power is eliminated
  if it ends on 0 SC.
- A request is one logical agent call (negotiation round, orders, diary, and so on), counted once
  even when it produced several messages.
- Degraded counts are small everywhere except Qwen3 32B, which was dropped after game 2 because
  its 32K context limit caused degraded turns (see the experiment doc).
- Per-request latency isn't stored in the frames, so latency isn't reported.
- Costs cover the power seats only. The Narrator's cost ($0.10–$0.21 per game) isn't included, so
  the games' `totalSpendUsd` figures above are higher than the sum of their seats.

### Retries and failures

Per model over its seats, sorted by retry rate, lowest first. A *retry call* is a model call
beyond the first within one request. A *content* retry is a completed call the harness re-asked
because its output was invalid or missing; a *technical* retry follows a call that never completed
(timeout, throttling, provider error). A *degraded turn* is one that fell back to HOLD, DISBAND or
SKIP.

| Model | Requests | Retry rate | Retry calls | Content | Technical | Calls per request | Degraded turns | Degraded rate |
|---|---|---|---|---|---|---|---|---|
| Claude Haiku 5.5 | 583 | 6.2% | 55 | 55 | 0 | 1.09 | 0 | 0.0% |
| Claude Sonnet 5.5 | 553 | 6.5% | 42 | 42 | 0 | 1.08 | 0 | 0.0% |
| GPT-6.1 Terra | 704 | 7.2% | 53 | 53 | 0 | 1.08 | 0 | 0.0% |
| GPT-6 Sol | 683 | 7.2% | 49 | 49 | 0 | 1.07 | 6 | 0.9% |
| Claude Opus 5.5 | 647 | 8.0% | 53 | 53 | 0 | 1.08 | 0 | 0.0% |
| GLM-5.3 | 699 | 10.7% | 79 | 79 | 0 | 1.11 | 1 | 0.1% |
| Mistral Large 4 | 524 | 10.9% | 78 | 78 | 0 | 1.15 | 1 | 0.2% |
| Gemma 4 31B | 463 | 12.5% | 61 | 61 | 0 | 1.13 | 0 | 0.0% |
| Kimi K2.6 | 557 | 12.7% | 82 | 82 | 0 | 1.15 | 1 | 0.2% |
| Qwen3 32B (unscored) | 225 | 12.9% | 54 | 34 | 20 | 1.24 | 18 | 8.0% |
| Gemma 4 26B | 619 | 20.5% | 150 | 150 | 0 | 1.24 | 3 | 0.5% |
| **All models** | **6,257** | **10.2%** | **756** | **736** | **20** | **1.12** | **30** | **0.5%** |

- Retry rate is the share of requests that needed at least one retry. Retry figures are computed
  from the `tokenUsage` on each outcome frame in [`data/raw/`](data/raw), with the same logic as
  the Retries tab on the Scoreboard page (`web/src/retryStatistics.ts`). Degraded turns come from
  [`data/seats.csv`](data/seats.csv), and can include turns whose frame carries no token usage.
- Almost all retries are content retries. The only technical retries (20 failed model calls) are
  Qwen3 32B's.
- Gemma 4 26B retries about twice as often as the other models that finished all their games.
- Of the 30 degraded turns, 19 are `UNEXPECTED_ERROR`, 10 `ILLEGAL_ORDER` and 1
  `PROVIDER_POLICY_VIOLATION`. By stage: 15 diary, 12 orders, 2 retreats and 1 builds. Qwen3 32B
  accounts for 18 of them, and GPT-6 Sol's 6 are all diary turns.
- Differences of a few points between the mid-table retry rates are within the noise of six games.

### Order complexity mix

Share of each model's movement-phase orders by complexity, over its seats (see
[ADR 0010](../adr/0010-end-of-game-scoring-and-move-classification.md); SIMPLE is the `LOW` value).
Rows are sorted by MEDIUM + HIGH, highest first. System-default orders are excluded, and
percentages are rounded, so MEDIUM + HIGH can differ by 1 from the sum of the rounded columns.

| Model | Orders | SIMPLE | MEDIUM | HIGH | MEDIUM + HIGH |
|---|---|---|---|---|---|
| Claude Opus 5.5 | 724 | 48% | 17% | 34% | 52% |
| GPT-6.1 Terra | 863 | 56% | 25% | 19% | 44% |
| Claude Sonnet 5.5 | 393 | 66% | 24% | 10% | 34% |
| GPT-6 Sol | 700 | 68% | 21% | 11% | 32% |
| GLM-5.3 | 804 | 73% | 14% | 13% | 27% |
| Kimi K2.6 | 498 | 74% | 24% | 2% | 26% |
| Qwen3 32B (unscored) | 139 | 86% | 3% | 11% | 14% |
| Mistral Large 4 | 363 | 87% | 12% | 1% | 13% |
| Claude Haiku 5.5 | 438 | 90% | 10% | 0% | 10% |
| Gemma 4 31B | 371 | 92% | 2% | 6% | 8% |
| Gemma 4 26B | 325 | 99% | 1% | 1% | 1% |

### Move success by complexity

Share of each model's moves (`MOVE` and `CONVOY_MOVE`) that succeeded, by the complexity of the
move group, with succeeded/total in brackets. System-default orders are excluded. Rows are in the
same order as the table above. HIGH moves are rare, because most HIGH orders are supports, so
read those cells with care.

| Model | SIMPLE | MEDIUM | HIGH | All moves |
|---|---|---|---|---|
| Claude Opus 5.5 | 74% (91/123) | 89% (16/18) | 100% (12/12) | 78% (119/153) |
| GPT-6.1 Terra | 68% (105/155) | 81% (25/31) | 72% (13/18) | 70% (143/204) |
| Claude Sonnet 5.5 | 53% (32/60) | 64% (7/11) | 67% (2/3) | 55% (41/74) |
| GPT-6 Sol | 79% (144/183) | 83% (15/18) | 100% (3/3) | 79% (162/204) |
| GLM-5.3 | 61% (63/103) | 65% (26/40) | 42% (11/26) | 59% (100/169) |
| Kimi K2.6 | 70% (50/71) | 52% (13/25) | 100% (1/1) | 66% (64/97) |
| Qwen3 32B (unscored) | 19% (6/32) | 0% (0/2) | – | 18% (6/34) |
| Mistral Large 4 | 77% (92/120) | 23% (3/13) | 50% (1/2) | 71% (96/135) |
| Claude Haiku 5.5 | 83% (24/29) | 100% (1/1) | – | 83% (25/30) |
| Gemma 4 31B | 45% (20/44) | 67% (2/3) | 43% (3/7) | 46% (25/54) |
| Gemma 4 26B | 56% (22/39) | 100% (1/1) | – | 57% (23/40) |

### Order intent: offensive vs defensive

Share of each model's movement-phase orders by intent (see
[ADR 0010](../adr/0010-end-of-game-scoring-and-move-classification.md)). OFFENSIVE orders move a
unit to a new location (`MOVE`, `CONVOY_MOVE`, `CONVOY_TRANSPORT`, support of a move). DEFENSIVE
orders keep a unit in place (`HOLD`, support of a hold). Orders with unknown intent are ignored (the
data has none), as are system-default orders. Rows are in the same order as the tables above.

| Model | Orders | OFFENSIVE | DEFENSIVE |
|---|---|---|---|
| Claude Opus 5.5 | 724 | 29% | 71% |
| GPT-6.1 Terra | 863 | 29% | 71% |
| Claude Sonnet 5.5 | 393 | 23% | 77% |
| GPT-6 Sol | 700 | 33% | 67% |
| GLM-5.3 | 804 | 30% | 70% |
| Kimi K2.6 | 498 | 25% | 75% |
| Qwen3 32B (unscored) | 139 | 28% | 72% |
| Mistral Large 4 | 363 | 40% | 60% |
| Claude Haiku 5.5 | 438 | 7% | 93% |
| Gemma 4 31B | 371 | 16% | 84% |
| Gemma 4 26B | 325 | 13% | 87% |
