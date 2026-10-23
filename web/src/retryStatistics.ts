import type { Frame } from "./api";

export interface RetryStatistics {
  modelId: string;
  powers: string[];
  requests: number;
  retries: number;
  retriedRequests: number;
}

export function summarizeRetryStatistics(frames: Frame[]): RetryStatistics[] {
  const seen = new Set<string>();
  const models = new Map<string, { powers: Set<string>; requests: Map<string, number> }>();
  for (const frame of frames) {
    if (frame.type !== "MODEL_ATTEMPT") continue;
    const { requestId, invocationId, modelId, power } = frame.payload;
    if (![requestId, invocationId, modelId, power].every(
      (value) => typeof value === "string" && value.length > 0,
    )) continue;
    const id = invocationId as string;
    if (seen.has(id)) continue;
    seen.add(id);
    const model = models.get(modelId as string) ?? { powers: new Set(), requests: new Map() };
    model.powers.add(power as string);
    model.requests.set(requestId as string, (model.requests.get(requestId as string) ?? 0) + 1);
    models.set(modelId as string, model);
  }
  return [...models.entries()].map(([modelId, model]) => {
    const attempts = [...model.requests.values()];
    return {
      modelId,
      powers: [...model.powers].sort(),
      requests: attempts.length,
      retries: attempts.reduce((sum, count) => sum + count - 1, 0),
      retriedRequests: attempts.filter((count) => count > 1).length,
    };
  }).sort((left, right) => left.modelId.localeCompare(right.modelId));
}
