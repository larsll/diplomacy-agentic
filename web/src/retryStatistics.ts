// Retry statistics derived from the `tokenUsage` payload that outcome frames already carry.
//
// One outcome frame is one logical agent request. `modelCallCount` counts completed model calls
// across its correction loop and `failedCallCount` counts calls that never completed (timeouts,
// throttling, provider errors), so `modelCallCount + failedCallCount - 1` is the number of
// additional calls the request needed. Frames written before `failedCallCount` existed are
// "unmeasured" and excluded rather than reported as zero retries.

import type { Frame, ModelCatalogEntry } from "./api";
import { findCatalogEntry, modelKey } from "./api";
import { logicalTurnKey, tokenUsageActor } from "./liveView";

export const UNKNOWN_MODEL = "unknown";

export interface RetryCounts {
  requests: number;
  /** Model calls beyond the first, summed over requests. */
  retryCalls: number;
  requestsWithRetry: number;
  /** Retry calls caused by calls that failed (timeout, throttling, provider error). */
  technicalRetryCalls: number;
  /** Retry calls caused by completed calls the harness re-asked (invalid or missing output). */
  contentRetryCalls: number;
}

export interface RetryGroup extends RetryCounts {
  key: string;
  /** Set on model groups; `provider` is absent for legacy usage that cannot be resolved safely. */
  provider?: string;
  modelId?: string;
}

export interface RetryStatistics {
  total: RetryCounts;
  byModel: RetryGroup[];
  byPower: RetryGroup[];
  /** Requests with token telemetry but no failed-call measurement (historical games). */
  unmeasuredRequests: number;
}

interface RetryObservation {
  actor: string;
  provider?: string;
  modelId: string;
  completedCalls: number;
  failedCalls: number | null;
  finalCallFailed: boolean;
}

const emptyCounts = (): RetryCounts => ({
  requests: 0,
  retryCalls: 0,
  requestsWithRetry: 0,
  technicalRetryCalls: 0,
  contentRetryCalls: 0,
});

function observe(frame: Frame): RetryObservation | null {
  const usage = frame.payload?.tokenUsage;
  if (!usage || typeof usage !== "object") return null;
  const { modelCallCount, failedCallCount, modelId, provider } = usage as Record<string, unknown>;
  if (typeof modelCallCount !== "number") return null;
  const failedCalls = typeof failedCallCount === "number" ? failedCallCount : null;
  return {
    actor: tokenUsageActor(frame, frame.payload),
    ...(typeof provider === "string" && provider && { provider }),
    modelId: typeof modelId === "string" && modelId ? modelId : UNKNOWN_MODEL,
    completedCalls: modelCallCount,
    failedCalls,
    // A TIMEOUT degrade with failed calls is the one case where the last call did not complete,
    // so that failure did not trigger another call.
    finalCallFailed:
      frame.type === "DEGRADED_EVENT" &&
      frame.payload.reason === "TIMEOUT" &&
      (failedCalls ?? 0) > 0,
  };
}

function add(counts: RetryCounts, observation: RetryObservation & { failedCalls: number }) {
  const retryCalls = Math.max(0, observation.completedCalls + observation.failedCalls - 1);
  const technical = Math.min(
    retryCalls,
    Math.max(0, observation.failedCalls - (observation.finalCallFailed ? 1 : 0)),
  );
  counts.requests += 1;
  counts.retryCalls += retryCalls;
  counts.requestsWithRetry += retryCalls > 0 ? 1 : 0;
  counts.technicalRetryCalls += technical;
  counts.contentRetryCalls += retryCalls - technical;
}

function group(
  groups: Map<string, RetryGroup>,
  key: string,
  identity: Pick<RetryGroup, "provider" | "modelId"> = {},
): RetryGroup {
  let existing = groups.get(key);
  if (!existing) {
    existing = { key, ...identity, ...emptyCounts() };
    groups.set(key, existing);
  }
  return existing;
}

const byRequestsDescending = (a: RetryGroup, b: RetryGroup) =>
  b.requests - a.requests || a.key.localeCompare(b.key);

/**
 * Model groups are keyed by provider and model id together. Legacy usage without a provider joins
 * a provider group only when the catalog resolves its model id unambiguously; otherwise it stays
 * in a provider-less group keyed by the bare model id.
 */
export function summarizeRetryStatistics(
  frames: Frame[],
  modelCatalog: ModelCatalogEntry[] = [],
): RetryStatistics {
  // Later frames of the same logical turn repeat the same turn-level usage, so keep one.
  const requests = new Map<string, RetryObservation>();
  for (const frame of frames) {
    const observation = observe(frame);
    if (observation) requests.set(logicalTurnKey(frame, frame.payload), observation);
  }

  const total = emptyCounts();
  const byModel = new Map<string, RetryGroup>();
  const byPower = new Map<string, RetryGroup>();
  let unmeasuredRequests = 0;
  for (const observation of requests.values()) {
    if (observation.failedCalls === null) {
      unmeasuredRequests += 1;
      continue;
    }
    const measured = { ...observation, failedCalls: observation.failedCalls };
    add(total, measured);
    const { modelId } = observation;
    const provider =
      observation.provider ??
      (modelId === UNKNOWN_MODEL ? undefined : findCatalogEntry(modelCatalog, { modelId })?.provider);
    add(
      provider
        ? group(byModel, modelKey(provider, modelId), { provider, modelId })
        : group(byModel, modelId, { modelId }),
      measured,
    );
    add(group(byPower, observation.actor), measured);
  }
  return {
    total,
    byModel: [...byModel.values()].sort(byRequestsDescending),
    byPower: [...byPower.values()].sort(byRequestsDescending),
    unmeasuredRequests,
  };
}

/** Share of requests that needed at least one extra model call, or null when nothing was measured. */
export function retryRate(counts: RetryCounts): number | null {
  return counts.requests === 0 ? null : counts.requestsWithRetry / counts.requests;
}
