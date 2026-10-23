import { describe, expect, it } from "vitest";
import type { Frame } from "./api";
import { summarizeRetryStatistics } from "./retryStatistics";

function attempt(requestId: string, invocationId: string, power = "FRANCE", modelId = "model-a"): Frame {
  return {
    sequence: invocationId,
    type: "MODEL_ATTEMPT",
    phase: "1901-SPRING-MOVEMENT",
    timestamp: "2026-10-23T00:00:00Z",
    payload: { requestId, invocationId, power, modelId, stage: "ORDERS" },
  };
}

describe("retry statistics", () => {
  it.each([
    ["no retry", 1, 0, 0],
    ["one retry then success", 2, 1, 1],
    ["multiple retries then success", 3, 2, 1],
    ["exhausted retries", 4, 3, 1],
    ["failure without another invocation", 1, 0, 0],
  ])("%s counts actual attempts, independently of the outcome", (_, calls, retries, retriedRequests) => {
    const frames = Array.from({ length: calls }, (_, index) => attempt("request", `call-${index}`));
    expect(summarizeRetryStatistics(frames)).toEqual([{
      modelId: "model-a", powers: ["FRANCE"], requests: 1, retries, retriedRequests,
    }]);
  });

  it("deduplicates repeated invocation bookkeeping across pages and retry layers", () => {
    const original = attempt("request", "first");
    const retry = attempt("request", "second");
    expect(summarizeRetryStatistics([original, original, retry, { ...retry, sequence: "new-sequence" }]))
      .toEqual([{
        modelId: "model-a", powers: ["FRANCE"], requests: 1, retries: 1, retriedRequests: 1,
      }]);
  });

  it("groups a shared model across powers and games, excluding unmeasured history", () => {
    const historical = { ...attempt("old-game", "old"), type: "DEGRADED_EVENT" };
    const rows = summarizeRetryStatistics([
      historical,
      attempt("game-1:FRANCE:orders", "1"),
      attempt("game-1:FRANCE:orders", "2"),
      attempt("game-1:ENGLAND:orders", "3", "ENGLAND"),
      attempt("game-2:FRANCE:orders", "4"),
      attempt("game-2:FRANCE:orders", "5"),
      attempt("game-2:FRANCE:orders", "6"),
      attempt("game-2:GERMANY:orders", "7", "GERMANY", "model-b"),
    ]);
    expect(rows).toEqual([
      { modelId: "model-a", powers: ["ENGLAND", "FRANCE"], requests: 3, retries: 3, retriedRequests: 2 },
      { modelId: "model-b", powers: ["GERMANY"], requests: 1, retries: 0, retriedRequests: 0 },
    ]);
  });

  it("does not manufacture measured zeros from historical, confirmation, or malformed records", () => {
    expect(summarizeRetryStatistics([
      { ...attempt("old", "old"), type: "ORDER_SUBMITTED" },
      { ...attempt("confirmation", "confirmation"), type: "CONFIRMATION" },
      { ...attempt("missing", "missing"), payload: {} },
    ])).toEqual([]);
  });
});
