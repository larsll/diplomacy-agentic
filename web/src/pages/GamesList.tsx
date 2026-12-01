import { useEffect, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Header from "@cloudscape-design/components/header";
import Link from "@cloudscape-design/components/link";
import Pagination from "@cloudscape-design/components/pagination";
import PropertyFilter from "@cloudscape-design/components/property-filter";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import { useCollection } from "@cloudscape-design/collection-hooks";
import type { PropertyFilterProperty } from "@cloudscape-design/collection-hooks";
import { useNavigate } from "react-router-dom";

import type { GameSummary } from "../api";
import { GAME_STATUS_INDICATOR_TYPE, deleteGame, listGames } from "../api";
import { matchesQuery } from "./gamesFilter";

const STATUSES = Object.keys(GAME_STATUS_INDICATOR_TYPE);

// Filtering + sorting + pagination run entirely client-side via Cloudscape's built-in
// collection hooks: the server streams games back in newest-first pages (via
// a sorted GSI) and the client accumulates them as they arrive, so the first
// page renders immediately instead of waiting for the whole table.
const FILTER_PROPERTIES: readonly PropertyFilterProperty[] = [
  {
    key: "status",
    propertyLabel: "Status",
    groupValuesLabel: "Statuses",
    operators: ["=", "!="],
  },
  {
    key: "endReason",
    propertyLabel: "End reason",
    groupValuesLabel: "End reasons",
    operators: [":", "!="],
  },
  {
    key: "turns",
    propertyLabel: "Turns",
    groupValuesLabel: "Turns",
    operators: ["=", "!=", ">", ">=", "<", "<="],
  },
  {
    key: "frames",
    propertyLabel: "Frames",
    groupValuesLabel: "Frames",
    operators: ["=", "!=", ">", ">=", "<", "<="],
  },
  {
    key: "spend",
    propertyLabel: "Spend (USD)",
    groupValuesLabel: "Spend (USD)",
    operators: ["=", "!=", ">", ">=", "<", "<="],
  },
  {
    key: "createdAt",
    propertyLabel: "Created",
    groupValuesLabel: "Created",
    operators: [">", ">=", "<", "<="].map((operator) => ({ operator, match: "datetime" })),
  },
];

const FILTERING_OPTIONS = STATUSES.map((value) => ({ propertyKey: "status", value, label: value }));

export default function GamesList() {
  const navigate = useNavigate();
  const [games, setGames] = useState<GameSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    // Games arrive newest-first (server queries a sorted GSI), so each page can be
    // appended and rendered as soon as it arrives instead of waiting for every page.
    async function loadGamesProgressively(): Promise<void> {
      let cursor: string | undefined;
      let firstPage = true;
      do {
        const page = await listGames(undefined, cursor);
        if (cancelled) return;
        setGames((current) => (firstPage ? page.games : [...current, ...page.games]));
        if (firstPage) {
          setLoading(false);
          firstPage = false;
        }
        cursor = page.nextCursor;
      } while (cursor && !cancelled);
    }

    loadGamesProgressively().catch((err: Error) => {
      if (cancelled) return;
      setError(err.message);
      setLoading(false);
    });

    return () => {
      cancelled = true;
    };
  }, []);


  const collection = useCollection(games, {
    propertyFiltering: {
      filteringProperties: FILTER_PROPERTIES,
      filteringOptions: FILTERING_OPTIONS,
      filteringFunction: matchesQuery,
      empty: <Box textAlign="center">No games yet — start one from New game.</Box>,
      noMatch: <Box textAlign="center">No games match your filters.</Box>,
    },
    sorting: {
      defaultState: { sortingColumn: { sortingField: "createdAt" }, isDescending: true },
    },
    pagination: { pageSize: 20 },
    selection: {},
  });

  const selectedGames = collection.collectionProps.selectedItems ?? [];

  const removeSelectedGames = () => {
    const count = selectedGames.length;
    if (count === 0) return;
    const message =
      count === 1
        ? `Delete game ${selectedGames[0].gameId}? This removes its history permanently.`
        : `Delete ${count} games? This removes their history permanently.`;
    if (!window.confirm(message)) return;
    const ids = selectedGames.map((game) => game.gameId);
    setError(null);
    Promise.allSettled(ids.map((gameId) => deleteGame(gameId))).then((results) => {
      const deleted = ids.filter((_, index) => results[index].status === "fulfilled");
      const failed = ids.filter((_, index) => results[index].status === "rejected");
      setGames((current) => current.filter((item) => !deleted.includes(item.gameId)));
      collection.actions.setSelectedItems(selectedGames.filter((game) => failed.includes(game.gameId)));
      if (failed.length > 0) {
        setError(`Could not delete ${failed.length} of ${count} games: ${failed.join(", ")}`);
      }
    });
  };

  return (
    <SpaceBetween size="l">
      <Header variant="h1">Games</Header>
      {error && <StatusIndicator type="error">{error}</StatusIndicator>}
      <Table
        {...collection.collectionProps}
        header={
          <Header
            counter={`(${collection.filteredItemsCount ?? games.length})`}
            actions={
              <Button disabled={selectedGames.length === 0} onClick={removeSelectedGames}>
                Delete{selectedGames.length > 0 ? ` (${selectedGames.length})` : ""}
              </Button>
            }
          >
            Games
          </Header>
        }
        items={collection.items}
        loading={loading}
        trackBy={(item) => item.gameId}
        selectionType="multi"
        filter={
          <PropertyFilter
            {...collection.propertyFilterProps}
            countText={`${collection.filteredItemsCount ?? games.length} match${
              collection.filteredItemsCount === 1 ? "" : "es"
            }`}
          />
        }
        pagination={<Pagination {...collection.paginationProps} />}
        columnDefinitions={[
          {
            id: "gameId",
            header: "Game",
            cell: (item) => <Link onFollow={() => navigate(`/games/${item.gameId}`)}>{item.gameId}</Link>,
          },
          {
            id: "status",
            header: "Status",
            sortingField: "status",
            cell: (item) => (
              <StatusIndicator type={GAME_STATUS_INDICATOR_TYPE[item.status] ?? "pending"}>
                {item.status}
              </StatusIndicator>
            ),
          },
          {
            id: "createdAt",
            header: "Created",
            sortingField: "createdAt",
            cell: (item) => item.createdAt,
          },
          {
            id: "turns",
            header: "Turns",
            sortingComparator: (a, b) => (a.stats?.turnCount ?? 0) - (b.stats?.turnCount ?? 0),
            cell: (item) => (item.stats ? String(item.stats.turnCount) : "—"),
          },
          {
            id: "frames",
            header: "Frames",
            sortingComparator: (a, b) => (a.stats?.frameCount ?? 0) - (b.stats?.frameCount ?? 0),
            cell: (item) => (item.stats ? String(item.stats.frameCount) : "—"),
          },
          {
            id: "endReason",
            header: "End reason",
            cell: (item) => (item.stats ? item.stats.endReason : "—"),
          },
          {
            id: "totalSpendUsd",
            header: "Spend (USD)",
            sortingField: "totalSpendUsd",
            cell: (item) => `$${item.totalSpendUsd.toFixed(2)}`,
          },
        ]}
      />
    </SpaceBetween>
  );
}
