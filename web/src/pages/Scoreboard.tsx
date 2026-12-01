import { useEffect, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import Box from "@cloudscape-design/components/box";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";
import { useParams } from "react-router-dom";

import type { Frame } from "../api";
import { MAX_FRAMES, loadFrames } from "../frameLoader";
import { isBoardPayload } from "../components/replayMapSvg";
import RetryStatisticsPanel from "../components/retryStatisticsPanel";
import { COMPLIANCE_REASONS } from "../degradeReasons";

interface DegradedCounts {
  ILLEGAL_ORDER: number;
  MALFORMED_OUTPUT: number;
  TIMEOUT: number;
  OTHER: number;
}

const EMPTY_COUNTS: DegradedCounts = { ILLEGAL_ORDER: 0, MALFORMED_OUTPUT: 0, TIMEOUT: 0, OTHER: 0 };

export default function Scoreboard() {
  const { gameId = "" } = useParams();
  const [loading, setLoading] = useState(true);
  const [supplyCenterTrajectory, setSupplyCenterTrajectory] = useState<
    { phase: string; counts: Record<string, number> }[]
  >([]);
  const [degradedByPower, setDegradedByPower] = useState<Record<string, DegradedCounts>>({});
  const [frames, setFrames] = useState<Frame[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [truncated, setTruncated] = useState(false);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const loaded = await loadFrames(gameId, { isCancelled: () => cancelled });
      if (cancelled) return;
      const allFrames = loaded.frames;

      const trajectory: { phase: string; counts: Record<string, number> }[] = [];
      const degraded: Record<string, DegradedCounts> = {};
      const degradedEvents: { power: string; reason: string }[] = [];
      const seats = new Set<string>();
      for (const frame of allFrames) {
        const payload = frame.payload as Record<string, unknown>;
        if (frame.type === "BOARD_STATE") {
          if (!isBoardPayload(payload)) continue;
          const counts = Object.fromEntries(
            Object.entries(payload.supplyCenters).map(([power, territories]) => [
              power,
              territories.length,
            ])
          );
          trajectory.push({ phase: payload.phase, counts });
          for (const power of Object.keys(counts)) seats.add(power);
        } else if (frame.type === "DEGRADED_EVENT") {
          const power = payload.power as string;
          const reason = payload.reason as string;
          degradedEvents.push({ power, reason });
        }
      }
      // Narrator and other non-seat actors also degrade; they are not a power's rules compliance.
      for (const { power, reason } of degradedEvents) {
        if (seats.has(power)) {
          degraded[power] = degraded[power] ?? { ...EMPTY_COUNTS };
          const bucket = (COMPLIANCE_REASONS as readonly string[]).includes(reason)
            ? (reason as (typeof COMPLIANCE_REASONS)[number])
            : "OTHER";
          degraded[power][bucket] += 1;
        }
      }
      setSupplyCenterTrajectory(trajectory);
      setDegradedByPower(degraded);
      setFrames(allFrames);
      setTruncated(loaded.truncated);
      setLoading(false);
    }
    load().catch((err) => {
      if (cancelled) return;
      setError(err instanceof Error ? err.message : "Unable to load the scoreboard.");
      setLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [gameId]);

  const powers = Array.from(
    new Set(supplyCenterTrajectory.flatMap((entry) => Object.keys(entry.counts)))
  ).sort();
  const latest = supplyCenterTrajectory.at(-1);

  return (
    <SpaceBetween size="l">
      <Header variant="h1">Scoreboard — {gameId}</Header>

      {error && <Alert type="error">{error}</Alert>}
      {truncated && (
        <Alert type="warning" header="Frame limit reached">
          This game has more frames than the scoreboard loads ({MAX_FRAMES.toLocaleString()}), so
          the latest phases are not shown.
        </Alert>
      )}

      <Container header={<Header variant="h2">Supply centers by phase</Header>}>
        <Table
          loading={loading}
          columnDefinitions={[
            { id: "phase", header: "Phase", cell: (item) => item.phase },
            ...powers.map((power) => ({
              id: power,
              header: power,
              cell: (item: (typeof supplyCenterTrajectory)[number]) => item.counts[power] ?? 0,
            })),
          ]}
          items={supplyCenterTrajectory}
        />
      </Container>

      {latest && (
        <Container header={<Header variant="h2">Current standings</Header>}>
          <Box>
            {powers
              .map((power) => ({ power, count: latest.counts[power] ?? 0 }))
              .sort((a, b) => b.count - a.count)
              .map(({ power, count }) => `${power}: ${count}`)
              .join(" · ")}
          </Box>
        </Container>
      )}

      <Container header={<Header variant="h2">Rules compliance (degraded events)</Header>}>
        <Table
          loading={loading}
          columnDefinitions={[
            { id: "power", header: "Power", cell: (item) => item.power },
            { id: "illegal", header: "Illegal orders", cell: (item) => item.counts.ILLEGAL_ORDER },
            { id: "malformed", header: "Malformed output", cell: (item) => item.counts.MALFORMED_OUTPUT },
            { id: "timeout", header: "Timeouts", cell: (item) => item.counts.TIMEOUT },
            {
              id: "other",
              header: "Other (agent busy, internal or provider errors)",
              cell: (item) => item.counts.OTHER,
            },
          ]}
          items={Object.entries(degradedByPower).map(([power, counts]) => ({ power, counts }))}
          empty={<Box textAlign="center">No degraded events recorded.</Box>}
        />
      </Container>

      <Container header={<Header variant="h2">Model call retries</Header>}>
        <RetryStatisticsPanel frames={frames} />
      </Container>
    </SpaceBetween>
  );
}
