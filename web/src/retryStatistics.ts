import type { Frame } from "./api";

export interface RetryStatistics {
  modelId: string;
  powers: string[];
  requests: number;
  retries: number;
  retriedRequests: number;
  contentRetries: number;
  technicalRetries: number;
  unknownRetries: number;
}

export function summarizeRetryStatistics(frames: Frame[]): RetryStatistics[] {
  const seen = new Set<string>();
  const models = new Map<string, { powers: Set<string>; requests: Map<string, unknown[]> }>();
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
    const attempts = model.requests.get(requestId as string) ?? [];
    attempts.push(frame.payload.retryReason);
    model.requests.set(requestId as string, attempts);
    models.set(modelId as string, model);
  }
  return [...models.entries()].map(([modelId, model]) => {
    const attempts = [...model.requests.values()];
    const reasons = attempts.flatMap((request) => request.slice(1));
    return {
      modelId,
      powers: [...model.powers].sort(),
      requests: attempts.length,
      retries: reasons.length,
      retriedRequests: attempts.filter((request) => request.length > 1).length,
      contentRetries: reasons.filter((reason) => reason === "CONTENT").length,
      technicalRetries: reasons.filter((reason) => reason === "TECHNICAL").length,
      unknownRetries: reasons.filter((reason) => reason !== "CONTENT" && reason !== "TECHNICAL").length,
    };
  }).sort((left, right) => left.modelId.localeCompare(right.modelId));
}
