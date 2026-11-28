# Can LLMs master a strategy board game?

Rumors have it that AGI is just around the corner. Is it true? Are Large Language Models capable of mastering a complex strategy board game? Can they combine the required long-term strategic thinking with creative problem solving? And what about social interactions? To find out, I brought back a board game from the 60's and let 11 LLMs play.

## Introduction

Diplomacy is a classic strategy board game. It was first released in 1959 and set Europe in 1901 with seven powers - Austria, England, France, Germany, Italy, Russia and Turkey - lined up against each other. Unlike most strategy games, it is not a "war game" in the traditional sense; it is a social and psychological game where social skills like negotiation and persuasion are as equally important as moving the pieces on the board.

Compared to other games a few things stand out:
- Simple mechanics: All units have the same strength. Every unit moves one field per phase. To win a battle units must provide each other with offensive or defensive support. 2 attackers beat 1 defender, 3 defenders beat 2 attackers and so on. You can have as many units as you control supply centers.
- Negotiations: Before orders are submitted the powers negotiate. New alliances are forged, others are broken. 
- Zero luck: No dice means no randomness. Fate depends on negotiation, and on whether your alliance partners end up doing what they promised. 
- Simultaneous movement: Unlike classical games such as Risk or Civilization, everything happens in parallel. All orders are written down, revealed and resolved at the same time. 

To win, a player must master both the Social Game - the art of forging and breaking alliances - and the Board Game - the science of optimally moving the pieces on the map. The game is not won on the Board as no power is strong enough to get the upper hand without the help of others.  

For an LLM-Based AI Agent this is a complex challenge. Can a model combine the mastery of short and long-term Board Game mechanics with the soft-skills required to build and betray alliances? To betray before being betrayed? It will require short, medium and long term strategy together with flawless tactical execution. Mastering the simple game mechanics is not simple, and a single wrong move can destroy an entire game.

So, who will win? Will it be one of the expensive frontier models like GPT-6 Sol or Claude Opus 5.5, or will a dark-horse emerge?

## Experimental Design

The experiment involved using AI at several levels, and can be framed as "using Agentic AI to develop a software solution that uses a modern Agentic AI framework to allow several Agents to play a strategic board game against each other". 

The game itself was developed as an AWS cloud-native application using Amazon Bedrock Agent Core for managing the agents and Step Functions to manage the overall game-flow. At the core of the solution is an abandoned Python library ([PyDIP](https://github.com/taparkins/pydip)) which performs the resolution of all the submitted orders according to the rules of the game. It is deterministic, and without AI involvement.

11 models were called upon to play each other across 6 games of up to 15 years. Each game was crafted to have a balanced set of powers (based on their tier). Across games each model should have the opportunity to play different powers as some powers are traditionally seen as strong and others as weaker - primarily based on the position on the map. 

The models were picked to get a mix of commercial frontier models (Anthropic, OpenAI), open frontier models (Mistral, Moonshot, Z.AI) and smaller open models (25B-35B range). All models were available on Amazon Bedrock (including Bedrock Mantle) or Ollama Cloud. The extreme-frontier models (Claude Fable and GPT-6 Astra) were excluded in this round due to expected high cost. Poor game compatibility put some candidates out of the race before it started: GPT-OSS 120B was disqualified due to poor tool use capabilities causing excessive retries and Grok 4.7 was disqualified due to frequent timeouts. Qwen3 32B was left out after two games as the 32k context proved too limiting.

Early tests showed that all models knew the basics of the game without any instructions — the game is old, and its rules were likely part of the training data — but some models had a 'faded memory' so it was decided to provide all models with a comprehensive system prompt which included the rules of the game as well as an adjacency map telling the models which provinces are adjacent to each other. The models were not told that the game would terminate after 15 years if there was no winner. 

The agent framework was configured to keep the previous 5 years of agent interaction in context, beyond that only an agent-written per-phase diary was kept. The models were configured to use medium (or similar) thinking effort where this was configurable. 

To make the game exciting for an end-user watching there is also the Narrator which will create a summary of each game at the beginning of a turn, commenting on the action and predicting what is up next!

### The contenders

- **Claude**
  - Anthropic Claude Opus 5.5: Frontier-High, Amazon Bedrock
  - Anthropic Claude Sonnet 5.5: Frontier-Medium, Amazon Bedrock
  - Anthropic Claude Haiku 5.5: Mid, Amazon Bedrock
- **GPT**
  - OpenAI GPT-6 Sol: Frontier-High, Amazon Bedrock
  - OpenAI GPT-6.1 Terra: Frontier-Medium, Amazon Bedrock
- **Google**
  - Google Gemma 4 31B: Small, Amazon Bedrock (Mantle)
  - Google Gemma 4 26B A4B: Small, Amazon Bedrock (Mantle)
- **Others**
  - Mistral Large 4: Mid, Ollama Cloud
  - Moonshot Kimi K2.6: Mid, Ollama Cloud
  - Z.AI GLM-5.3: Mid, Ollama Cloud
  - Qwen3 32B: Small, Amazon Bedrock (Mantle)

### Model assignments

| Power | Game 1 | Game 2 | Game 3 | Game 4 | Game 5 | Game 6 |
|---|---|---|---|---|---|---|
| *Austria* | Qwen3 32B | Claude Haiku 5.5 | Kimi K2.6 | Gemma 4 26B A4B | GPT-6.1 Terra | Claude Sonnet 5.5 |
| *England* | GPT-6.1 Terra | Qwen3 32B | Claude Haiku 5.5 | GPT-6 Sol | GLM-5.3 | Mistral Large 4 |
| *France* | GLM-5.3 | GPT-6.1 Terra | Claude Opus 5.5 | Claude Sonnet 5.5 | Kimi K2.6 | Claude Haiku 5.5 |
| *Germany* | Kimi K2.6 | Claude Sonnet 5.5 | Gemma 4 31B | GPT-6.1 Terra | Claude Opus 5.5 | GPT-6 Sol |
| *Italy* | Mistral Large 4 | GPT-6 Sol | Gemma 4 26B A4B | Claude Opus 5.5 | Gemma 4 31B | GLM-5.3 |
| *Russia* | Claude Opus 5.5 | Gemma 4 26B A4B | Claude Sonnet 5.5 | GLM-5.3 | Mistral Large 4 | Gemma 4 31B |
| *Turkey* | GPT-6 Sol | Kimi K2.6 | Mistral Large 4 | Gemma 4 26B A4B | Claude Haiku 5.5 | Gemma 4 26B A4B |

Notes: Qwen3 32B was dropped on purpose after two games due to poor performance. Gemma 4 31B and 26B have uneven seat counts because game 4 was launched with the wrong Gemma in Turkey.

## Results

The games were played over the course of a few days, reducing the risk of any model drift. Except for Game 3, which led to a solo victory for France, all other games ran into the time limitation of 15 years.

### Final supply centers

The final supply-center count per power (🏆 = winner (most SCs at the end of the game), - = eliminated) provides an overview of how the games ran.

| Power | Game 1 | Game 2 | Game 3 | Game 4 | Game 5 | Game 6 | Avg |
|---|---|---|---|---|---|---|---|
| *Austria* | - | 4 | 1 | - | **13** 🏆 | - | 3.00 |
| *England* | **10** 🏆 | 4 | 4 | 8 | 8 | 2 | 6.00 |
| *France* | 5 | **11** 🏆 | **18** 🏆 | - | 7 | 5 | 7.67 |
| *Germany* | - | - | 2 | 7 | 2 | 8 | 3.17 |
| *Italy* | 5 | 9 | - | **12** 🏆 | 4 | **10** 🏆 | 6.67 |
| *Russia* | 9 | 1 | 5 | 7 | - | 8 | 5.00 |
| *Turkey* | 5 | 5 | 4 | - | - | 1 | 2.50 |

### Power-adjusted scoring

To find out which model is the best we need to look at different possible ways of measuring strength. The easiest metric is to see how many supply centers a power gains (or loses) during a game. (All powers start with 3 supply centers, except Russia, which starts with 4.). This metric does not take into consideration that some powers, on average, have an advantage over others, primarily based on the location on the map. It is easier to play if your back is covered by the sea or the edge of the map, than being in the middle, with competing powers on three or four sides.

One approach to compensate for this is the [Hurst Tournament Scoring system](https://diplomaticon.com/2021/10/09/hurst-tournament-scoring-system/). It defines a seats as its final SC minus the mean final SC of its power across all six games. A model's score is the mean over its seat's scores.

Per-seat HTS scores by model and game (power in brackets). Mean is the HTS score per model. Baselines (mean final SC per power): Austria 3.00, England 6.00, France 7.67, Germany 3.17, Italy 6.67, Russia 5.00, Turkey 2.50.

| Model | Mean | Cost per seat | Game 1 | Game 2 | Game 3 | Game 4 | Game 5 | Game 6 |
|---|---|---|---|---|---|---|---|---|
| *GPT-6.1 Terra* | +5.29 | $2.84 | +4.0 (ENG) | +3.3 (FRA) | – | +3.8 (GER) | +10.0 (AUS) | – |
| *Claude Opus 5.5* | +4.62 | $15.61 | +4.0 (RUS) | – | +10.3 (FRA) | +5.3 (ITA) | -1.2 (GER) | – |
| *GPT-6 Sol* | +2.92 | $5.80 | +2.5 (TUR) | +2.3 (ITA) | – | +2.0 (ENG) | – | +4.8 (GER) |
| *GLM-5.3* | +1.17 | $8.27 | -2.7 (FRA) | – | – | +2.0 (RUS) | +2.0 (ENG) | +3.3 (ITA) |
| *Gemma 4 31B* | -0.28 | $2.51 | – | – | -1.2 (GER) | – | -2.7 (ITA) | +3.0 (RUS) |
| *Kimi K2.6* | -0.83 | $4.50 | -3.2 (GER) | +2.5 (TUR) | -2.0 (AUS) | – | -0.7 (FRA) | – |
| *Claude Haiku 5.5* | -1.54 | $0.41 | – | +1.0 (AUS) | -2.0 (ENG) | – | -2.5 (TUR) | -2.7 (FRA) |
| *Mistral Large 4* | -2.29 | $2.25 | -1.7 (ITA) | – | +1.5 (TUR) | – | -5.0 (RUS) | -4.0 (ENG) |
| *Qwen3 32B* | -2.50 | $0.57 | -3.0 (AUS) | -2.0 (ENG) | – | – | – | – |
| *Claude Sonnet 5.5* | -3.46 | $5.31 | – | -3.2 (GER) | +0.0 (RUS) | -7.7 (FRA) | – | -3.0 (AUS) |
| *Gemma 4 26B A4B* | -3.53 | $2.12 | – | -4.0 (RUS) | -6.7 (ITA) | -3.0 (AUS), -2.5 (TUR) | – | -1.5 (TUR) |

*Example*: In Game 1 GPT-6.1 Terra, playing as England, ended up with 10 SC. England's average is 6.0 SC, hence the seat's score is +4.0.

## Discussion

### Model performance

Beyond the number of supply centers gained I defined some secondary metrics that attempt to get a better understanding of why models perform well (or not):
- *Order complexity*: To which extent is the model able to successfully orchestrate complex moves, combining forces of multiple units, either through convoys or offensive supports. Extra bonus for aligning moves with an ally. It says something about the model's ability to plan and execute complex activities.
- *Offensive vs. defensive orders*: This is the ratio between offensive action (moves and associated supports) and defensive action (hold and defensive support). Offensive moves require more creativity as the model has to define a goal (e.g. capture a supply center) and find a way to achieve it. The right defensive strategy is needed to avoid losing supply centers in the rear when all the units are on the attack.
- *Success rate*: Planning complex offensive action is good, but it only pays off when the orders go through as intended. Does a skirmish end as a victory, a tie or a defeat? A high success rate depends on a model's ability to take the opposing powers' expected moves into consideration when planning its own moves. 

#### Order complexity

Complexity measures how much an order depends on other units and powers. It is worked out from the submitted orders only, not from how the turn resolved.

- **SIMPLE (LOW):** an independent `MOVE` or `HOLD`. One unit acts alone, with no cross-power coordination.
- **MEDIUM:** a move that coordinates exactly two units of the same power. That is a `MOVE` with one `SUPPORT` (offensive or defensive), or a `CONVOY_MOVE` with one `CONVOY_TRANSPORT`.
- **HIGH:** either of these:
  - the move coordinates more than two units, such as a `MOVE` with two `SUPPORT`s, a `CONVOY_MOVE` with two or more `CONVOY_TRANSPORT`s, or a `SUPPORT` supporting another `SUPPORT`;
  - the move involves cross-power collaboration, meaning a unit of another power supports or convoys it, or a unit of its power supports or convoys another power's unit. A lone `MOVE` supported by a foreign unit is therefore HIGH.

Every order in a coordinated group gets the group's level. A move and its supports share one level, and so do a convoyed move and its convoy transports. A support of a default hold still counts as MEDIUM.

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

#### Offensive vs. Defensive
Share of each model's movement-phase orders by intent. OFFENSIVE orders move a
unit to a new location (`MOVE`, `CONVOY_MOVE`, `CONVOY_TRANSPORT`, support of a move). DEFENSIVE
orders keep a unit in place (`HOLD`, support of a hold).

| Model | Orders | OFFENSIVE | DEFENSIVE |
|---|---|---|---|
| Mistral Large 4 | 363 | 40% | 60% |
| GPT-6 Sol | 700 | 33% | 67% |
| GLM-5.3 | 804 | 30% | 70% |
| Claude Opus 5.5 | 724 | 29% | 71% |
| GPT-6.1 Terra | 863 | 29% | 71% |
| Qwen3 32B (unscored) | 139 | 28% | 72% |
| Kimi K2.6 | 498 | 25% | 75% |
| Claude Sonnet 5.5 | 393 | 23% | 77% |
| Gemma 4 31B | 371 | 16% | 84% |
| Gemma 4 26B | 325 | 13% | 87% |
| Claude Haiku 5.5 | 438 | 7% | 93% |

#### Move success rate

Share of each model's moves (`MOVE` and `CONVOY_MOVE`) that succeeded, by the complexity of the
move group, with succeeded/total in brackets. System-default orders are excluded. Rows are in the
same order as the table above. HIGH moves are rare, because most HIGH orders are supports, so
read those cells with care.

| Model | SIMPLE | MEDIUM | HIGH | All moves |
|---|---|---|---|---|
| Claude Haiku 5.5 | 83% (24/29) | 100% (1/1) | – | 83% (25/30) |
| GPT-6 Sol | 79% (144/183) | 83% (15/18) | 100% (3/3) | 79% (162/204) |
| Claude Opus 5.5 | 74% (91/123) | 89% (16/18) | 100% (12/12) | 78% (119/153) |
| Mistral Large 4 | 77% (92/120) | 23% (3/13) | 50% (1/2) | 71% (96/135) |
| GPT-6.1 Terra | 68% (105/155) | 81% (25/31) | 72% (13/18) | 70% (143/204) |
| Kimi K2.6 | 70% (50/71) | 52% (13/25) | 100% (1/1) | 66% (64/97) |
| GLM-5.3 | 61% (63/103) | 65% (26/40) | 42% (11/26) | 59% (100/169) |
| Gemma 4 26B | 56% (22/39) | 100% (1/1) | – | 57% (23/40) |
| Claude Sonnet 5.5 | 53% (32/60) | 64% (7/11) | 67% (2/3) | 55% (41/74) |
| Gemma 4 31B | 45% (20/44) | 67% (2/3) | 43% (3/7) | 46% (25/54) |
| Qwen3 32B (unscored) | 19% (6/32) | 0% (0/2) | – | 18% (6/34) |

**Lesson 1**: AI Agents are able to play complex board games like Diplomacy. The good models genuinely master the game, playing it much like humans would. Poor models only barely handle the basics, and often end up with a high degree of defensive moves as they lack the creativity to play the offensive game.

A successful model combines a high degree of high or medium complexity orders (>30%) with a high move success rate (>70%). GPT-6.1 Terra, Claude Opus 5.5 and GPT-6 Sol all are very similar in those metrics. A disappointing outlier was Claude Sonnet 5.5, which had a promising 34% of high or medium complexity orders, but where a meager 55% move success rate led to the second-to-last spot. 

Further research should go into investigating how the thinking effort impacts game performance. Documentation is scarce. Trial and error seems to be the name of the game.

### Cost analysis

Playing Diplomacy with 7 powers and a narrator and paying by the token via ordinary API pricing is prohibitively expensive. Combined, the 6 games came to about $200 in tokens, plus change for the AWS cloud-native services. The cheapest game was $24, the most expensive one stopped at $42.

The biggest cost driver is input tokens. Most models end up with an average context size of 75'000 to 150'000 tokens. With 150 to 200 calls per game, that means that some models consume more than 25 million input tokens per game. The $42-game consumed more than 126 million input tokens! Luckily, about 90% are cached, reducing the bill substantially. Output tokens on the other hand are less of an issue with between 20'000 and 200'000 tokens, per power, per game.

**Lesson 2**: Agentic AI is expensive. Combining a large context size with frequent agent calls turns out to be costly, something that caching only partially offsets.

*Post evaluation I did look into this in-depth, and uncovered several issues with how the messages were sent to each agent. The board state was provided to the agents too frequently, and the context was filled with duplicated information. This was made worse as the state was provided as JSON rather than plain text which further drove up the token usage. After fixing those issues the input token usage was reduced with about 30%. Games were not re-run.*

### Other observations

* This experiment was a small one. Statistically significant results would require more data. Furthermore, the results are tainted by the fact that some models are really poor performers. Powers neighbouring a weak power will immediately benefit from it, and this could have skewed the results in my experiment. The effect probably explains why Italy was such a strong power in the game: Italy has a lot of neighbours, which in a normal game is a disadvantage, but if on average two of these are poor performers, it will open up the game, and the disadvantage quickly turns into an advantage.

* Playing only strong models will likely change the dynamics of the game significantly. It will make it harder to conquer through a solid Board Game alone, and a good diplomatic game will be critical.

* OpenAI has policies in place that at times block the requests as a policy violation -- during development it was frequently seen when asking for a diary entry when an OpenAI model played Russia. One can only speculate why.

## Conclusion
 
The winner is GPT-6.1 Terra. It has the highest score and with a cost that is only about 1/5th of the runner-up, Claude Opus 5.5 it is impressive. Opus 5.5 on the other hand was the only model that managed to secure a solo victory as it won Game 3 as France after 12 years. It is genuinely exciting to see how the frontier models are able to play the game as it was thought to be played - game-play that combines a smart Social Game with an advanced Board Game. Long-term planning, alliances, backstabbing; they can do it all.

At the other end of the scale the smaller models are disappointing. More often than not the models take part in the initial 1901 land-grab, but beyond that they turn passive, not able to make any coherent offensive moves.

More experiments ahead? I am still interested in seeing how X.AI Grok and DeepSeek V4.1 perform. Also - can a human beat the frontier models?

## References

* Source code is available on GitHub (https://github.com/larsll/diplomacy-agentic)
* Results from the experiment are available on GitHub Pages (...)