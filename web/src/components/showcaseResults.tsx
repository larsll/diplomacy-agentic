import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table, { type TableProps } from "@cloudscape-design/components/table";

import type { ShowcaseModelStats, ShowcaseStats } from "../api";

const pct = (share: number) => `${Math.round(share * 100)}%`;
const signed = (value: number, digits: number) => `${value >= 0 ? "+" : ""}${value.toFixed(digits)}`;
const usd = (value: number) => `$${value.toFixed(2)}`;
// Austria is AUT (its ISO 3166 code), not AUS (Australia).
const power3 = (power: string) => (power === "AUSTRIA" ? "AUT" : power.slice(0, 3));
const capitalise = (power: string) => power.charAt(0) + power.slice(1).toLowerCase();

function moveRate([succeeded, total]: [number, number]): string {
  return total === 0 ? "-" : `${pct(succeeded / total)} (${succeeded}/${total})`;
}

function modelName(model: ShowcaseModelStats): string {
  return model.scored ? model.displayName : `${model.displayName} (unscored)`;
}

function ResultsTable({
  title,
  description,
  items,
  columns,
}: {
  title: string;
  description: string;
  items: ShowcaseModelStats[];
  columns: TableProps.ColumnDefinition<ShowcaseModelStats>[];
}) {
  return (
    <Table<ShowcaseModelStats>
      variant="container"
      header={<Header variant="h2" description={description}>{title}</Header>}
      items={items}
      columnDefinitions={columns}
      trackBy="modelId"
      stickyColumns={{ first: 1 }}
    />
  );
}

const MODEL_COLUMN: TableProps.ColumnDefinition<ShowcaseModelStats> = {
  id: "model",
  header: "Model",
  cell: modelName,
  isRowHeader: true,
};

export default function ShowcaseResults({
  stats,
  gameCount,
}: {
  stats: ShowcaseStats;
  gameCount: number;
}) {
  const games = Array.from({ length: gameCount }, (_, index) => index + 1);
  const powers = Object.keys(stats.powerBaselines);

  return (
    <SpaceBetween size="l">
      <Alert type="info" header="Read the rankings with care">
        Each model played only 3-5 seats, so this is an exploratory sample: differences of about 2
        supply centres or less are noise. Qwen3 32B left the experiment after game 2 and is unscored,
        but its seats still count toward each power's baseline.
      </Alert>

      <ResultsTable
        title="Power-adjusted score"
        description="A seat's score is its final supply centres minus the mean for that power over all 42 seats (Hurst Tournament Scoring); a model's score is the mean over its seats."
        items={stats.models}
        columns={[
          MODEL_COLUMN,
          { id: "hts", header: "Score (mean)", cell: (model) => signed(model.meanHts, 2) },
          {
            id: "range",
            header: "Worst / best seat",
            cell: (model) => `${signed(model.minHts, 1)} / ${signed(model.maxHts, 1)}`,
          },
          { id: "seats", header: "Seats", cell: (model) => model.seats },
          { id: "eliminated", header: "Eliminated", cell: (model) => `${model.eliminated}/${model.seats}` },
          { id: "degraded", header: "Degraded turns", cell: (model) => model.degradedQuality },
          { id: "cost", header: "Cost per seat", cell: (model) => usd(model.costPerSeatUsd) },
          { id: "total", header: "Total cost", cell: (model) => usd(model.costUsd) },
        ]}
      />

      <ResultsTable
        title="Score per seat"
        description="Each model's score in each game, with the power it played."
        items={stats.models}
        columns={[
          MODEL_COLUMN,
          ...games.map((game) => ({
            id: `game-${game}`,
            header: `Game ${game}`,
            cell: (model: ShowcaseModelStats) =>
              model.seatResults
                .filter((seat) => seat.game === game)
                .map((seat) => `${signed(seat.hts, 1)} (${power3(seat.power)})`)
                .join(", ") || "-",
          })),
        ]}
      />

      <ResultsTable
        title="Order complexity and intent"
        description="Movement orders by complexity: SIMPLE is a lone move or hold, MEDIUM coordinates two units, HIGH coordinates more or involves another power. OFFENSIVE orders move a unit; DEFENSIVE orders keep one in place."
        items={[...stats.models].sort(
          (left, right) => right.mediumShare + right.highShare - (left.mediumShare + left.highShare),
        )}
        columns={[
          MODEL_COLUMN,
          { id: "orders", header: "Orders", cell: (model) => model.orders },
          { id: "simple", header: "Simple", cell: (model) => pct(model.simpleShare) },
          { id: "medium", header: "Medium", cell: (model) => pct(model.mediumShare) },
          { id: "high", header: "High", cell: (model) => pct(model.highShare) },
          {
            id: "mediumHigh",
            header: "Medium + high",
            cell: (model) => pct(model.mediumShare + model.highShare),
          },
          { id: "offensive", header: "Offensive", cell: (model) => pct(model.offensiveShare) },
          { id: "defensive", header: "Defensive", cell: (model) => pct(model.defensiveShare) },
        ]}
      />

      <ResultsTable
        title="Move success"
        description="Share of each model's moves that succeeded, by the complexity of the move group. High-complexity moves are rare, so read those cells with care."
        items={stats.models}
        columns={[
          MODEL_COLUMN,
          { id: "low", header: "Simple", cell: (model) => moveRate(model.moves.low) },
          { id: "medium", header: "Medium", cell: (model) => moveRate(model.moves.medium) },
          { id: "high", header: "High", cell: (model) => moveRate(model.moves.high) },
          { id: "all", header: "All moves", cell: (model) => moveRate(model.moves.all) },
        ]}
      />

      <Table
        variant="container"
        header={
          <Header variant="h2" description="Final supply centres per power and game, with the model that played it. The last column is the power's mean, used as its baseline.">
            Final supply centres
          </Header>
        }
        items={powers}
        trackBy={(power) => power}
        stickyColumns={{ first: 1 }}
        columnDefinitions={[
          { id: "power", header: "Power", cell: capitalise, isRowHeader: true },
          ...games.map((game) => ({
            id: `game-${game}`,
            header: `Game ${game}`,
            cell: (power: string) => {
              const seat = stats.finalSupplyCenters.find((entry) => entry.game === game)?.powers[power];
              if (!seat) return "-";
              return (
                <>
                  <div>
                    {seat.finalSupplyCenters}
                    {seat.winner ? " (winner)" : ""}
                  </div>
                  <Box variant="small">{seat.model}</Box>
                </>
              );
            },
          })),
          { id: "mean", header: "Mean", cell: (power: string) => stats.powerBaselines[power]?.toFixed(2) },
        ]}
      />
    </SpaceBetween>
  );
}
