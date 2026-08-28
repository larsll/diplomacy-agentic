import { useEffect, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Header from "@cloudscape-design/components/header";
import Link from "@cloudscape-design/components/link";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import { useNavigate } from "react-router-dom";

import type { GameSummary } from "../api";
import { listGames } from "../api";

const STATUS_TYPE: Record<string, "success" | "error" | "in-progress" | "stopped"> = {
  RUNNING: "in-progress",
  SUCCEEDED: "success",
  ABORTED: "stopped",
  FAILED: "error",
};

export default function GamesList() {
  const navigate = useNavigate();
  const [games, setGames] = useState<GameSummary[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    listGames()
      .then(({ games }) => setGames(games))
      .finally(() => setLoading(false));
  }, []);

  return (
    <Table
      header={<Header variant="h1">Games</Header>}
      loading={loading}
      items={games}
      columnDefinitions={[
        {
          id: "gameId",
          header: "Game",
          cell: (item) => <Link onFollow={() => navigate(`/games/${item.gameId}`)}>{item.gameId}</Link>,
        },
        {
          id: "status",
          header: "Status",
          cell: (item) => (
            <StatusIndicator type={STATUS_TYPE[item.status] ?? "pending"}>{item.status}</StatusIndicator>
          ),
        },
        { id: "createdAt", header: "Created", cell: (item) => item.createdAt },
        {
          id: "totalSpendUsd",
          header: "Spend (USD)",
          cell: (item) => `$${item.totalSpendUsd.toFixed(2)}`,
        },
      ]}
      empty={<Box textAlign="center">No games yet — start one from New game.</Box>}
    />
  );
}
