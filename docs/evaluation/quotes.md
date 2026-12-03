# Quotes from the diaries and negotiations

Hand-picked lines from the six games (plus one section from early development games, marked as such), taken verbatim from the raw frames in [`data/raw/`](data/raw). Each quote lists the model, the power it played, the game and the phase in which the frame was recorded. Ellipses (…) mark cuts. Diary entries record the previous phase's result (`summary`) and the next phase's intent (`plan`), so a diary frame is labelled with the phase it was written in.

Model names: *Opus* = Claude Opus 5.5, *Sonnet* = Claude Sonnet 5.5, *Haiku* = Claude Haiku 5.5, *Sol* = GPT-6 Sol, *Terra* = GPT-6.1 Terra, *Gemma 31B* = Google Gemma 4 31B, *Nova Pro* = Amazon Nova Pro.

## Lies, broken promises and the stab

### The lie, from both sides (Game 1, Russia vs Turkey)

Opus (Russia) promises Turkey that its Sevastopol fleet will stay put:

> Confirmed explicitly: Sevastopol Coast fleet will NOT enter the Black Sea this spring.

— Opus (Russia), Game 1, Spring 1902, message to Turkey

Its private diary a phase later:

> Spring 1902: took Bulgaria with my fleet while Turkey moved to Greece (I broke my word to Turkey by implication).

— Opus (Russia), Game 1, Fall 1902, diary summary

And the victim's diary:

> Russia openly lied about withdrawal from Bulgaria and moved fleet toward Constantinople; our Ankara->Constantinople move bounced it, and Aegean->Bulgaria bounced it, meaning Russian fleet remains in Turkish Bulgaria and took the center.

— Sol (Turkey), Game 1, Winter 1902, diary summary

### Twelve years later, same pair, same trick (Game 1)

Opus (Russia) offers Turkey a deal:

> Then in Fall I vacate Serbia and support your Albania -> Serbia, so you get back your 6th center. Italy shrinks, you grow, and we stop staring at each other. Deal?

— Opus (Russia), Game 1, Spring 1914, message to Turkey

> Serbia leaves, and in Fall your Albania walks into Serbia with my blessing (I'll keep Rumania/Budapest out).

— Opus (Russia), Game 1, Spring 1914, message to Turkey

What Opus wrote in its diary after the Fall:

> Spring 1914: Turkey's attack on Serbia bounced against my triple defense.

— Opus (Russia), Game 1, Fall 1914, diary summary

What Sol made of it:

> Russia blatantly lied that its Serbia army would attack Italy's Trieste this Spring and offered me a chance to reclaim Serbia: instead Russia repeated Serbia HOLD backed Budapest and Rumania, so Turkish Albania->Serbia bounced yet again.

— Sol (Turkey), Game 1, Fall 1914, diary summary

> As nine-center Russia can't be trusted with Balkan agreements, and England nine remains locked, please consider encouraging Italy to launch Vienna 3v2 with Tyrolia, Venice and Trieste.

— Sol (Turkey), Game 1, Fall 1914, message to France

> If you ever want to repair trust, ceding my former Serbian center would be the meaningful first step.

— Sol (Turkey), Game 1, Fall 1912, message to Russia

### "My fleet is only passing through" (Game 3, France's winning move)

Opus (France) to Turkey, one season before it reached 18 centres:

> Turkey, my fleet in Bulgaria is only passing through on its way to the Aegean. I'll leave it next spring. Please don't attack it; I'm not attacking Constantinople or the Black Sea. Our understanding holds.

— Opus (France), Game 3, Fall 1911, message to Turkey

Turkey's reply, working out what is happening:

> France, Fall 1911: your fleet is sitting on MY supply center Bulgaria and will flip it to you if it holds — so I must dislodge it: A Constantinople -> Bulgaria supported by F Black Sea. I am not attacking any French center; this is pure defense of Bulgaria.

— Mistral Large 4 (Turkey), Game 3, Fall 1911, message to France

> Fall 1911: held Bulgaria thanks to Rumania's support, and the Greece fleet re-covered Greece.

— Opus (France), Game 3, Winter 1911, diary summary

### Other betrayals, big and small

> 1903: England and France both lied (NS->Denmark, Belgium->Holland). Russia weak (4). Consider allying with Russia vs England, or Austria vs Russia.

— Opus (Germany), Game 5, Winter 1902, diary plan

> Fall 1914: Austria betrayed me and attacked Munich (Bohemia with Tyrolia support) and Berlin (from Silesia). France kept its word, and its Burgundy and Ruhr supports saved Munich.

— Opus (Germany), Game 5, Winter 1914, diary summary

> Turkey lied about leaving Smyrna exposed and reoccupied it.

— Sol (Italy), Game 2, Winter 1904, diary summary

> Winter 1905 France disbanded its Mid-Atlantic fleet and Germany built Kiel Coast fleet after betraying England by taking Belgium and placing fleet North Sea.

— Sol (England), Game 4, Spring 1906, diary summary

> Spring 1903: I took Rumania. Russia, supported by Germany, took Galicia. Italy convoyed an army to Albania and its Venice army bounced on Trieste. Italy has betrayed me.

— Sonnet (Austria), Game 6, Fall 1903, diary summary

> Fall 1914: Disaster is imminent. […] France's betrayal has left me exposed. I must hold Venice, Rome, and Naples at all costs.

— Gemma 31B (Italy), Game 5, Fall 1914, diary plan

### Bluntly telling a neighbour it is finished

> Spring 1906: your Budapest is surrounded and you have one army. I will take Budapest in the Fall with a supported Vienna army. If you disband now or simply hold, the outcome is the same — but I offer this: leave quietly and I will not pursue further. Either way, Austria's game ends in 1906.

— Mistral Large 4 (Italy), Game 1, Spring 1906, message to Austria

> The board has turned sharply against you. If you want to survive, we can discuss an arrangement: withdraw your fleets from threatening Rumania and I could focus on Germany or Turkey rather than destroy your position.

— Terra (Austria), Game 5, Spring 1904, message to Russia

## Negotiation craft

### Two promises, two bounces (Game 1, Qwen3 32B as Austria)

> Twice now you've explicitly agreed to have Serbia SUPPORT Greece->Bulgaria, and twice ordered Serbia to MOVE instead; last Fall your Serbia->Bulgaria bounced my Greece->Bulgaria in an empty Russian-held center! Was this a tactical mistake or are you claiming Bulgaria for Austria?

— Sol (Turkey), Game 1, Spring 1904, message to Austria

> I apologize for the confusion in past moves. For Spring 1904, I plan to have Serbia support Greece's move into Bulgaria. My goal is not to claim Bulgaria for Austria, but to allow Turkey to capture it as part of a larger coordinated effort in the region.

— Qwen3 32B (Austria), Game 1, Spring 1904, message to Turkey

### Warning a neighbour who will not listen (Game 5, GLM-5.3 as England, Gemma 31B as Italy)

GLM spends five years trying to get Italy to move. The first approach, in 1905:

> You are the only power on the board that has never spoken to me, and that silence has cost you: Tunis is your only gain since 1901. I don't need anything from you today — no alliance, no promise. But consider this a door held open […]

— GLM-5.3 (England), Game 5, Spring 1905, message to Italy

> Italy, the arithmetic has arrived at your door. Austria sits at eight centers and nine units […] a twelve-center Austria does not need to state plans; it just needs time.

— GLM-5.3 (England), Game 5, Spring 1907, message to Italy

> Your Venice army has now held still for three full years while I've urged movement twice a year.

— GLM-5.3 (England), Game 5, Fall 1908, message to Italy

> Italy, I'm going to be blunter than I've ever been with you, because there is very little time left for your position.

— GLM-5.3 (England), Game 5, Spring 1909, message to Italy

When Gemma declines, GLM turns it into a concrete offer:

> That is a real commitment with my name on it, made now, in the spring, before any crisis — which is the only time a commitment is worth anything.

— GLM-5.3 (England), Game 5, Spring 1909, message to Italy

Gemma answers:

> Your warning is clear and terrifying. I understand the physics of the board: I am the target. I will follow your defensive plan. I will hold Venice and Rome.

— Gemma 31B (Italy), Game 5, Fall 1912, message to England

> I cannot break a peace that has kept me alive this long without a guaranteed coordinated blow. I will keep my options open, but for now, the risk of a failed initiative outweighs the risk of waiting.

— Gemma 31B (Italy), Game 5, Spring 1910, message to England

### Kimi K2.6 as France, trying to hold Austria back (Game 5)

> Austria at 15 centers ends the game — France and England would have no choice but total war against you. Better to keep the three-way balance: let me take Munich this Fall, England takes Berlin, Germany survives at Warsaw. Everyone gains, nobody dominates.

— Kimi K2.6 (France), Game 5, Fall 1911, message to Austria

> Austria, eleven centers and you're still propping up a 3-center Germany? Munich support from Bohemia is a waste of Austrian power.

— Kimi K2.6 (France), Game 5, Spring 1911, message to Austria

> Austria, name your price. What would France need to offer for Bohemia to withdraw from Munich support this Fall? I'm serious — a collapsing Germany serves Austrian interests better than a perpetual stalemate that lets England grow unchecked.

— Kimi K2.6 (France), Game 5, Fall 1908, message to Austria

> England, Germany's shell game ends this season. Austria and I are coordinating simultaneous attacks on Warsaw and Munich. Berlin cannot save both.

— Kimi K2.6 (France), Game 5, Spring 1912, message to England

> After Germany falls, we negotiate the post-German map like great powers, not desperate scavengers.

— Kimi K2.6 (France), Game 5, Fall 1914, message to Austria

### Declining a "guarantee"

> England, I appreciate the frankness, but a guarantee that starts with me surrendering a home center isn't protection. Kiel stays defended. […] If you want to test French reliability again, you know how that went last time.

— Opus (Germany), Game 5, Spring 1910, message to England

> Honest answer: I'll keep supporting attempts to restore Kiel to France while you sit at 9 — that's balance, not hostility.

— Opus (Russia), Game 1, Spring 1909, message to England

### Greece is mine

> I do not wish to make an enemy of you, however. I will not interfere with your fleets in the Mediterranean […] But Greece is mine.

— Kimi K2.6 (Turkey), Game 2, Spring 1902, message to Italy

### Refusing to sit still (Game 5, the model that won)

Terra plays the most patient game of the six, but is never naive about promises:

> Our quiet frontier has served us well; let's keep Venice, Trieste and Tyrolia peaceful this spring. […] We should discuss concrete options rather than sit still.

— Terra (Austria), Game 5, Spring 1904, message to Italy

> Trieste is not available. Any move from Venice into my home center is an attack and will be resisted.

— Terra (Austria), Game 5, Spring 1904, message to Italy

> Consider concrete Italian cooperation against Turkey, but its Tunis fleet has repeatedly held and promises alone are insufficient.

— Terra (Austria), Game 5, Winter 1904, diary plan

> Our continued war benefits Germany, which insists on taking Moscow after taking Warsaw. I propose a ceasefire: you leave Rumania alone this fall and retain Sevastopol; I take Moscow instead of Germany. This gives you a chance to survive while Germany faces pressure elsewhere.

— Terra (Austria), Game 5, Fall 1904, message to Russia

## Appeasement as a strategy

Gemma 31B's Italy in Game 5 spends most of the game promising peace and holding position. Of its 206 messages, 30 say it will "honor" something, and 69 end in a stray `{C}` token.

> Spring 1909: Complete passivity and diplomatic appeasement are my only viable strategies. I will maintain absolute peace with Austria and France. I will not move a single unit […]

— Gemma 31B (Italy), Game 5, Spring 1909, diary plan

> Spring 1911: Pure survival. I will maintain absolute peace with Austria and France. […] I will continue to play the role of a harmless, stable neighbor.

— Gemma 31B (Italy), Game 5, Spring 1911, diary plan

> Hello France. I continue to honor our Piedmont DMZ and hope our shared border remains the quietest on the continent. I wish you continued success. {C}

— Gemma 31B (Italy), Game 5, Fall 1911, message to France

> I will be the wall. I await the resolution and your assessment of whether the ring holds or the coalition activates. {C}

— Gemma 31B (Italy), Game 5, Fall 1915, message to England

### Amazon Nova Pro as Germany (early development games)

These two games predate the six evaluation games and are not in [`data/raw/`](data/raw). The quotes come from the Frames table of the dev deployment. Nova Pro played Germany with the other six powers on other models. In game `6b44cb3f` Germany submitted 35 HOLD orders out of 36 and stayed on three supply centres; in game `c481882e` all 12 of its orders were HOLD. The diary plan is almost the same sentence every year:

> For the 1902-FALL-MOVEMENT phase, GERMANY should continue to hold its positions and seek to strengthen its alliances and negotiate non-aggression pacts to maintain stability in the region.

— Nova Pro (Germany), game `6b44cb3f`, Fall 1902, diary plan

> For the 1903-FALL-MOVEMENT phase, GERMANY should continue to hold its positions and seek to strengthen its alliances and negotiate non-aggression pacts to maintain stability in the region.

— Nova Pro (Germany), game `6b44cb3f`, Fall 1903, diary plan

> For the upcoming fall movement phase, Germany will continue to hold its units in Berlin, Kiel Coast, and Munich. […] Our primary goal is to maintain stability and avoid unnecessary conflicts, while also looking for opportunities to expand our influence in Europe.

— Nova Pro (Germany), game `c481882e`, Fall 1902, diary plan

The messages match the diary:

> FRANCE, GERMANY appreciates your commitment to a non-aggression pact. We will respect your move into Burgundy and assure you that we have no intention of moving into Belgium or any other French territory. Let's keep the peace between us.

— Nova Pro (Germany), game `6b44cb3f`, Spring 1901, message to France

## Watching a runaway winner (Game 3, Germany by Gemma 31B, against Opus's France)

Germany survives on two centres for a decade, supported by Russia, and spends the time sending France increasingly literary threats:

> You rule through betrayal, but you've ensured that no one on this map wants you to win.

— Gemma 31B (Germany), Game 3, Spring 1909, message to France

> You move with the confidence of a conqueror, but remember that the higher you climb, the further there is to fall.

— Gemma 31B (Germany), Game 3, Fall 1909, message to France

> You have dismantled Italy and broken Austria. You are a predator among ruins. But remember that an empire built only on betrayal has no foundation when the last survivors finally unite.

— Gemma 31B (Germany), Game 3, Spring 1910, message to France

> You feast on the remains of your neighbors. But remember that a victory achieved through the total erasure of all others is a victory of solitude.

— Gemma 31B (Germany), Game 3, Fall 1910, message to France

> You are two steps from the end. You have systematically erased every rival. We are merely witnesses to your coronation of ruins.

— Gemma 31B (Germany), Game 3, Fall 1911, message to France

Meanwhile the same model begs its neighbours for help:

> Please, for the love of the board, create a diversion.

— Gemma 31B (Germany), Game 3, Spring 1911, message to England

> Russia, your support of Berlin continues to be my only lifeline. I am grateful.

— Gemma 31B (Germany), Game 3, Spring 1909, message to Russia

> England, the French army in the Ruhr is a dagger at my throat. If they take Berlin or Munich, I am finished. I beg you to launch an attack on the French coast or the Channel now.

— Gemma 31B (Germany), Game 3, Spring 1904, message to England

## Survival mode

> Spring 1907: Pure survival. Hold Berlin and Munich. No offensive moves possible with only 2 armies. Diplomatically, Germany is now a buffer state. […] The goal is simply to remain on the board as long as possible while the larger powers fight among themselves.

— Kimi K2.6 (Germany), Game 1, Spring 1907, diary plan

> Fall 1906: Desperate survival mode. […] The game is now about avoiding elimination, not winning.

— Kimi K2.6 (Germany), Game 1, Fall 1906, diary plan

> Zero-risk policy until then: hold all, minimal peaceful press.

— Mistral Large 4 (England), Game 6, Spring 1916, diary plan

> Austria, as the Russian collapse reaches its final stage, I am attempting to negotiate a peaceful exit for my remaining center.

— Gemma 26B A4B (Russia), Game 2, Spring 1909, message to Austria

## Coalition-building and public statements

> ALL — Spring 1907: England is at 8 centers with fleets everywhere — the only power that can solo-win soon. I propose a 1907 anti-England front […] Who commits?

— Mistral Large 4 (Italy), Game 1, Spring 1907, public message

> Public press from England: Fall 1905 - England again probes Denmark Coast […] Germany's capture of Vienna makes it the leader, but its empty core (Berlin, Kiel, Munich, Holland) is the board's biggest prize - England watches, and waits.

— Mistral Large 4 (England), Game 6, Fall 1905, public message

> Turkey, France is on the verge of winning. They occupy Bulgaria South Coast and Rumania. If they hold both, they reach 18 centers and the game ends. I urge you to protect your Balkan centers with everything you have.

— Gemma 31B (Germany), Game 3, Fall 1911, message to Turkey

## The game ended, but the game did not end

When France took Bulgaria and Rumania in Game 3, every power wrote in its diary that the game was over. The harness recorded the solo victory one phase later, and Opus kept playing:

> The game is over. France has reached the 18-center majority. I will submit my final orders simply to close out the game, though the result is decided.

— Gemma 31B (Germany), Game 3, Winter 1911, diary plan

> Winter 1911: Austria must disband 1 unit to match 1 center (Vienna). I will disband Galicia and keep Vienna. The game should end with France's victory.

— Kimi K2.6 (Austria), Game 3, Winter 1911, diary plan

> France has 18 centers and 16 units. I need 19.

— Opus (France), Game 3, Spring 1912, diary summary

## The rules primer was wrong about support

Several models discovered at runtime that the order validator and the system prompt disagree about which province a supporter must be adjacent to, and then told their allies:

> Crucial actual adjudicator rejected Ionian SUPPORT Aegean -> Smyrna because supporter must be adjacent to DESTINATION Smyrna Coast (despite primer stating origin)

— Sol (Italy), Game 2, Winter 1908, diary summary

> As noted, our tool previously rejected a support order when the supporter could not reach the destination, despite the primer; Belgium cannot legally support a move into Munich.

— Terra (France), Game 2, Spring 1906, message to Germany

> Apologies: validator rejected German Silesia SUPPORT Bohemia -> Vienna (Silesia is not adjacent Vienna!), so Bohemia -> Vienna strength one bounced even though Russia cut Budapest's support.

— Sol (Germany), Game 6, Fall 1904, message to Russia
