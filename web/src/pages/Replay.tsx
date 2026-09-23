import { useEffect, useMemo, useRef, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Grid from "@cloudscape-design/components/grid";
import Header from "@cloudscape-design/components/header";
import SegmentedControl from "@cloudscape-design/components/segmented-control";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import Tabs from "@cloudscape-design/components/tabs";
import Divider from "@cloudscape-design/components/divider";
import Steps from "@cloudscape-design/components/steps";
import { useNavigate, useParams } from "react-router-dom";

import type { Frame, GameDetail, ModelCatalogEntry } from "../api";
import {
  GAME_STATUS_INDICATOR_TYPE,
  abortGame,
  frameCursorAfter,
  getConfig,
  getFrames,
  getGame,
} from "../api";
import ReplayMap from "../components/ReplayMap";
import { isBoardPayload } from "../components/replayMapSvg";
import type { BoardPayload } from "../components/replayMapSvg";
import { POWER_COLORS } from "../replayMapData";
import {
  aggregateTokenUsage,
  buildSeasonSteps,
  calculateTokenUsageCost,
  groupByPhase,
  latestBoard,
  latestNarration,
  latestPhaseInfo,
  seasonInNegotiation,
} from "../liveView";
import {
  summarizeOrderStatistics,
  type OrderStatistics,
} from "../replayStatistics";
import { useSplitPanel } from "../splitPanelContext";

const POLL_INTERVAL_MS = 4000;
const NARRATOR_MODEL_ID = "openai.gpt-oss-120b";

export default function Replay() {
  const { gameId = "" } = useParams();
  const navigate = useNavigate();
  const [game, setGame] = useState<GameDetail | null>(null);
  const [modelCatalog, setModelCatalog] = useState<ModelCatalogEntry[]>([]);
  const [frames, setFrames] = useState<Frame[]>([]);
  const [loading, setLoading] = useState(true);
  const [aborting, setAborting] = useState(false);
  const [liveEnabled, setLiveEnabled] = useState(true);
  // Phase selection is shared between the Turns table and the page title (Game - ID - Phase).
  const [selectedPhase, setSelectedPhase] = useState<string | null>(null);
  const framesRef = useRef<Frame[]>([]);

  useEffect(() => {
    framesRef.current = frames;
  }, [frames]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const [detail, config] = await Promise.all([getGame(gameId), getConfig().catch(() => null)]);
      const allFrames: Frame[] = [];
      let cursor: string | undefined;
      do {
        const page = await getFrames(gameId, cursor);
        allFrames.push(...page.frames);
        cursor = page.nextCursor;
      } while (cursor && allFrames.length < 5000);
      if (!cancelled) {
        setGame(detail);
        setModelCatalog(config?.modelCatalog ?? []);
        setFrames(allFrames);
        setLoading(false);
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [gameId]);

  // Live mode: poll for frames written since the last one seen, and for the game's own status
  // (so the view can drop out of live mode as soon as the game finishes).
  useEffect(() => {
    if (!game || game.status !== "RUNNING" || !liveEnabled) return;
    const interval = window.setInterval(async () => {
      const current = framesRef.current;
      const last = current[current.length - 1];
      const cursor = last ? frameCursorAfter(gameId, last.sequence) : undefined;
      const [page, detail] = await Promise.all([
        getFrames(gameId, cursor),
        getGame(gameId),
      ]);
      if (page.frames.length > 0) {
        setFrames((prev) => [...prev, ...page.frames]);
      }
      setGame(detail);
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(interval);
    // Only status (not the whole `game` object) should restart the poll loop.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gameId, game?.status, liveEnabled]);

  const powers = useMemo(
    () => (game ? Object.keys(game.resolvedConfig.powers).sort() : []),
    [game],
  );
  const powerModelIds = useMemo(
    () =>
      game
        ? Object.fromEntries(
            Object.entries(game.resolvedConfig.powers).map(([power, selection]) => [
              power,
              selection.modelId,
            ]),
          )
        : {},
    [game],
  );

  if (loading || !game) return <Box padding="l">Loading…</Box>;

  const isRunning = game.status === "RUNNING";

  const latestPhase = (() => {
    let last: string | undefined;
    for (const frame of frames) last = frame.phase;
    return last;
  })();
  const titlePhase = selectedPhase ?? latestPhase;

  async function handleAbort() {
    setAborting(true);
    try {
      await abortGame(gameId);
      setGame((current) =>
        current ? { ...current, status: "ABORTED" } : current,
      );
    } finally {
      setAborting(false);
    }
  }

  return (
    <ContentLayout
      header={
        <Header
          variant="h1"
          actions={
            isRunning ? (
              <Button loading={aborting} onClick={handleAbort}>
                Abort game
              </Button>
            ) : undefined
          }
        >
          Game {gameId}
          {titlePhase ? ` — ${titlePhase}` : ""} —{" "}
          <StatusIndicator
            type={GAME_STATUS_INDICATOR_TYPE[game.status] ?? "pending"}
          >
            {game.status}
          </StatusIndicator>
        </Header>
      }
    >
      {isRunning ? (
        <LiveView
          frames={frames}
          liveEnabled={liveEnabled}
          onToggleLive={() => setLiveEnabled((v) => !v)}
          onViewScoreboard={() => navigate(`/games/${gameId}/scoreboard`)}
          maxNegotiationRounds={game?.resolvedConfig?.timing?.maxNegotiationRounds}
        />
      ) : (
        <CompletedGameGrid
          frames={frames}
          selectedPhase={selectedPhase}
          onSelectPhase={setSelectedPhase}
          powers={powers}
          powerModelIds={powerModelIds}
          modelCatalog={modelCatalog}
        />
      )}
    </ContentLayout>
  );
}

/**
 * Builds the "Score and Statistics" split-panel body from an authoritative
 * `BOARD_STATE` (pydip is the sole source of truth — see ADR 0001). Shared by
 * the live view and the completed-game grid so both show an identical score.
 */
function buildScorePanel(board: BoardPayload) {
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
    <SpaceBetween size="xs">
      <Header variant="h3">Score</Header>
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
  heading,
  statistics,
}: {
  heading: string;
  statistics: OrderStatistics[];
}) {
  return (
    <SpaceBetween size="xxs">
      <Header variant="h3">{heading}</Header>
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
    </SpaceBetween>
  );
}

function OrderStatisticsPanel({
  phase,
  phaseFrames,
  cumulativeFrames,
  powers,
}: {
  phase: string;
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
        heading={cumulative ? `Up to now: through ${phase}` : `This phase: ${phase}`}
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

function formatCost(value: number | null): string {
  return value === null
    ? "-"
    : value.toLocaleString("en-US", {
        style: "currency",
        currency: "USD",
        minimumFractionDigits: 4,
        maximumFractionDigits: 4,
      });
}

function TokenUsagePanel({
  frames,
  selectedPhase,
  powers,
  powerModelIds,
  modelCatalog,
}: {
  frames: Frame[];
  selectedPhase: string;
  powers: string[];
  powerModelIds: Record<string, string>;
  modelCatalog: ModelCatalogEntry[];
}) {
  const rows = aggregateTokenUsage(frames, selectedPhase, powers);
  const pricingByModel = new Map(modelCatalog.map((entry) => [entry.modelId, entry]));
  const costForActor = (actor: string, usage: (typeof rows)[number]["thisTurn"]): number | null => {
    const modelId = actor === "NARRATOR" ? NARRATOR_MODEL_ID : powerModelIds[actor];
    const pricing = modelId ? pricingByModel.get(modelId) : undefined;
    return pricing ? calculateTokenUsageCost(usage, pricing) : null;
  };
  const totalCost = (costs: Array<number | null>): number | null =>
    costs.every((cost) => cost !== null)
      ? costs.reduce((total, cost) => total + (cost ?? 0), 0)
      : null;
  const costRows = rows.map((row) => {
    if (row.actor !== "TOTAL") {
      return {
        ...row,
        thisTurnCost: costForActor(row.actor, row.thisTurn),
        accumulatedCost: costForActor(row.actor, row.accumulated),
      };
    }
    const actorRows = rows.filter((candidate) => candidate.actor !== "TOTAL");
    return {
      ...row,
      thisTurnCost: totalCost(
        actorRows.map((candidate) => costForActor(candidate.actor, candidate.thisTurn)),
      ),
      accumulatedCost: totalCost(
        actorRows.map((candidate) => costForActor(candidate.actor, candidate.accumulated)),
      ),
    };
  });
  const hasUsage = rows.some(
    (row) => row.accumulated.inputTokens + row.accumulated.outputTokens > 0,
  );

  if (!hasUsage) {
    return <Box>No token usage recorded.</Box>;
  }

  return (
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
          id: "callsThisTurn",
          header: "Calls this turn",
          cell: (item) => formatTokenCount(item.thisTurn.modelCallCount),
        },
        {
          id: "callsAccumulated",
          header: "Calls accumulated",
          cell: (item) => formatTokenCount(item.accumulated.modelCallCount),
        },
        {
          id: "costThisTurn",
          header: "Cost this turn",
          cell: (item) => formatCost(item.thisTurnCost),
        },
        {
          id: "costAccumulated",
          header: "Cost accumulated",
          cell: (item) => formatCost(item.accumulatedCost),
        },
        {
          id: "inputThisTurn",
          header: "Input this turn",
          cell: (item) => formatTokenCount(item.thisTurn.inputTokens),
        },
        {
          id: "inputAccumulated",
          header: "Input accumulated",
          cell: (item) => formatTokenCount(item.accumulated.inputTokens),
        },
        {
          id: "averageInputThisTurn",
          header: "Avg. input/call this turn",
          cell: (item) =>
            formatAverageInputPerCall(
              item.thisTurn.inputTokens,
              item.thisTurn.modelCallCount,
            ),
        },
        {
          id: "averageInputAccumulated",
          header: "Avg. input/call accumulated",
          cell: (item) =>
            formatAverageInputPerCall(
              item.accumulated.inputTokens,
              item.accumulated.modelCallCount,
            ),
        },
        {
          id: "outputThisTurn",
          header: "Output this turn",
          cell: (item) => formatTokenCount(item.thisTurn.outputTokens),
        },
        {
          id: "outputAccumulated",
          header: "Output accumulated",
          cell: (item) => formatTokenCount(item.accumulated.outputTokens),
        },
        {
          id: "cacheReadsThisTurn",
          header: "Cache reads this turn",
          cell: (item) => formatTokenCount(item.thisTurn.cacheReadInputTokens),
        },
        {
          id: "cacheReadsAccumulated",
          header: "Cache reads accumulated",
          cell: (item) => formatTokenCount(item.accumulated.cacheReadInputTokens),
        },
        {
          id: "cacheWritesThisTurn",
          header: "Cache writes this turn",
          cell: (item) => formatTokenCount(item.thisTurn.cacheWriteInputTokens),
        },
        {
          id: "cacheWritesAccumulated",
          header: "Cache writes accumulated",
          cell: (item) => formatTokenCount(item.accumulated.cacheWriteInputTokens),
        },
      ]}
      items={costRows}
      trackBy="actor"
      variant="embedded"
    />
  );
}

interface LiveViewProps {
  frames: Frame[];
  liveEnabled: boolean;
  onToggleLive: () => void;
  onViewScoreboard: () => void;
  maxNegotiationRounds?: number;
}

/**
 * Builds the detail tabs for a single phase's frames, grouped by the shared
 * stage-to-tab mapping. Adjudication follows the phase's agent activity, as
 * the final outcome. Empty tabs are omitted so the viewer only sees what
 * exists; when nothing is present the caller renders an explicit "No frames"
 * state.
 *
 * For negotiation frames the active round (from the frame payload) is surfaced
 * as a header inside the Negotiations tab so negotiation rounds within a single
 * phase group are visually distinct.
 */
function phaseDetailTabs(frames: Frame[]) {
  const byTab: Record<TurnTabId, Frame[]> = {
    narrator: [],
    negotiations: [],
    orders: [],
    cleanup: [],
  };
  frames.forEach((frame) => {
    const tab = tabForFrame(frame);
    if (tab) byTab[tab].push(frame);
  });

  const negotiationRounds = Array.from(
    new Set(
      byTab.negotiations
        .map((frame) => (frame.payload as { round?: unknown } | undefined)?.round)
        .filter((round): round is number | string => round != null),
    ),
  ).sort();
  const roundLabel =
    negotiationRounds.length > 0
      ? `Round(s) ${negotiationRounds
          .map((round) => Number(round))
          .join(", ")}`
      : undefined;

  const tabs = [
    {
      id: "narrator" as const,
      label: "Narrator & diaries",
      content: <FrameList frames={byTab.narrator} />,
    },
    {
      id: "negotiations" as const,
      label: "Negotiations",
      content: (
        <SpaceBetween size="xs">
          {roundLabel && (
            <Box color="text-body-secondary" fontSize="body-s">
              {roundLabel}
            </Box>
          )}
          <FrameList frames={byTab.negotiations} />
        </SpaceBetween>
      ),
    },
    {
      id: "orders" as const,
      label: "Orders",
      content: <FrameList frames={byTab.orders} />,
    },
    {
      id: "cleanup" as const,
      label: "Adjudication",
      content: <FrameList frames={byTab.cleanup} />,
    },
  ];
  return tabs.filter((tab) => byTab[tab.id].length > 0);
}

/**
 * The live "situation room": a persistent phase/season header with season
 * progress, the authoritative board (rendered directly from `BOARD_STATE`, no
 * animation in v1) alongside the current narration briefing, and a
 * phase-grouped activity timeline where each phase is an expandable section
 * showing its detail tabs.
 */
function LiveView({
  frames,
  liveEnabled,
  onToggleLive,
  onViewScoreboard,
  maxNegotiationRounds,
}: LiveViewProps) {
  const { setPanel } = useSplitPanel();

  const phase = latestPhaseInfo(frames, maxNegotiationRounds);
  const boardRef = latestBoard(frames);
  const narration = latestNarration(frames);
  const groups = useMemo(
    () => groupByPhase(frames, maxNegotiationRounds),
    [frames, maxNegotiationRounds],
  );
  const currentGroup = groups[groups.length - 1] ?? null;

  // A degraded narrator (DEGRADED_EVENT with stage NARRATION) should be surfaced
  // as "unavailable" in the briefing rather than silently leaving it blank.
  const narratorDegraded = useMemo(
    () =>
      frames.some(
        (frame) =>
          frame.type === "DEGRADED_EVENT" &&
          (frame.payload as Record<string, unknown>).stage === "NARRATION",
      ),
    [frames],
  );

  const currentPhase = phase?.label ?? "Game in progress";
  const seasonSteps = phase
    ? buildSeasonSteps(phase, seasonInNegotiation(frames, phase))
    : [];
  const [expandedPhase, setExpandedPhase] = useState<string | null>(null);

  // Newest-first phase sections.
  const timeline = useMemo(
    () => [...groups].reverse(),
    [groups],
  );
  const effectiveExpanded = expandedPhase ?? timeline[0]?.phase ?? null;
  const newestPhase = timeline[0]?.phase ?? null;

  // Score for the currently displayed authoritative board, refreshed as boards
  // arrive. Depend on the board's `sequence` (a stable primitive) rather than
  // the freshly-allocated `boardRef` object, which would have a new identity
  // every render and trigger an infinite update loop (React error #185).
  const boardSequence = boardRef?.sequence ?? null;
  useEffect(() => {
    const board = boardRef?.board;
    if (board) {
      setPanel({ header: "Score and Statistics", body: buildScorePanel(board) });
    }
    return () => {
      setPanel(null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [boardSequence]);

  return (
    <SpaceBetween size="m">
      {/* Phase / season header: always present so the viewer is never lost in time. */}
      <Container
        header={
          <Header
            variant="h2"
            actions={
              <SpaceBetween direction="horizontal" size="xs">
                <Button onClick={onToggleLive}>
                  {liveEnabled ? "Pause live updates" : "Resume live updates"}
                </Button>
                <Button onClick={onViewScoreboard}>View scoreboard</Button>
              </SpaceBetween>
            }
          >
            {currentPhase}
            {currentGroup && currentGroup.degraded > 0 && (
              <Badge color="red">{currentGroup.degraded} degraded</Badge>
            )}{" "}
            {liveEnabled ? (
              <StatusIndicator type="in-progress">Live</StatusIndicator>
            ) : (
              <StatusIndicator type="stopped">Paused</StatusIndicator>
            )}
          </Header>
        }
      >
        {seasonSteps.length > 0 ? (
          <Steps
            ariaLabel={`Season progress for ${currentPhase}`}
            orientation="horizontal"
            steps={seasonSteps.map((step) => ({
              status: step.statusType,
              header: step.label,
              details: step.details,
            }))}
          />
        ) : (
          <Box color="text-body-secondary">
            Waiting for the first phase to begin.
          </Box>
        )}
      </Container>

      {/* Workspace: the authoritative board on the left, the current briefing
          on the right. */}
      <Grid gridDefinition={[{ colspan: 4 }, { colspan: 8 }]}>
        <Container header={<Header variant="h3">Current board</Header>}>
          {boardRef ? (
            <div style={{ maxWidth: 500, margin: "0 auto" }}>
              <ReplayMap board={boardRef.board} />
            </div>
          ) : (
            <Box color="text-body-secondary">
              No board yet. The board updates from adjudicated results.
            </Box>
          )}
        </Container>

        <Container header={<Header variant="h3">Current briefing</Header>}>
          <div style={{ maxHeight: 460, overflowY: "auto" }}>
            {narration ? (
              <NarrationCard payload={narration.frame.payload} />
            ) : narratorDegraded ? (
              <Alert type="warning">
                The narrator is unavailable this season — no briefing is
                available.
              </Alert>
            ) : (
              <Box color="text-body-secondary">
                Waiting for the narrator to brief this season.
              </Box>
            )}
          </div>
        </Container>
      </Grid>

      {/* Phase-grouped activity timeline, newest first. Each phase is a section
          that expands into its detail tabs. */}
      <Container
        header={
          <Header
            variant="h3"
            actions={
              effectiveExpanded && effectiveExpanded !== newestPhase ? (
                <Button onClick={() => setExpandedPhase(null)}>
                  Follow live
                </Button>
              ) : undefined
            }
          >
            Activity
          </Header>
        }
      >
        <SpaceBetween size="m">
          {timeline.length === 0 ? (
            <Box color="text-body-secondary">No frames yet.</Box>
          ) : (
            timeline.map((group) => {
              const isExpanded = group.phase === effectiveExpanded;
              const groupFrames = frames.filter(
                (frame) => frame.phase === group.phase,
              );
              return (
                <div key={group.phase}>
                  <Divider>
                    <SpaceBetween direction="horizontal" size="xs">
                      <Button
                        variant={isExpanded ? "link" : "primary"}
                        onClick={() =>
                          setExpandedPhase(
                            isExpanded ? null : group.phase,
                          )
                        }
                      >
                        {group.label}
                      </Button>
                      {group.degraded > 0 && (
                        <Badge color="red">
                          {group.degraded} degraded
                        </Badge>
                      )}
                    </SpaceBetween>
                  </Divider>
                  {isExpanded ? (
                    (() => {
                      const tabs = phaseDetailTabs(groupFrames);
                      return tabs.length > 0 ? (
                        <Tabs tabs={tabs} />
                      ) : (
                        <Box color="text-body-secondary">No frames.</Box>
                      );
                    })()
                  ) : (
                    <Box color="text-body-secondary" fontSize="body-s">
                      {group.frameCount} frame(s) — expand to view.
                    </Box>
                  )}
                </div>
              );
            })
          )}
        </SpaceBetween>
      </Container>
    </SpaceBetween>
  );
}

interface TurnSummary {
  phase: string;
  frameCount: number;
  degraded: number;
  eliminated: boolean;
  gameEnd: boolean;
  endIndex: number;
  board?: BoardPayload;
}

function CompletedGameGrid({
  frames,
  selectedPhase,
  onSelectPhase,
  powers,
  powerModelIds,
  modelCatalog,
}: {
  frames: Frame[];
  selectedPhase: string | null;
  onSelectPhase: (phase: string | null) => void;
  powers: string[];
  powerModelIds: Record<string, string>;
  modelCatalog: ModelCatalogEntry[];
}) {
  const turns = useMemo(() => {
    const byPhase = new Map<string, TurnSummary>();
    frames.forEach((frame, index) => {
      const existing = byPhase.get(frame.phase);
      const turn: TurnSummary = existing ?? {
        phase: frame.phase,
        frameCount: 0,
        degraded: 0,
        eliminated: false,
        gameEnd: false,
        endIndex: index,
      };
      turn.frameCount += 1;
      turn.endIndex = index;
      if (frame.type === "DEGRADED_EVENT") turn.degraded += 1;
      if (frame.type === "ELIMINATION") turn.eliminated = true;
      if (frame.type === "GAME_END") turn.gameEnd = true;
      if (frame.type === "BOARD_STATE" && isBoardPayload(frame.payload))
        turn.board = frame.payload;
      byPhase.set(frame.phase, turn);
    });
    return [...byPhase.values()];
  }, [frames]);

  const effectivePhase =
    selectedPhase !== null && turns.some((turn) => turn.phase === selectedPhase)
      ? selectedPhase
      : (turns[turns.length - 1]?.phase ?? null);

  const selectedTurn =
    turns.find((turn) => turn.phase === effectivePhase) ?? null;
  const selectedFrames = useMemo(
    () =>
      selectedTurn
        ? frames.filter((frame) => frame.phase === selectedTurn.phase)
        : [],
    [frames, selectedTurn],
  );
  const framesByTab = useMemo(() => {
    const groups: Record<TurnTabId, Frame[]> = {
      narrator: [],
      negotiations: [],
      orders: [],
      cleanup: [],
    };
    selectedFrames.forEach((frame) => {
      const tab = tabForFrame(frame);
      if (tab) groups[tab].push(frame);
    });
    return groups;
  }, [selectedFrames]);

  // Current score (SCs and units per power) shown in the split view at the bottom of the page.
  // The panel starts collapsed; the user's open/closed choice lives in the SplitPanelProvider,
  // so it persists across turn changes and we only update the content here — never the open state.
  const { setPanel } = useSplitPanel();

  // Notable events aggregated across all turns (previously the Turns table column).
  const notableEvents = useMemo(
    () =>
      turns
        .map((turn) => ({
          phase: turn.phase,
          degraded: turn.degraded,
          eliminated: turn.eliminated,
          gameEnd: turn.gameEnd,
        }))
        .filter(
          (turn) => turn.degraded > 0 || turn.eliminated || turn.gameEnd,
        ),
    [turns],
  );
  useEffect(() => {
    const board = selectedTurn?.board;
    if (board) {
      setPanel({
        header: "Score and Statistics",
        body: (
          <Tabs
            tabs={[
              {
                id: "score",
                label: "Score",
                content: buildScorePanel(board),
              },
              {
                id: "notable-events",
                label: "Notable Events",
                content:
                  notableEvents.length === 0 ? (
                    <Box>No notable events yet.</Box>
                  ) : (
                    <Table
                      columnDefinitions={[
                        { id: "phase", header: "Phase", cell: (item) => item.phase },
                        {
                          id: "events",
                          header: "Events",
                          cell: (item) => (
                            <SpaceBetween direction="horizontal" size="xs">
                              {item.degraded > 0 && (
                                <Badge color="red">
                                  {item.degraded} degraded
                                </Badge>
                              )}
                              {item.eliminated && (
                                <Badge color="red">Elimination</Badge>
                              )}
                              {item.gameEnd && (
                                <Badge color="green">Game end</Badge>
                              )}
                            </SpaceBetween>
                          ),
                        },
                      ]}
                      items={notableEvents}
                      trackBy={(item) => item.phase}
                      variant="embedded"
                    />
                  ),
              },
              {
                id: "statistics",
                label: "Statistics",
                content: (
                  <OrderStatisticsPanel
                    phase={selectedTurn.phase}
                    phaseFrames={selectedFrames}
                    cumulativeFrames={frames.slice(0, selectedTurn.endIndex + 1)}
                    powers={powers}
                  />
                ),
              },
              {
                id: "tokens",
                label: "Tokens",
                content: (
                  <TokenUsagePanel
                    frames={frames.slice(0, selectedTurn.endIndex + 1)}
                    selectedPhase={selectedTurn.phase}
                    powers={powers}
                    powerModelIds={powerModelIds}
                    modelCatalog={modelCatalog}
                  />
                ),
              },
            ]}
          />
        ),
      });
    }
    return () => {
      setPanel(null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedTurn, notableEvents, frames, powers, powerModelIds, modelCatalog]);

  return (
    <Grid gridDefinition={[{ colspan: 2 }, { colspan: 6 }, { colspan: 4 }]}>
      <Container header={<Header variant="h2">Turns</Header>} fitHeight={true}>
        <Table
          columnDefinitions={[
            { id: "phase", header: "Phase", cell: (item) => item.phase },
            {
              id: "frameCount",
              header: "Frames",
              cell: (item) => item.frameCount,
            },
          ]}
          items={turns}
          trackBy="phase"
          selectionType="single"
          selectedItems={selectedTurn ? [selectedTurn] : []}
          onSelectionChange={({ detail }) =>
            onSelectPhase(detail.selectedItems[0]?.phase ?? null)
          }
          variant="embedded"
          empty={<Box textAlign="center">No frames yet.</Box>}
        />
      </Container>

      <Container header={<Header variant="h2">Map</Header>} fitHeight={true}>
        <ReplayMap board={selectedTurn?.board} />
      </Container>

      <Container header={<Header variant="h2">Details</Header>} fitHeight={true}>
        {/* Cap the height and scroll the content inside the box so the page
            itself doesn't grow as the frame tabs load. */}
        <div style={{ maxHeight: "80vh", overflowY: "scroll" }}>
        {selectedFrames.length === 0 ? (
          <Box>Select a turn to see its frames.</Box>
        ) : (
          <Tabs
            tabs={[
              {
                id: "narrator",
                label: "Narrator & diaries",
                content: <FrameList frames={framesByTab.narrator} />,
              },
              {
                id: "negotiations",
                label: "Negotiations",
                content: <FrameList frames={framesByTab.negotiations} />,
              },
              {
                id: "orders",
                label: "Orders",
                content: <FrameList frames={framesByTab.orders} />,
              },
              {
                id: "cleanup",
                label: "Adjudication",
                content: <FrameList frames={framesByTab.cleanup} />,
              },
            ]}
          />
        )}
        </div>
      </Container>
    </Grid>
  );
}

type TurnTabId = "narrator" | "negotiations" | "orders" | "cleanup";

// Maps a DEGRADED_EVENT's originating stage (see cdk/lib/orchestration-stack.ts) to the tab it
// should surface in, so a failed negotiation/order/etc. shows up next to its normal frames.
const STAGE_TAB: Record<string, TurnTabId> = {
  NARRATION: "narrator",
  DIARY: "narrator",
  NEGOTIATION: "negotiations",
  ORDERS: "orders",
  RETREATS: "orders",
  BUILDS: "orders",
};

// Maps a frame to the turn phase it belongs to: narration/diaries happen at turn start,
// then negotiations, then orders, then adjudication/cleanup.
function tabForFrame(frame: Frame): TurnTabId | null {
  switch (frame.type) {
    case "BOARD_STATE":
      return null;
    case "NARRATION":
    case "DIARY_ENTRY":
      return "narrator";
    case "MESSAGE":
    case "NEGOTIATION_READY":
      return "negotiations";
    case "ORDER_SUBMITTED":
      return "orders";
    case "DEGRADED_EVENT": {
      const stage = (frame.payload as Record<string, unknown>).stage;
      return (typeof stage === "string" && STAGE_TAB[stage]) || "cleanup";
    }
    default:
      return "cleanup";
  }
}

function FrameList({ frames }: { frames: Frame[] }) {
  return (
    <SpaceBetween size="xs">
      {frames.length === 0 ? (
        <Box>No frames.</Box>
      ) : (
        frames.map((frame) => <FrameLine key={frame.sequence} frame={frame} />)
      )}
    </SpaceBetween>
  );
}

function str(payload: Record<string, unknown>, key: string): string {
  return payload[key] == null ? "" : String(payload[key]);
}

function strArray(payload: Record<string, unknown>, key: string): string[] {
  return Array.isArray(payload[key]) ? (payload[key] as string[]) : [];
}

function NarrationCard({
  payload,
}: {
  payload: Record<string, unknown>;
}) {
  const overview = str(payload, "overview");
  const countries = (Array.isArray(payload["countries"])
    ? (payload["countries"] as Record<string, unknown>[])
    : []
  ).filter((entry) => entry != null && typeof entry === "object");
  const opportunities = strArray(payload, "opportunities");
  const summary = str(payload, "summary");

  if (!overview && countries.length === 0 && !summary) {
    return <Box>(no narration)</Box>;
  }

  return (
    <SpaceBetween size="m">
      {overview ? (
        <Box>
          <i>{overview}</i>
        </Box>
      ) : null}
      {countries.length > 0 ? (
        <SpaceBetween size="xs">
          {countries.map((entry, index) => (
            <Box key={index}>
              <PowerBadge power={String(entry["power"] ?? "")} />{" "}
              <i>{String(entry["note"] ?? "")}</i>
            </Box>
          ))}
        </SpaceBetween>
      ) : null}
      {opportunities.length > 0 ? (
        <Box>
          <b>Watch next:</b>
          <ul style={{ margin: "4px 0 0 16px" }}>
            {opportunities.map((opportunity, index) => (
              <li key={index}>{opportunity}</li>
            ))}
          </ul>
        </Box>
      ) : null}
      {summary ? (
        <Box color="text-body-secondary">
          <small>{summary}</small>
        </Box>
      ) : null}
    </SpaceBetween>
  );
}

function PowerBadge({ power }: { power: string }) {
  const palette = POWER_COLORS[power];
  return (
    <Badge
      style={
        palette
          ? {
              root: {
                background: palette.background,
                color: palette.color,
                borderColor: palette.borderColor,
              },
            }
          : undefined
      }
    >
      {power}
    </Badge>
  );
}

function formatOrder(order: {
  type: string;
  location: string;
  destination?: string;
  unitType?: string;
  source?: string;
}): string {
  if (order.type === "BUILD") {
    return `BUILD ${order.unitType ?? "UNIT"} ${order.location}`;
  }
  // SUPPORT always names the supported unit's territory (`source`) so it's unambiguous
  // whether this is a defensive hold-support or an offensive move-support, and of whom.
  if (order.type === "SUPPORT" && order.source) {
    return order.source === order.destination
      ? `${order.location} SUPPORT HOLD ${order.source}`
      : `${order.location} SUPPORT ${order.source} -> ${order.destination}`;
  }
  if (order.destination) {
    return `${order.type} ${order.location} -> ${order.destination}`;
  }
  return `${order.type} ${order.location}`;
}

function FrameLine({ frame }: { frame: Frame }) {
  const payload = frame.payload as Record<string, unknown>;
  switch (frame.type) {
    case "DEGRADED_EVENT": {
      if (str(payload, "fallback") === "SALVAGE") {
        const salvaged =
          (payload.orders as {
            type: string;
            location: string;
            destination?: string;
            unitType?: string;
            source?: string;
          }[]) ?? [];
        const rejected =
          (payload.rejected as {
            order: {
              type: string;
              location: string;
              destination?: string;
              unitType?: string;
              source?: string;
            };
            reason: string;
          }[]) ?? [];
        return (
          <SpaceBetween size="xxs">
            <Box>
              <PowerBadge power={str(payload, "power")} /> salvaged{" "}
              {salvaged.length} order(s):{" "}
              {salvaged.map((order) => formatOrder(order)).join("; ")}
            </Box>
            {rejected.length > 0 && (
              <Alert type="warning">
                {rejected.map(({ order, reason }, i) => (
                  <div key={i}>
                    {formatOrder(order)} — {reason}
                  </div>
                ))}
              </Alert>
            )}
          </SpaceBetween>
        );
      }
      return (
        <Alert type="warning">
          {str(payload, "power")} degraded ({str(payload, "reason")}) —
          fallback: {str(payload, "fallback")}
          {payload.detail ? `: ${str(payload, "detail")}` : ""}
        </Alert>
      );
    }
    case "MESSAGE":
      return (
        <Box>
          <PowerBadge power={str(payload, "from")} /> →{" "}
          <PowerBadge power={str(payload, "to")} /> {str(payload, "body")}
        </Box>
      );
    case "NEGOTIATION_READY":
      return (
        <Box color="text-body-secondary">
          <PowerBadge power={str(payload, "power")} /> is done negotiating this
          round (via {str(payload, "via")})
        </Box>
      );
    case "ORDER_SUBMITTED": {
      const orders =
        (payload.orders as {
          type: string;
          location: string;
          destination?: string;
          unitType?: string;
          source?: string;
        }[]) ?? [];
      return (
        <Box>
          <PowerBadge power={str(payload, "power")} />{" "}
          {orders.map((order) => formatOrder(order)).join("; ")}
        </Box>
      );
    }
    case "NARRATION":
      return <NarrationCard payload={payload} />;
    case "DIARY_ENTRY":
      return (
        <Box color="text-body-secondary">
          <PowerBadge power={str(payload, "power")} /> {str(payload, "summary")}
          {str(payload, "plan") ? (
            <Box color="text-body-secondary" fontSize="body-s">
              Plan: {str(payload, "plan")}
            </Box>
          ) : null}
        </Box>
      );
    case "ELIMINATION":
      return (
        <Alert type="error">
          Eliminated: {strArray(payload, "powers").join(", ")}
        </Alert>
      );
    case "GAME_END":
      return (
        <Alert type="success">
          Game end ({str(payload, "reason")}) — winner(s):{" "}
          {strArray(payload, "winners").join(", ")}
        </Alert>
      );
    case "ABORTED":
      return <Alert type="warning">Aborted — {str(payload, "reason")}</Alert>;
    case "BUDGET_STOPPED":
      return (
        <Alert type="warning">
          Budget reached (${str(payload, "totalSpendUsd")} of ${str(payload, "maxSpendUsd")})
        </Alert>
      );
    case "BOARD_STATE":
      return null;
    case "RESOLUTION": {
      const outcomes =
        (frame.payload as unknown as {
          type: string;
          location: string;
          destination?: string;
          unitType?: string;
          source?: string;
          power: string;
          result: string;
        }[]) ?? [];
      if (outcomes.length === 0) return null;
      return (
        <SpaceBetween size="xxs">
          {outcomes.map((outcome, index) => (
            <Box key={index} color="text-body-secondary">
              <PowerBadge power={outcome.power} /> {formatOrder(outcome)} —{" "}
              {outcome.result}
            </Box>
          ))}
        </SpaceBetween>
      );
    }
    default:
      return (
        <Box>
          [{frame.type}] {JSON.stringify(payload)}
        </Box>
      );
  }
}
