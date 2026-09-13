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
import Tabs from "@cloudscape-design/components/tabs";
import { useNavigate, useParams } from "react-router-dom";

import type { Frame, GameDetail } from "../api";
import {
  GAME_STATUS_INDICATOR_TYPE,
  abortGame,
  frameCursorAfter,
  getFrames,
  getGame,
} from "../api";
import ReplayMap from "../components/ReplayMap";
import { isBoardPayload } from "../components/replayMapSvg";
import type { BoardPayload } from "../components/replayMapSvg";
import { POWER_COLORS } from "../replayMapData";
import { useSplitPanel } from "../splitPanelContext";

const POLL_INTERVAL_MS = 4000;

export default function Replay() {
  const { gameId = "" } = useParams();
  const navigate = useNavigate();
  const [game, setGame] = useState<GameDetail | null>(null);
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
      const detail = await getGame(gameId);
      const allFrames: Frame[] = [];
      let cursor: string | undefined;
      do {
        const page = await getFrames(gameId, cursor);
        allFrames.push(...page.frames);
        cursor = page.nextCursor;
      } while (cursor && allFrames.length < 5000);
      if (!cancelled) {
        setGame(detail);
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
        <LiveFrameFeed
          frames={frames}
          liveEnabled={liveEnabled}
          onToggleLive={() => setLiveEnabled((v) => !v)}
          onViewScoreboard={() => navigate(`/games/${gameId}/scoreboard`)}
        />
      ) : (
        <CompletedGameGrid
          frames={frames}
          selectedPhase={selectedPhase}
          onSelectPhase={setSelectedPhase}
        />
      )}
    </ContentLayout>
  );
}

function LiveFrameFeed({
  frames,
  liveEnabled,
  onToggleLive,
  onViewScoreboard,
}: {
  frames: Frame[];
  liveEnabled: boolean;
  onToggleLive: () => void;
  onViewScoreboard: () => void;
}) {
  return (
    <SpaceBetween size="l">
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
            Live feed{" "}
            {liveEnabled ? (
              <StatusIndicator type="in-progress">Live</StatusIndicator>
            ) : (
              <StatusIndicator type="stopped">Paused</StatusIndicator>
            )}
          </Header>
        }
      >
        <SpaceBetween size="xs">
          {frames.length === 0 ? (
            <Box>No frames yet.</Box>
          ) : (
            [...frames]
              .reverse()
              .map((frame) => <FrameLine key={frame.sequence} frame={frame} />)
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
}: {
  frames: Frame[];
  selectedPhase: string | null;
  onSelectPhase: (phase: string | null) => void;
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
    selectedFrames.forEach((frame) => groups[tabForFrame(frame)].push(frame));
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
      setPanel({
        header: "Score and Statistics",
        body: (
          <SpaceBetween size="l">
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
            <SpaceBetween size="xs">
              <Header variant="h3">Notable events</Header>
              {notableEvents.length === 0 ? (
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
              )}
            </SpaceBetween>
          </SpaceBetween>
        ),
      });
    }
    return () => {
      setPanel(null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedTurn]);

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
function tabForFrame(frame: Frame): TurnTabId {
  switch (frame.type) {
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
    <Container header={<Header variant="h3">Narration</Header>}>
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
    </Container>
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
}): string {
  if (order.type === "BUILD") {
    return `BUILD ${order.unitType ?? "UNIT"} ${order.location}`;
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
          }[]) ?? [];
        const rejected =
          (payload.rejected as {
            order: {
              type: string;
              location: string;
              destination?: string;
              unitType?: string;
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
    case "BOARD_STATE":
      return (
        <Box>
          <b>Phase: {str(payload, "phase")}</b>
        </Box>
      );
    case "RESOLUTION": {
      const outcomes =
        (frame.payload as unknown as {
          type: string;
          location: string;
          destination?: string;
          unitType?: string;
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
