import { useEffect, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Cards from "@cloudscape-design/components/cards";
import Header from "@cloudscape-design/components/header";
import Link from "@cloudscape-design/components/link";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { useNavigate } from "react-router-dom";

import { getShowcaseGames, getShowcaseStats, type ShowcaseGame, type ShowcaseStats } from "../api";
import ShowcaseResults from "../components/showcaseResults";

const END_REASON_LABELS: Record<string, string> = {
  TURN_LIMIT: "Turn limit reached",
  SOLO_VICTORY: "Solo victory",
};

function capitalise(power: string): string {
  return power.charAt(0) + power.slice(1).toLowerCase();
}

export default function Showcase() {
  const navigate = useNavigate();
  const [games, setGames] = useState<ShowcaseGame[] | null>(null);
  const [stats, setStats] = useState<ShowcaseStats | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getShowcaseGames()
      .then(setGames)
      .catch((reason) => setError(reason instanceof Error ? reason.message : "Unable to load the games."));
    // The tables are optional: the games stay usable if the statistics are missing.
    getShowcaseStats().then(setStats).catch(() => undefined);
  }, []);

  if (error) return <Alert type="error">{error}</Alert>;

  return (
    <SpaceBetween size="l">
      <Header
        variant="h1"
        description="Seven language models play Diplomacy against each other. Open a game to replay it turn by turn: the map, the negotiations, each model's private diary, the orders and how they resolved."
      >
        AI Diplomacy
      </Header>
      <Cards<ShowcaseGame>
        loading={games === null}
        loadingText="Loading games"
        items={games ?? []}
        cardsPerRow={[{ cards: 1 }, { minWidth: 700, cards: 2 }, { minWidth: 1100, cards: 3 }]}
        cardDefinition={{
          header: (game) => (
            <Link
              fontSize="heading-m"
              href={`/games/${game.gameId}`}
              onFollow={(event) => {
                event.preventDefault();
                navigate(`/games/${game.gameId}`);
              }}
            >
              Game {game.number}
            </Link>
          ),
          sections: [
            {
              id: "outcome",
              header: "Outcome",
              content: (game) =>
                `${game.winners.length > 0 ? game.winners.map(capitalise).join(", ") : "No winner"} - ${
                  END_REASON_LABELS[game.endReason] ?? game.endReason
                }`,
            },
            {
              id: "length",
              header: "Length",
              content: (game) => (game.turnCount === null ? "-" : `${game.turnCount} turns`),
            },
            {
              id: "models",
              header: "Models",
              content: (game) => (
                <Box variant="small">
                  {Object.entries(game.models).map(([power, model]) => (
                    <div key={power}>
                      {capitalise(power)}: {model}
                    </div>
                  ))}
                </Box>
              ),
            },
          ],
        }}
      />
      {stats && games ? <ShowcaseResults stats={stats} gameCount={games.length} /> : null}
    </SpaceBetween>
  );
}
