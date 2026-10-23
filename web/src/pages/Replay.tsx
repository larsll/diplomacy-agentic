import { useEffect, useMemo, useRef, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Grid from "@cloudscape-design/components/grid";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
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
  modelLabel,
} from "../api";
import ReplayMap from "../components/ReplayMap";
import { isBoardPayload } from "../components/replayMapSvg";
import type { BoardPayload } from "../components/replayMapSvg";
import ScoreStatisticsPanel, {
  type NotableEvent,
} from "../components/scoreStatisticsPanel";
import { FrameTabs } from "../components/replayParts";
import GameConfigModal from "../components/gameConfigModal";
import { PowerModelProvider } from "../components/powerBadge";
import {
  buildSeasonSteps,
  groupByPhase,
  latestBoard,
  latestPhaseInfo,
  seasonInNegotiation,
} from "../liveView";
import { useSplitPanel } from "../splitPanelContext";
import { getUserRole } from "../auth";

const POLL_INTERVAL_MS = 4000;

/**
 * Wraps FrameTabs in a PowerModelProvider so the PowerBadges in the detail
 * tabs (Diaries, Orders, Adjudication, …) show the game's per-power model —
 * the same tooltips the Score/Statistics/Tokens panels get.
 */
function PowerBadgeModel({
  frames,
  powerModelIds,
  modelCatalog,
}: {
  frames: Frame[];
  powerModelIds: Record<string, string>;
  modelCatalog: ModelCatalogEntry[];
}) {
  const resolve = (power: string) => {
    const modelId = powerModelIds[power];
    if (!modelId) return undefined;
    const entry = modelCatalog.find((c) => c.modelId === modelId);
    return entry ? modelLabel(entry) : modelId;
  };
  return (
    <PowerModelProvider resolve={resolve}>
      <FrameTabs frames={frames} />
    </PowerModelProvider>
  );
}

export default function Replay() {
  const { gameId = "" } = useParams();
  const navigate = useNavigate();
  // Abort is a creator-only action (issue #118); viewers get read access only.
  const canAbort = getUserRole() === "creator";
  const [game, setGame] = useState<GameDetail | null>(null);
  const [modelCatalog, setModelCatalog] = useState<ModelCatalogEntry[]>([]);
  const [frames, setFrames] = useState<Frame[]>([]);
  const [loading, setLoading] = useState(true);
  const [aborting, setAborting] = useState(false);
  const [liveEnabled, setLiveEnabled] = useState(true);
  const [pollError, setPollError] = useState<string | null>(null);
  // Phase selection is shared between the Turns table and the page title (Game - ID - Phase).
  const [selectedPhase, setSelectedPhase] = useState<string | null>(null);
  // Read-only inspection of the game's saved resolved configuration (issue #119).
  const [showConfig, setShowConfig] = useState(false);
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
    let cancelled = false;
    let inFlight = false;
    const interval = window.setInterval(async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const current = framesRef.current;
        const last = current[current.length - 1];
        const cursor = last ? frameCursorAfter(gameId, last.sequence) : undefined;
        const [page, detail] = await Promise.all([
          getFrames(gameId, cursor),
          getGame(gameId),
        ]);
        if (cancelled) return;
        if (page.frames.length > 0) {
          setFrames((prev) => Array.from(
            new Map([...prev, ...page.frames].map((frame) => [frame.sequence, frame])).values(),
          ));
        }
        setGame(detail);
        setPollError(null);
      } catch (error) {
        if (!cancelled) {
          setPollError(error instanceof Error ? error.message : "Unable to refresh the game.");
        }
      } finally {
        inFlight = false;
      }
    }, POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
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
    <>
      <ContentLayout
        header={
          <Header
            variant="h1"
            actions={
              <SpaceBetween direction="horizontal" size="xs">
                {/* Read-only inspection of the game's saved resolved config (issue #119).
                    Available to every role that can view the game, including viewers. */}
                <Button onClick={() => setShowConfig(true)}>
                  Game configuration
                </Button>
                {canAbort && isRunning ? (
                  <Button loading={aborting} onClick={handleAbort}>
                    Abort game
                  </Button>
                ) : null}
              </SpaceBetween>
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
        {pollError ? <Alert type="error">{pollError}</Alert> : null}
        {isRunning ? (
          <LiveView
            frames={frames}
            liveEnabled={liveEnabled}
            onToggleLive={() => setLiveEnabled((v) => !v)}
            onViewScoreboard={() => navigate(`/games/${gameId}/scoreboard`)}
            maxNegotiationRounds={game?.resolvedConfig?.timing?.maxNegotiationRounds}
            powers={powers}
            powerModelIds={powerModelIds}
            modelCatalog={modelCatalog}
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

      {/* Read-only, stateless: opening it preserves the viewer's live/replay
          selection, playback position, and split-panel state — and closing it
          triggers no API calls and resets nothing. */}
      <GameConfigModal
        visible={showConfig}
        onClose={() => setShowConfig(false)}
        config={game.resolvedConfig}
        modelCatalog={modelCatalog}
      />
    </>
  );
}

interface LiveViewProps {
  frames: Frame[];
  liveEnabled: boolean;
  onToggleLive: () => void;
  onViewScoreboard: () => void;
  maxNegotiationRounds?: number;
  powers: string[];
  powerModelIds: Record<string, string>;
  modelCatalog: ModelCatalogEntry[];
}

/**
 * The live "situation room": a persistent phase/season header with season
 * progress, the authoritative board (rendered directly from `BOARD_STATE`, no
 * animation in v1) alongside a phase-grouped activity timeline where each
 * phase is an expandable section showing its detail tabs, including narration.
 */
function LiveView({
  frames,
  liveEnabled,
  onToggleLive,
  onViewScoreboard,
  maxNegotiationRounds,
  powers,
  powerModelIds,
  modelCatalog,
}: LiveViewProps) {
  const { setPanel } = useSplitPanel();

  const phase = latestPhaseInfo(frames, maxNegotiationRounds);
  const boardRef = latestBoard(frames);
  const groups = useMemo(
    () => groupByPhase(frames, maxNegotiationRounds),
    [frames, maxNegotiationRounds],
  );
  const currentGroup = groups[groups.length - 1] ?? null;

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
  const selectedGroup = groups.find((group) => group.phase === effectiveExpanded);
  const selectedFrames = useMemo(
    () => frames.filter((frame) => frame.phase === effectiveExpanded),
    [frames, effectiveExpanded],
  );
  const selectedEndIndex = selectedGroup?.lastIndex ?? -1;
  const cumulativeFrames = useMemo(
    () => frames.slice(0, selectedEndIndex + 1),
    [frames, selectedEndIndex],
  );
  // A phase without its own board uses the last authoritative snapshot known
  // at that point, never a snapshot from a later phase.
  const selectedBoard = useMemo(() => latestBoard(cumulativeFrames), [cumulativeFrames]);

  // Notable events aggregated per phase (degraded / elimination / game end),
  // used by the shared split panel.
  const notableEvents = useMemo<NotableEvent[]>(() => {
    const byPhase = new Map<
      string,
      { degraded: number; eliminated: boolean; gameEnd: boolean }
    >();
    for (const frame of frames) {
      const entry =
        byPhase.get(frame.phase) ?? {
          degraded: 0,
          eliminated: false,
          gameEnd: false,
        };
      if (frame.type === "DEGRADED_EVENT") entry.degraded += 1;
      if (frame.type === "ELIMINATION") entry.eliminated = true;
      if (frame.type === "GAME_END") entry.gameEnd = true;
      byPhase.set(frame.phase, entry);
    }
    return Array.from(byPhase.entries())
      .map(([phase, entry]) => ({ phase, ...entry }))
      .filter((event) => event.degraded > 0 || event.eliminated || event.gameEnd);
  }, [frames]);

  useEffect(() => {
    if (selectedBoard && effectiveExpanded) {
      setPanel({
        header: "Score and Statistics",
        body: (
          <ScoreStatisticsPanel
            board={selectedBoard.board}
            selectedPhase={effectiveExpanded}
            phaseFrames={selectedFrames}
            cumulativeFrames={cumulativeFrames}
            notableEvents={notableEvents}
            powers={powers}
            powerModelIds={powerModelIds}
            modelCatalog={modelCatalog}
          />
        ),
      });
    }
    return () => {
      setPanel(null);
    };
  }, [selectedBoard, effectiveExpanded, selectedFrames, cumulativeFrames, notableEvents, powers, powerModelIds, modelCatalog, setPanel]);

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
              statusIconAriaLabel: step.status,
              header: (
                <span aria-current={step.status === "current" ? "step" : undefined}>
                  {step.status === "current" ? <strong>{step.label}</strong> : step.label}
                </span>
              ),
              details: step.details,
            }))}
          />
        ) : (
          <Box color="text-body-secondary">
            Waiting for the first phase to begin.
          </Box>
        )}
      </Container>

      <Grid gridDefinition={[{ colspan: 4 }, { colspan: 8 }]}>
        <Container header={<Header variant="h3">Current board</Header>}>
          {boardRef ? (
            <ReplayMap board={boardRef.board} />
          ) : (
            <Box color="text-body-secondary">
              No board yet. The board updates from adjudicated results.
            </Box>
          )}
        </Container>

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
                      <PowerBadgeModel frames={groupFrames} powerModelIds={powerModelIds} modelCatalog={modelCatalog} />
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
      </Grid>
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

  // Current score (SCs and units per power) shown in the split view at the bottom of the page.
  // The panel starts collapsed; the user's open/closed choice lives in the SplitPanelProvider,
  // so it persists across turn changes and we only update the content here — never the open state.
  const { setPanel } = useSplitPanel();

  // Notable events aggregated across all turns (previously the Turns table column).
  const notableEvents = useMemo<NotableEvent[]>(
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
          <ScoreStatisticsPanel
            board={board}
            selectedPhase={selectedTurn.phase}
            phaseFrames={selectedFrames}
            cumulativeFrames={frames.slice(0, selectedTurn.endIndex + 1)}
            notableEvents={notableEvents}
            powers={powers}
            powerModelIds={powerModelIds}
            modelCatalog={modelCatalog}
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
          <PowerBadgeModel frames={selectedFrames} powerModelIds={powerModelIds} modelCatalog={modelCatalog} />
        )}
        </div>
      </Container>
    </Grid>
  );
}
