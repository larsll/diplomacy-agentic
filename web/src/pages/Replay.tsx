import { useEffect, useMemo, useRef, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import ExpandableSection from "@cloudscape-design/components/expandable-section";
import ContentLayout from "@cloudscape-design/components/content-layout";
import Grid from "@cloudscape-design/components/grid";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Divider from "@cloudscape-design/components/divider";
import Steps from "@cloudscape-design/components/steps";
import { useNavigate, useParams } from "react-router-dom";

import type { Frame, GameDetail, ModelCatalogEntry, ModelRef, ProviderStatus } from "../api";
import {
  GAME_STATUS_INDICATOR_TYPE,
  abortGame,
  frameCursorAfter,
  findCatalogEntry,
  getConfig,
  getGame,
  resolveModelLabel,
  reasoningLabel,
} from "../api";
import { MAX_FRAMES, loadFrames, mergeFrames } from "../frameLoader";
import ReplayMap from "../components/ReplayMap";
import { isBoardPayload } from "../components/replayMapSvg";
import type { BoardPayload } from "../components/replayMapSvg";
import ScoreStatisticsPanel, {
  type NotableEvent,
} from "../components/scoreStatisticsPanel";
import { FrameTabs } from "../components/replayParts";
import { detailPositions, stepDetail, type TurnTabId } from "../components/replayFrameHelpers";
import { usePhaseMap } from "../components/usePhaseMap";
import TurnNavigator from "../components/turnNavigator";
import { useTurnKeyboardShortcuts } from "../components/turnNavigatorHelpers";
import GameConfigModal from "../components/gameConfigModal";
import { PowerModelProvider } from "../components/powerBadge";
import {
  attachPhaselessFrames,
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
  powerModels,
  modelCatalog,
  providers,
  onActiveTabChange,
  selectedTab,
  onSelectedTabChange,
}: {
  frames: Frame[];
  powerModels: Record<string, ModelRef>;
  modelCatalog: ModelCatalogEntry[];
  providers?: ProviderStatus[];
  onActiveTabChange?: (tab: TurnTabId | null) => void;
  selectedTab?: TurnTabId | null;
  onSelectedTabChange?: (tab: TurnTabId) => void;
}) {
  const resolve = (power: string) => {
    const model = powerModels[power];
    return model ? resolveModelLabel(modelCatalog, model, providers) : undefined;
  };
  return (
    <PowerModelProvider resolve={resolve}>
      <FrameTabs
        frames={frames}
        onActiveTabChange={onActiveTabChange}
        selectedTab={selectedTab}
        onSelectedTabChange={onSelectedTabChange}
      />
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
  const [providers, setProviders] = useState<ProviderStatus[] | undefined>(undefined);
  const [frames, setFrames] = useState<Frame[]>([]);
  const [firstPageLoaded, setFirstPageLoaded] = useState(false);
  const [framesLoading, setFramesLoading] = useState(true);
  const [aborting, setAborting] = useState(false);
  const [liveEnabled, setLiveEnabled] = useState(true);
  const [pollError, setPollError] = useState<string | null>(null);
  const [framesTruncated, setFramesTruncated] = useState(false);
  const [abortError, setAbortError] = useState<string | null>(null);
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
    // The page renders as soon as the game detail and the first page of frames are in; later
    // pages are appended as they arrive, so a long game starts showing before it has fully loaded.
    async function loadDetail() {
      const [detail, config] = await Promise.all([getGame(gameId), getConfig().catch(() => null)]);
      if (cancelled) return;
      setGame(detail);
      setModelCatalog(config?.modelCatalog ?? []);
      setProviders(config?.providers);
    }
    async function loadInitialFrames() {
      try {
        const loaded = await loadFrames(gameId, {
          isCancelled: () => cancelled,
          onPage: (collected) => {
            setFrames([...collected]);
            setFirstPageLoaded(true);
          },
        });
        if (!cancelled) setFramesTruncated(loaded.truncated);
      } catch (error) {
        // A failed later page leaves what has loaded on screen; live polling resumes from the
        // last loaded frame once loading stops.
        if (!cancelled) {
          setPollError(error instanceof Error ? error.message : "Unable to load the game.");
        }
      }
      if (!cancelled) setFramesLoading(false);
    }
    loadDetail().catch((error) => {
      if (!cancelled) {
        setPollError(error instanceof Error ? error.message : "Unable to load the game.");
      }
    });
    loadInitialFrames();
    return () => {
      cancelled = true;
    };
  }, [gameId]);

  // Live mode: poll for frames written since the last one seen, and for the game's own status
  // (so the view can drop out of live mode as soon as the game finishes).
  useEffect(() => {
    if (!game || game.status !== "RUNNING" || !liveEnabled || framesLoading) return;
    let cancelled = false;
    let inFlight = false;
    const interval = window.setInterval(async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        // Status is read before the frames: a game writes its terminal frame before it flips to
        // a terminal status, so a finished status always arrives together with all its frames.
        const detail = await getGame(gameId);
        const current = framesRef.current;
        const last = current[current.length - 1];
        const cursor = last ? frameCursorAfter(gameId, last.sequence) : undefined;
        const page = await loadFrames(gameId, { cursor, isCancelled: () => cancelled });
        if (cancelled) return;
        setFrames((prev) => mergeFrames(prev, page.frames));
        if (page.truncated) setFramesTruncated(true);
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
  }, [gameId, game?.status, liveEnabled, framesLoading]);

  const displayFrames = useMemo(() => attachPhaselessFrames(frames), [frames]);
  const powers = useMemo(
    () => (game ? Object.keys(game.resolvedConfig.powers).sort() : []),
    [game],
  );
  const powerModels = useMemo(
    () =>
      game
        ? Object.fromEntries(
            Object.entries(game.resolvedConfig.powers).map(([power, selection]) => [
              power,
              { provider: selection.provider, modelId: selection.modelId },
            ]),
          )
        : {},
    [game],
  );

  if (!firstPageLoaded || !game) {
    return (
      <Box padding="l">
        {pollError ? <Alert type="error">{pollError}</Alert> : "Loading…"}
      </Box>
    );
  }

  const isRunning = game.status === "RUNNING";

  const latestPhase = (() => {
    let last: string | undefined;
    for (const frame of displayFrames) last = frame.phase;
    return last;
  })();
  const titlePhase = selectedPhase ?? latestPhase;

  // Re-reads the game and everything written since the last frame we hold.
  async function resync() {
    const detail = await getGame(gameId);
    const last = framesRef.current[framesRef.current.length - 1];
    const cursor = last ? frameCursorAfter(gameId, last.sequence) : undefined;
    const page = await loadFrames(gameId, { cursor });
    setFrames((prev) => mergeFrames(prev, page.frames));
    if (page.truncated) setFramesTruncated(true);
    setGame(detail);
  }

  async function handleAbort() {
    setAborting(true);
    setAbortError(null);
    try {
      await abortGame(gameId);
    } catch (error) {
      setAbortError(error instanceof Error ? error.message : "Unable to abort the game.");
    }
    // Success or not, show what the server now says (e.g. the game had already finished).
    try {
      await resync();
    } catch (error) {
      setPollError(error instanceof Error ? error.message : "Unable to refresh the game.");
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
            description={
              Object.entries(game.resolvedConfig.powers)
                .flatMap(([power, selection]) =>
                  selection.reasoningLevel
                    ? [`${power}: ${reasoningLabel(findCatalogEntry(modelCatalog, selection), selection.reasoningLevel)}`]
                    : [],
                ).join(" · ") || undefined
            }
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
        {abortError ? <Alert type="error" header="Abort failed">{abortError}</Alert> : null}
        {framesTruncated ? (
          <Alert type="warning" header="Frame limit reached">
            This game has more frames than the viewer loads ({MAX_FRAMES.toLocaleString()}), so the
            latest turns are not shown.
          </Alert>
        ) : null}
        {framesLoading ? (
          <StatusIndicator type="loading">
            Loading frames ({frames.length} so far)…
          </StatusIndicator>
        ) : null}
        {isRunning ? (
          <LiveView
            frames={displayFrames}
            liveEnabled={liveEnabled}
            onToggleLive={() => setLiveEnabled((v) => !v)}
            onViewScoreboard={() => navigate(`/games/${gameId}/scoreboard`)}
            maxNegotiationRounds={game?.resolvedConfig?.timing?.maxNegotiationRounds}
            powers={powers}
            powerModels={powerModels}
            modelCatalog={modelCatalog}
            providers={providers}
          />
        ) : (
          <CompletedGameGrid
            frames={displayFrames}
            selectedPhase={selectedPhase}
            onSelectPhase={setSelectedPhase}
            powers={powers}
            powerModels={powerModels}
            modelCatalog={modelCatalog}
            providers={providers}
            loading={framesLoading}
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
        providers={providers}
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
  powerModels: Record<string, ModelRef>;
  modelCatalog: ModelCatalogEntry[];
  providers?: ProviderStatus[];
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
  powerModels,
  modelCatalog,
  providers,
}: LiveViewProps) {
  const { setPanel } = useSplitPanel();

  const phase = latestPhaseInfo(frames, maxNegotiationRounds);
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
  const phaseMap = usePhaseMap(selectedBoard?.board, selectedFrames, effectiveExpanded);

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
            powerModels={powerModels}
            modelCatalog={modelCatalog}
            providers={providers}
          />
        ),
      });
    }
    return () => {
      setPanel(null);
    };
  }, [selectedBoard, effectiveExpanded, selectedFrames, cumulativeFrames, notableEvents, powers, powerModels, modelCatalog, providers, setPanel]);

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

      <Grid gridDefinition={[{ colspan: { default: 12, xl: 4 } }, { colspan: { default: 12, xl: 8 } }]}>
        <Container header={<Header variant="h3">Current board</Header>}>
          {phaseMap.board ? (
            <ReplayMap
              board={phaseMap.board}
              orders={phaseMap.orders}
              dislodged={phaseMap.dislodged}
              adjustments={phaseMap.adjustments}
            />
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
                      <PowerBadgeModel frames={groupFrames} powerModels={powerModels} modelCatalog={modelCatalog} providers={providers} onActiveTabChange={phaseMap.setActiveDetailTab} />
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

const FAILED_FRAME_TYPES: ReadonlySet<string> = new Set([
  "ABORTED",
  "GAME_ABORTED",
  "BUDGET_STOPPED",
]);

interface TurnSummary {
  phase: string;
  degraded: number;
  eliminated: boolean;
  gameEnd: boolean;
  failed: boolean;
  endIndex: number;
  board?: BoardPayload;
}

function CompletedGameGrid({
  frames,
  selectedPhase,
  onSelectPhase,
  powers,
  powerModels,
  modelCatalog,
  providers,
  loading,
}: {
  frames: Frame[];
  selectedPhase: string | null;
  onSelectPhase: (phase: string | null) => void;
  loading: boolean;
  powers: string[];
  powerModels: Record<string, ModelRef>;
  modelCatalog: ModelCatalogEntry[];
  providers?: ProviderStatus[];
}) {
  const turns = useMemo(() => {
    const byPhase = new Map<string, TurnSummary>();
    frames.forEach((frame, index) => {
      const existing = byPhase.get(frame.phase);
      const turn: TurnSummary = existing ?? {
        phase: frame.phase,
        degraded: 0,
        eliminated: false,
        gameEnd: false,
        failed: false,
        endIndex: index,
      };
      turn.endIndex = index;
      if (frame.type === "DEGRADED_EVENT") turn.degraded += 1;
      if (frame.type === "ELIMINATION") turn.eliminated = true;
      if (frame.type === "GAME_END") turn.gameEnd = true;
      if (FAILED_FRAME_TYPES.has(frame.type)) turn.failed = true;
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

  // The viewer's tab choice lives here so the navigator's tab buttons can drive it across phases.
  const [selectedTab, setSelectedTab] = useState<TurnTabId | null>(null);
  const [mapOpen, setMapOpen] = useState(true);

  // The Orders and Adjudication detail tabs draw their orders as arrows on the map.
  const phaseMap = usePhaseMap(selectedTurn?.board, selectedFrames, selectedTurn?.phase ?? null);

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
            powerModels={powerModels}
            modelCatalog={modelCatalog}
            providers={providers}
          />
        ),
      });
    }
    return () => {
      setPanel(null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedTurn, notableEvents, frames, powers, powerModels, modelCatalog, providers]);

  // The turn list lives in the app's left navigation, so the page itself only holds map and details.
  const { setNavigationContent } = useSplitPanel();
  const positions = useMemo(() => detailPositions(frames), [frames]);
  const stepTo = (direction: -1 | 1) => {
    const target = stepDetail(
      positions,
      { phase: selectedTurn?.phase ?? null, tab: phaseMap.activeDetailTab },
      direction,
    );
    if (!target) return null;
    return () => {
      onSelectPhase(target.phase);
      setSelectedTab(target.tab);
    };
  };
  const detailStep = { previous: stepTo(-1), next: stepTo(1) };
  useTurnKeyboardShortcuts(turns, effectivePhase, onSelectPhase, detailStep);
  useEffect(() => {
    setNavigationContent(
      turns.length === 0
        ? null
        : {
            header: "Turns",
            body: (
              <TurnNavigator
                turns={turns}
                selectedPhase={effectivePhase}
                onSelectPhase={onSelectPhase}
                loading={loading}
                detailStep={detailStep}
              />
            ),
          },
    );
    return () => {
      setNavigationContent(null);
    };
    // detailStep is rebuilt every render from the values below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [turns, effectivePhase, onSelectPhase, loading, setNavigationContent, positions, selectedTurn, phaseMap.activeDetailTab]);

  return (
    // A collapsed map gives the details the full width.
    <Grid
      gridDefinition={
        mapOpen
          ? [{ colspan: { default: 12, xl: 5 } }, { colspan: { default: 12, xl: 7 } }]
          : [{ colspan: 12 }, { colspan: 12 }]
      }
    >
      <ExpandableSection
        variant="container"
        headerText="Map"
        expanded={mapOpen}
        onChange={({ detail }) => setMapOpen(detail.expanded)}
      >
        <ReplayMap
          board={phaseMap.board}
          orders={phaseMap.orders}
          dislodged={phaseMap.dislodged}
          adjustments={phaseMap.adjustments}
        />
      </ExpandableSection>

      <Container header={<Header variant="h2">Details</Header>} fitHeight={true}>
        {/* Cap the height and scroll the content inside the box so the page
            itself doesn't grow as the frame tabs load. */}
        <div style={{ maxHeight: "80vh", overflowY: "scroll" }}>
        {selectedFrames.length === 0 ? (
          <Box>Select a turn to see its frames.</Box>
        ) : (
          <PowerBadgeModel
            frames={selectedFrames}
            powerModels={powerModels}
            modelCatalog={modelCatalog}
            providers={providers}
            onActiveTabChange={phaseMap.setActiveDetailTab}
            selectedTab={selectedTab}
            onSelectedTabChange={setSelectedTab}
          />
        )}
        </div>
      </Container>
    </Grid>
  );
}
