import Box from "@cloudscape-design/components/box";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";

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
  const statistics = summarizeRetryStatistics(frames);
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
        measured logical requests. Initial calls are excluded from retry totals. Only observed
        Runtime model attempts are measured; SDK/provider-internal retries and calls whose
        telemetry could not be returned are excluded. Reason breakdown is not available.
      </Box>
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
        ]}
        items={statistics}
        trackBy="modelId"
        empty={<Box>Unavailable — no retry telemetry recorded.</Box>}
        variant="embedded"
      />
      {statistics.length > 0 && (
        <Table
          header={<Header variant="h3">Retry attribution by power</Header>}
          columnDefinitions={[
            { id: "power", header: "Power", cell: (row) => row.power },
            { id: "model", header: "Model", cell: (row) => label(row.modelId) },
            { id: "requests", header: "Original requests", cell: (row) => row.requests },
            { id: "retries", header: "Additional retry calls", cell: (row) => row.retries },
            {
              id: "rate", header: "Request retry rate",
              cell: (row) => `${(100 * row.retriedRequests / row.requests).toFixed(1)}%`,
            },
          ]}
          items={[...new Set(statistics.flatMap((row) => row.powers))].sort().flatMap(
            (power) => summarizeRetryStatistics(
              frames.filter((frame) => frame.payload.power === power),
            ).map((row) => ({ ...row, power })),
          )}
          trackBy={(row) => `${row.power}:${row.modelId}`}
          variant="embedded"
        />
      )}
      {statistics.length > 0 && unmeasured.length > 0 && (
        <Box>Unavailable (no measured attempts): {unmeasured.join(", ")}.</Box>
      )}
    </SpaceBetween>
  );
}
