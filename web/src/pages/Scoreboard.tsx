import { useEffect, useState } from "react";
import Box from "@cloudscape-design/components/box";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";
import { useParams } from "react-router-dom";

import type { Frame } from "../api";
import { getFrames } from "../api";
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

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const allFrames: Frame[] = [];
      let cursor: string | undefined;
      do {
        const page = await getFrames(gameId, cursor);
        allFrames.push(...page.frames);
        cursor = page.nextCursor;
      } while (cursor && allFrames.length < 5000);
      if (cancelled) return;

      const trajectory: { phase: string; counts: Record<string, number> }[] = [];
      const degraded: Record<string, DegradedCounts> = {};
      for (const frame of allFrames) {
        const payload = frame.payload as Record<string, unknown>;
        if (frame.type === "BOARD_STATE") {
          const counts = Object.fromEntries(
            Object.entries(payload.supplyCenters as Record<string, string[]>).map(([power, territories]) => [
              power,
              territories.length,
            ])
          );
          trajectory.push({ phase: payload.phase as string, counts });
        } else if (frame.type === "DEGRADED_EVENT") {
          const power = payload.power as string;
          const reason = payload.reason as string;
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
      setLoading(false);
    }
    load();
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
