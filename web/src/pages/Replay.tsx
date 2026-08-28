import { useEffect, useRef, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Badge from "@cloudscape-design/components/badge";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import ColumnLayout from "@cloudscape-design/components/column-layout";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SegmentedControl from "@cloudscape-design/components/segmented-control";
import SpaceBetween from "@cloudscape-design/components/space-between";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import Table from "@cloudscape-design/components/table";
import { useNavigate, useParams } from "react-router-dom";

import type { Frame, GameDetail } from "../api";
import { abortGame, getFrames, getGame } from "../api";

const SPEEDS = [
  { text: "1x", id: "1000" },
  { text: "4x", id: "250" },
  { text: "10x", id: "100" },
];

export default function Replay() {
  const { gameId = "" } = useParams();
  const navigate = useNavigate();
  const [game, setGame] = useState<GameDetail | null>(null);
  const [frames, setFrames] = useState<Frame[]>([]);
  const [cursorIndex, setCursorIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speedMs, setSpeedMs] = useState("1000");
  const [loading, setLoading] = useState(true);
  const [aborting, setAborting] = useState(false);
  const timerRef = useRef<number | undefined>(undefined);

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
        setCursorIndex(allFrames.length);
        setLoading(false);
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [gameId]);

  useEffect(() => {
    if (!playing) return;
    timerRef.current = window.setInterval(() => {
      setCursorIndex((current) => {
        if (current >= frames.length) {
          setPlaying(false);
          return current;
        }
        return current + 1;
      });
    }, Number(speedMs));
    return () => window.clearInterval(timerRef.current);
  }, [playing, speedMs, frames.length]);

  if (loading || !game) return <Box padding="l">Loading…</Box>;

  const visibleFrames = frames.slice(0, cursorIndex);
  const boardFrame = [...visibleFrames].reverse().find((frame) => frame.type === "BOARD_STATE");
  const boardPayload = boardFrame?.payload as
    | { phase: string; units: { power: string; type: string; location: string }[]; supplyCenters: Record<string, string[]> }
    | undefined;

  async function handleAbort() {
    setAborting(true);
    try {
      await abortGame(gameId);
      setGame((current) => (current ? { ...current, status: "ABORTED" } : current));
    } finally {
      setAborting(false);
    }
  }

  return (
    <SpaceBetween size="l">
      <Header
        variant="h1"
        actions={
          game.status === "RUNNING" ? (
            <Button loading={aborting} onClick={handleAbort}>
              Abort game
            </Button>
          ) : undefined
        }
      >
        Game {gameId} — <StatusIndicator type={game.status === "RUNNING" ? "in-progress" : "success"}>{game.status}</StatusIndicator>
      </Header>

      <ColumnLayout columns={2}>
        <Container header={<Header variant="h2">Board state{boardPayload ? ` — ${boardPayload.phase}` : ""}</Header>}>
          {boardPayload ? (
            <Table
              columnDefinitions={[
                { id: "power", header: "Power", cell: (item) => item.power },
                { id: "units", header: "Units", cell: (item) => item.unitCount },
                { id: "centers", header: "Supply centers", cell: (item) => item.centerCount },
              ]}
              items={Object.keys(boardPayload.supplyCenters).map((power) => ({
                power,
                unitCount: boardPayload.units.filter((unit) => unit.power === power).length,
                centerCount: boardPayload.supplyCenters[power].length,
              }))}
              variant="embedded"
            />
          ) : (
            <Box>No board state yet.</Box>
          )}
        </Container>

        <Container
          header={<Header variant="h2">Playback</Header>}
        >
          <SpaceBetween size="s">
            <SpaceBetween direction="horizontal" size="xs">
              <Button onClick={() => setPlaying((current) => !current)} disabled={cursorIndex >= frames.length && !playing}>
                {playing ? "Pause" : "Play"}
              </Button>
              <Button onClick={() => setCursorIndex((current) => Math.max(0, current - 1))}>Step back</Button>
              <Button onClick={() => setCursorIndex((current) => Math.min(frames.length, current + 1))}>Step forward</Button>
              <Button onClick={() => setCursorIndex(frames.length)}>Skip to end</Button>
            </SpaceBetween>
            <SegmentedControl
              selectedId={speedMs}
              onChange={({ detail }) => setSpeedMs(detail.selectedId)}
              options={SPEEDS}
              label="Playback speed"
            />
            <Box>
              Frame {cursorIndex} of {frames.length}
            </Box>
            <Button onClick={() => navigate(`/games/${gameId}/scoreboard`)}>View scoreboard</Button>
          </SpaceBetween>
        </Container>
      </ColumnLayout>

      <Container header={<Header variant="h2">Log</Header>}>
        <SpaceBetween size="xs">
          {[...visibleFrames].reverse().map((frame) => (
            <FrameLine key={frame.sequence} frame={frame} />
          ))}
        </SpaceBetween>
      </Container>
    </SpaceBetween>
  );
}

function str(payload: Record<string, unknown>, key: string): string {
  return payload[key] == null ? "" : String(payload[key]);
}

function strArray(payload: Record<string, unknown>, key: string): string[] {
  return Array.isArray(payload[key]) ? (payload[key] as string[]) : [];
}

function FrameLine({ frame }: { frame: Frame }) {
  const payload = frame.payload as Record<string, unknown>;
  switch (frame.type) {
    case "DEGRADED_EVENT":
      return (
        <Alert type="warning">
          {str(payload, "power")} degraded ({str(payload, "reason")}) — fallback: {str(payload, "fallback")}
          {payload.detail ? `: ${str(payload, "detail")}` : ""}
        </Alert>
      );
    case "MESSAGE":
      return (
        <Box>
          <Badge color="blue">
            {str(payload, "from")} → {str(payload, "to")}
          </Badge>{" "}
          {str(payload, "body")}
        </Box>
      );
    case "ORDER_SUBMITTED": {
      const orders = (payload.orders as { type: string; location: string; destination?: string }[]) ?? [];
      return (
        <Box>
          <b>{str(payload, "power")}</b> orders:{" "}
          {orders
            .map((order) => `${order.type} ${order.location}${order.destination ? ` -> ${order.destination}` : ""}`)
            .join("; ")}
        </Box>
      );
    }
    case "NARRATION":
      return (
        <Box>
          <i>{str(payload, "bulletin")}</i>
        </Box>
      );
    case "DIARY_ENTRY":
      return (
        <Box color="text-body-secondary">
          {str(payload, "power")} diary: {str(payload, "summary")}
        </Box>
      );
    case "ELIMINATION":
      return <Alert type="error">Eliminated: {strArray(payload, "powers").join(", ")}</Alert>;
    case "GAME_END":
      return (
        <Alert type="success">
          Game end ({str(payload, "reason")}) — winner(s): {strArray(payload, "winners").join(", ")}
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
    case "RESOLUTION":
      return <Box color="text-body-secondary">Adjudicating…</Box>;
    default:
      return (
        <Box>
          [{frame.type}] {JSON.stringify(payload)}
        </Box>
      );
  }
}
