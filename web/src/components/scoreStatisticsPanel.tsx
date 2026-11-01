import { useState } from "react";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import SegmentedControl from "@cloudscape-design/components/segmented-control";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";
import Tabs from "@cloudscape-design/components/tabs";

import type { Frame, ModelCatalogEntry, ModelRef, ProviderStatus } from "../api";
import {
  aggregateTokenUsage,
  formatCostUsd,
  tokenUsageCostForModel,
} from "../liveView";
import {
  summarizeOrderStatistics,
  type OrderStatistics,
} from "../replayStatistics";
import type { BoardPayload } from "./replayMapSvg";
import { PowerBadge, PowerModelProvider } from "./powerBadge";
import RetryStatisticsPanel from "./retryStatisticsPanel";
import { resolveModelLabel } from "../api";

export const NARRATOR_MODEL_ID = "global.anthropic.claude-haiku-5-5";
export const NARRATOR_PROVIDER = "bedrock-runtime";
const NARRATOR_MODEL: ModelRef = { provider: NARRATOR_PROVIDER, modelId: NARRATOR_MODEL_ID };

export interface NotableEvent {
  phase: string;
  degraded: number;
  eliminated: boolean;
  gameEnd: boolean;
}

/**
 * The single "Score and Statistics" split-panel body. Rendered verbatim by
 * BOTH the live view and the completed-game view (Issue 80), so the two can
 * never drift apart.
 *
 * Score is built from the authoritative `BOARD_STATE` (pydip is the sole
 * source of truth — see ADR 0001).
 */
export default function ScoreStatisticsPanel({
  board,
  selectedPhase,
  phaseFrames,
  cumulativeFrames,
  notableEvents,
  powers,
  powerModels,
  modelCatalog,
  providers,
}: {
  board: BoardPayload;
  selectedPhase: string;
  phaseFrames: Frame[];
  cumulativeFrames: Frame[];
  notableEvents: NotableEvent[];
  powers: string[];
  powerModels: Record<string, ModelRef>;
  modelCatalog: ModelCatalogEntry[];
  providers?: ProviderStatus[];
}) {
  // Resolve each power to its model label (or undefined if the power has no
  // model) so badges inside this panel can surface the model.
  const resolvePowerLabel = (power: string) => {
    const model = powerModels[power];
    return model ? resolveModelLabel(modelCatalog, model, providers) : undefined;
  };
  return (
    <PowerModelProvider resolve={resolvePowerLabel}>
      <Tabs
        tabs={[
          {
            id: "score",
            label: "Score",
            content: <ScoreTable board={board} />,
          },
          {
            id: "notable-events",
            label: "Notable Events",
            content: notableEvents.length === 0 ? (
              <Box>No notable events yet.</Box>
            ) : (
              <NotableEventsTable notableEvents={notableEvents} />
            ),
          },
          {
            id: "statistics",
            label: "Statistics",
            content: (
              <OrderStatisticsPanel
                phaseFrames={phaseFrames}
                cumulativeFrames={cumulativeFrames}
                powers={powers}
              />
            ),
          },
          {
            id: "tokens",
            label: "Tokens",
            content: (
              <TokenUsagePanel
                frames={cumulativeFrames}
                selectedPhase={selectedPhase}
                powers={powers}
                powerModels={powerModels}
                modelCatalog={modelCatalog}
              />
            ),
          },
          {
            id: "retries",
            label: "Retries",
            content: (
              <RetryStatisticsPanel
                frames={cumulativeFrames}
                modelCatalog={modelCatalog}
                modelName={(ref) => resolveModelLabel(modelCatalog, ref, providers)}
              />
            ),
          },
        ]}
      />
    </PowerModelProvider>
  );
}

function ScoreTable({ board }: { board: BoardPayload }) {
  const scCounts = Object.fromEntries(
    Object.entries(board.supplyCenters).map(([power, territories]) => [
      power,
      territories.length,
    ]),
  );
  const unitCounts = board.units.reduce<
    Record<string, { ARMY: number; FLEET: number }>
  >((acc, unit) => {
    const key = unit.type === "FLEET" ? "FLEET" : "ARMY";
    (acc[unit.power] ??= { ARMY: 0, FLEET: 0 })[key] += 1;
    return acc;
  }, {});
  const powers = [
    ...new Set([...Object.keys(scCounts), ...Object.keys(unitCounts)]),
  ].sort();
  return (
    <Table
      columnDefinitions={[
        {
          id: "power",
          header: "Power",
          cell: (item) => <PowerBadge power={item} />,
        },
          {
            id: "sc",
            header: "Supply centers",
            cell: (item) => scCounts[item] ?? 0,
          },
          {
            id: "armies",
            header: "Armies",
            cell: (item) => unitCounts[item]?.ARMY ?? 0,
          },
          {
            id: "fleets",
            header: "Fleets",
            cell: (item) => unitCounts[item]?.FLEET ?? 0,
          },
        ]}
        items={powers}
        trackBy={(item) => item}
      />
  );
}

function NotableEventsTable({
  notableEvents,
}: {
  notableEvents: NotableEvent[];
}) {
  return (
    <Table
      columnDefinitions={[
        { id: "phase", header: "Phase", cell: (item) => item.phase },
        {
          id: "events",
          header: "Events",
          cell: (item) => (
            <EventBadges event={item} />
          ),
        },
      ]}
      items={notableEvents}
      trackBy={(item) => item.phase}
      variant="embedded"
    />
  );
}

function EventBadges({ event }: { event: NotableEvent }) {
  return (
    <SpaceBetween direction="horizontal" size="xs">
      {event.degraded > 0 && (
        <Badge color="red">{event.degraded} degraded</Badge>
      )}
      {event.eliminated && <Badge color="red">Elimination</Badge>}
      {event.gameEnd && <Badge color="green">Game end</Badge>}
    </SpaceBetween>
  );
}

function formatIntent(statistics: OrderStatistics): string {
  return [
    statistics.offensive > 0 && `Offensive ${statistics.offensive}`,
    statistics.defensive > 0 && `Defensive ${statistics.defensive}`,
    statistics.unknown > 0 && `Unknown ${statistics.unknown}`,
  ]
    .filter(Boolean)
    .join(" · ") || "-";
}

function formatComplexity(statistics: OrderStatistics): string {
  return [
    statistics.lowComplexity > 0 && `Low ${statistics.lowComplexity}`,
    statistics.mediumComplexity > 0 && `Medium ${statistics.mediumComplexity}`,
    statistics.highComplexity > 0 && `High ${statistics.highComplexity}`,
  ]
    .filter(Boolean)
    .join(" · ") || "-";
}

function formatResolution(statistics: OrderStatistics): string {
  return [
    statistics.moved > 0 && `Moved ${statistics.moved}`,
    statistics.held > 0 && `Held ${statistics.held}`,
    statistics.bounced > 0 && `Bounced ${statistics.bounced}`,
    statistics.dislodged > 0 && `Dislodged ${statistics.dislodged}`,
    statistics.supportGiven > 0 && `Support given ${statistics.supportGiven}`,
    statistics.supportCut > 0 && `Support cut ${statistics.supportCut}`,
    statistics.convoySucceeded > 0 && `Convoy succeeded ${statistics.convoySucceeded}`,
    statistics.convoyDisrupted > 0 && `Convoy disrupted ${statistics.convoyDisrupted}`,
    statistics.other > 0 && `Other ${statistics.other}`,
  ]
    .filter(Boolean)
    .join(" · ") || "-";
}

function OrderStatisticsTable({
  statistics,
}: {
  statistics: OrderStatistics[];
}) {
  return (
    <Table
      columnDefinitions={[
          { id: "power", header: "Power", cell: (item) => <PowerBadge power={item.power} /> },
          { id: "intent", header: "Intent", cell: (item) => formatIntent(item) },
          { id: "complexity", header: "Complexity", cell: (item) => formatComplexity(item) },
          { id: "resolution", header: "Resolution", cell: (item) => formatResolution(item) },
          { id: "invalid", header: "Invalid", cell: (item) => item.invalid },
          { id: "degraded", header: "Degraded", cell: (item) => item.degraded },
        ]}
        items={statistics}
        trackBy="power"
        variant="embedded"
      />
  );
}

function OrderStatisticsPanel({
  phaseFrames,
  cumulativeFrames,
  powers,
}: {
  phaseFrames: Frame[];
  cumulativeFrames: Frame[];
  powers: string[];
}) {
  const [scope, setScope] = useState<"phase" | "cumulative">("phase");
  const cumulative = scope === "cumulative";
  return (
    <SpaceBetween size="s">
      <SegmentedControl
        selectedId={scope}
        onChange={({ detail }) => setScope(detail.selectedId as "phase" | "cumulative")}
        options={[
          { id: "phase", text: "This phase" },
          { id: "cumulative", text: "Up to this phase" },
        ]}
      />
      <OrderStatisticsTable
        statistics={summarizeOrderStatistics(cumulative ? cumulativeFrames : phaseFrames, powers)}
      />
    </SpaceBetween>
  );
}

function formatTokenCount(value: number): string {
  return value.toLocaleString();
}

function formatAverageInputPerCall(inputTokens: number, modelCallCount: number): string {
  return modelCallCount === 0
    ? "-"
    : formatTokenCount(Math.round(inputTokens / modelCallCount));
}

function TokenUsagePanel({
  frames,
  selectedPhase,
  powers,
  powerModels,
  modelCatalog,
}: {
  frames: Frame[];
  selectedPhase: string;
  powers: string[];
  powerModels: Record<string, ModelRef>;
  modelCatalog: ModelCatalogEntry[];
}) {
  const [scope, setScope] = useState<"thisTurn" | "accumulated">("thisTurn");
  const usageLabel = scope === "thisTurn" ? "This phase" : "Up to this phase";
  const rows = aggregateTokenUsage(frames, selectedPhase, powers);
  const costForActor = (actor: string, usage: (typeof rows)[number][typeof scope]) =>
    tokenUsageCostForModel(
      modelCatalog,
      actor === "NARRATOR" ? NARRATOR_MODEL : powerModels[actor],
      usage,
    );
  const totalCost = (costs: Array<number | null>): number | null =>
    costs.every((cost) => cost !== null)
      ? costs.reduce((total, cost) => total + (cost ?? 0), 0)
      : null;
  const actorRows = rows.filter((candidate) => candidate.actor !== "TOTAL");
  const costRows = rows.map((row) => {
    if (row.actor !== "TOTAL") {
      return { ...row, cost: costForActor(row.actor, row[scope]).costUsd };
    }
    return {
      ...row,
      cost: totalCost(
        actorRows.map((candidate) => costForActor(candidate.actor, candidate[scope]).costUsd),
      ),
    };
  });
  const hasSubscriptionUsage = actorRows.some(
    (row) =>
      row.accumulated.modelCallCount > 0 &&
      costForActor(row.actor, row.accumulated).subscription,
  );
  const hasUsage = rows.some(
    (row) => row.accumulated.inputTokens + row.accumulated.outputTokens > 0,
  );

  if (!hasUsage) {
    return <Box>No token usage recorded.</Box>;
  }

  return (
    <SpaceBetween size="s">
      <SegmentedControl
        selectedId={scope}
        onChange={({ detail }) =>
          setScope(detail.selectedId as "thisTurn" | "accumulated")
        }
        options={[
          { id: "thisTurn", text: "This phase" },
          { id: "accumulated", text: "Up to this phase" },
        ]}
      />
      <Table
        columnDefinitions={[
          {
            id: "actor",
            header: "Power",
            cell: (item) =>
              item.actor === "NARRATOR" || item.actor === "TOTAL" ? (
                <b>{item.actor === "NARRATOR" ? "Narrator" : "Total"}</b>
              ) : (
                <PowerBadge power={item.actor} />
              ),
          },
          {
            id: "calls",
            header: `Calls ${usageLabel.toLowerCase()}`,
            cell: (item) => formatTokenCount(item[scope].modelCallCount),
          },
          {
            id: "cost",
            header: `Cost ${usageLabel.toLowerCase()}`,
            cell: (item) => formatCostUsd(item.cost),
          },
          {
            id: "input",
            header: `Input ${usageLabel.toLowerCase()}`,
            cell: (item) => formatTokenCount(item[scope].inputTokens),
          },
          {
            id: "averageInput",
            header: `Avg. input/call ${usageLabel.toLowerCase()}`,
            cell: (item) =>
              formatAverageInputPerCall(
                item[scope].inputTokens,
                item[scope].modelCallCount,
              ),
          },
          {
            id: "output",
            header: `Output ${usageLabel.toLowerCase()}`,
            cell: (item) => formatTokenCount(item[scope].outputTokens),
          },
          {
            id: "cacheReads",
            header: `Cache reads ${usageLabel.toLowerCase()}`,
            cell: (item) => formatTokenCount(item[scope].cacheReadInputTokens),
          },
          {
            id: "cacheWrites",
            header: `Cache writes ${usageLabel.toLowerCase()}`,
            cell: (item) => formatTokenCount(item[scope].cacheWriteInputTokens),
          },
        ]}
        items={costRows}
        trackBy="actor"
        variant="embedded"
      />
      {hasSubscriptionUsage && (
        <Box color="text-body-secondary" variant="small">
          n/a: subscription-billed models have no per-token USD cost, so it is not covered by the
          USD budget.
        </Box>
      )}
    </SpaceBetween>
  );
}
