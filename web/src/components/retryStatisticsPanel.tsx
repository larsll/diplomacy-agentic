import { useState } from "react";
import Box from "@cloudscape-design/components/box";
import SegmentedControl from "@cloudscape-design/components/segmented-control";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";

import type { Frame, ModelCatalogEntry, ModelRef } from "../api";
import {
  retryRate,
  summarizeRetryStatistics,
  UNKNOWN_MODEL,
  type RetryGroup,
} from "../retryStatistics";
import { PowerBadge } from "./powerBadge";

function formatRate(group: RetryGroup): string {
  const rate = retryRate(group);
  return rate === null ? "-" : `${(rate * 100).toFixed(1)}%`;
}

/**
 * Model call retries per logical agent request, derived from the token telemetry on outcome
 * frames. Retries are operational telemetry, separate from rules-compliance (degraded) counts.
 * Model groups are keyed by provider and model id; `modelCatalog` lets legacy provider-less usage
 * join its group when the model id is unambiguous.
 */
export default function RetryStatisticsPanel({
  frames,
  modelCatalog = [],
  modelName = (ref) => ref.modelId,
}: {
  frames: Frame[];
  modelCatalog?: ModelCatalogEntry[];
  modelName?: (ref: ModelRef) => string;
}) {
  const [grouping, setGrouping] = useState<"model" | "power">("model");
  const statistics = summarizeRetryStatistics(frames, modelCatalog);
  const items = grouping === "model" ? statistics.byModel : statistics.byPower;
  const measured = statistics.total.requests > 0;

  return (
    <SpaceBetween size="s">
      <SegmentedControl
        selectedId={grouping}
        onChange={({ detail }) => setGrouping(detail.selectedId as "model" | "power")}
        options={[
          { id: "model", text: "By model" },
          { id: "power", text: "By power" },
        ]}
      />
      <Table
        variant="embedded"
        trackBy="key"
        items={items}
        empty={
          <Box textAlign="center">
            {statistics.unmeasuredRequests > 0
              ? "Unavailable: this game was recorded before retry measurement."
              : "No model calls recorded yet."}
          </Box>
        }
        columnDefinitions={[
          {
            id: "group",
            header: grouping === "model" ? "Model" : "Power",
            cell: (item) =>
              grouping === "power" ? (
                <PowerBadge power={item.key} />
              ) : item.modelId === UNKNOWN_MODEL ? (
                "Unknown model"
              ) : (
                modelName({ provider: item.provider, modelId: item.modelId ?? item.key })
              ),
          },
          { id: "requests", header: "Requests", cell: (item) => item.requests },
          { id: "retryCalls", header: "Extra retry calls", cell: (item) => item.retryCalls },
          {
            id: "requestsWithRetry",
            header: "Requests needing a retry",
            cell: (item) => item.requestsWithRetry,
          },
          { id: "rate", header: "Retry rate", cell: (item) => formatRate(item) },
          {
            id: "content",
            header: "Content retries",
            cell: (item) => item.contentRetryCalls,
          },
          {
            id: "technical",
            header: "Technical retries",
            cell: (item) => item.technicalRetryCalls,
          },
        ]}
      />
      {measured && statistics.unmeasuredRequests > 0 && (
        <Box color="text-body-secondary" variant="small">
          {statistics.unmeasuredRequests} requests recorded before retry measurement are excluded.
        </Box>
      )}
      <Box color="text-body-secondary" variant="small">
        A request is one agent turn. Content retries re-ask after invalid or missing output;
        technical retries follow a timeout, throttling or provider error. Failures before an
        outcome frame is written are not counted.
      </Box>
    </SpaceBetween>
  );
}
