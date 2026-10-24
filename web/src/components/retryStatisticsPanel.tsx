import Box from "@cloudscape-design/components/box";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";
import SegmentedControl from "@cloudscape-design/components/segmented-control";
import { useState } from "react";

import { modelLabel, type Frame, type ModelCatalogEntry } from "../api";
import { summarizeRetryStatistics } from "../retryStatistics";

export default function RetryStatisticsPanel({
  frames,
  powers = [],
  modelCatalog = [],
}: {
  frames: Frame[];
  powers?: string[];
  modelCatalog?: ModelCatalogEntry[];
}) {
  const [grouping, setGrouping] = useState<"model" | "power">("model");
  const statistics = summarizeRetryStatistics(frames);
  const powerStatistics = [...new Set(statistics.flatMap((row) => row.powers))].sort().flatMap(
    (power) => summarizeRetryStatistics(
      frames.filter((frame) => frame.payload.power === power),
    ),
  );
  const unmeasured = powers.filter(
    (power) => !statistics.some((row) => row.powers.includes(power)),
  );
  const label = (modelId: string) => {
    const entry = modelCatalog.find((model) => model.modelId === modelId);
    return entry ? modelLabel(entry) : modelId;
  };
  return (
    <SpaceBetween size="s">
      <Header variant="h3">Model retry frequency</Header>
      <Box>
        Retry rate = measured logical requests with at least one additional model call / all
        measured logical requests. Additional retry calls counts every extra call; requests
        requiring retry counts each affected request once. For example, one request with three
        calls contributes two additional retry calls and one request requiring retry.
        Initial calls are excluded from retry totals. Only observed
        Runtime model attempts are measured; SDK/provider-internal retries and calls whose
        telemetry could not be returned are excluded.
      </Box>
      <Box>
        Content retries follow invalid orders, malformed/missing tool output, or context overflow. Technical retries
        follow timeouts, throttling, or service/transport failures. Unknown means no reliable
        structured reason was recorded, including older telemetry. These are retry-call counts,
        not compliance penalties.
      </Box>
      <div role="group" aria-label="Group retry statistics">
        <SegmentedControl
          selectedId={grouping}
          onChange={({ detail }) => setGrouping(detail.selectedId as "model" | "power")}
          options={[
            { id: "model", text: "By model" },
            { id: "power", text: "By power" },
          ]}
        />
      </div>
      <Table
        columnDefinitions={[
          { id: "model", header: "Model", cell: (row) => label(row.modelId) },
          { id: "powers", header: "Powers", cell: (row) => row.powers.join(", ") },
          { id: "requests", header: "Original requests", cell: (row) => row.requests },
          { id: "retries", header: "Additional retry calls", cell: (row) => row.retries },
          { id: "retried", header: "Requests requiring retry", cell: (row) => row.retriedRequests },
          {
            id: "rate", header: "Request retry rate",
            cell: (row) => `${(100 * row.retriedRequests / row.requests).toFixed(1)}%`,
          },
          { id: "content", header: "Content retry calls", cell: (row) => row.contentRetries },
          { id: "technical", header: "Technical retry calls", cell: (row) => row.technicalRetries },
          { id: "unknown", header: "Unknown retry calls", cell: (row) => row.unknownRetries },
        ]}
        items={grouping === "model" ? statistics : powerStatistics}
        trackBy={(row) => `${row.modelId}:${row.powers.join(",")}`}
        empty={<Box>Unavailable — no retry telemetry recorded.</Box>}
        variant="embedded"
      />
      {statistics.length > 0 && unmeasured.length > 0 && (
        <Box>Unavailable (no measured attempts): {unmeasured.join(", ")}.</Box>
      )}
    </SpaceBetween>
  );
}
