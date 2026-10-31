import { describe, expect, it } from "vitest";

import type { Frame } from "./api";
import { retryRate, summarizeRetryStatistics, UNKNOWN_MODEL } from "./retryStatistics";

let sequence = 0;

type Usage = { calls: number; failed?: number; modelId?: string; provider?: string };

function frame(
  type: string,
  payload: Record<string, unknown>,
  usage?: Usage,
): Frame {
  sequence += 1;
  return {
    sequence: String(sequence).padStart(6, "0"),
    type,
    phase: "1901-SPRING-MOVEMENT",
    timestamp: "2026-01-01T00:00:00Z",
    payload: {
      ...payload,
      ...(usage && {
        tokenUsage: {
          modelCallCount: usage.calls,
          inputTokens: 10,
          outputTokens: 5,
          cacheReadInputTokens: 0,
          cacheWriteInputTokens: 0,
          ...(usage.failed !== undefined && { failedCallCount: usage.failed }),
          ...(usage.modelId && { modelId: usage.modelId }),
          ...(usage.provider && { provider: usage.provider }),
        },
      }),
    },
  };
}

const orders = (power: string, usage: Usage) =>
  frame("ORDER_SUBMITTED", { power }, usage);

describe("summarizeRetryStatistics", () => {
  it("counts a request that succeeded first time as no retry", () => {
    const { total } = summarizeRetryStatistics([orders("FRANCE", { calls: 1, failed: 0 })]);

    expect(total).toEqual({
      requests: 1,
      retryCalls: 0,
      requestsWithRetry: 0,
      technicalRetryCalls: 0,
      contentRetryCalls: 0,
    });
    expect(retryRate(total)).toBe(0);
  });

  it("counts a content retry after one correction", () => {
    const { total } = summarizeRetryStatistics([orders("FRANCE", { calls: 2, failed: 0 })]);

    expect(total).toMatchObject({ retryCalls: 1, requestsWithRetry: 1, contentRetryCalls: 1 });
  });

  it("counts multiple retries within one request once as a retried request", () => {
    const { total } = summarizeRetryStatistics([orders("FRANCE", { calls: 4, failed: 0 })]);

    expect(total).toMatchObject({
      requests: 1,
      retryCalls: 3,
      requestsWithRetry: 1,
      contentRetryCalls: 3,
    });
  });

  it("treats failed calls that were followed by another call as technical retries", () => {
    const { total } = summarizeRetryStatistics([orders("FRANCE", { calls: 1, failed: 2 })]);

    expect(total).toMatchObject({ retryCalls: 2, technicalRetryCalls: 2, contentRetryCalls: 0 });
  });

  it("does not count the failure that ended a timed-out request as a retry", () => {
    const { total } = summarizeRetryStatistics([
      frame("DEGRADED_EVENT", { power: "FRANCE", reason: "TIMEOUT" }, { calls: 0, failed: 1 }),
      frame("DEGRADED_EVENT", { power: "ITALY", reason: "TIMEOUT" }, { calls: 1, failed: 3 }),
    ]);

    // First request: one failed call, nothing to retry. Second: 4 calls, 3 retries, last failed.
    expect(total).toMatchObject({
      requests: 2,
      retryCalls: 3,
      requestsWithRetry: 1,
      technicalRetryCalls: 2,
      contentRetryCalls: 1,
    });
  });

  it("counts a Step Functions catch frame after exhausted throttling retries as technical retries", () => {
    // Catch-written frame: no completed call, one failed attempt plus four retries.
    const { total, byModel } = summarizeRetryStatistics([
      frame(
        "DEGRADED_EVENT",
        { power: "GERMANY", reason: "TIMEOUT" },
        { calls: 0, failed: 5, modelId: "gpt" },
      ),
    ]);

    expect(total).toMatchObject({
      requests: 1,
      retryCalls: 4,
      requestsWithRetry: 1,
      technicalRetryCalls: 4,
      contentRetryCalls: 0,
    });
    expect(byModel[0]).toMatchObject({ key: "gpt", requests: 1, retryCalls: 4 });
  });

  it("counts exhausted correction retries that degrade for content reasons", () => {
    const { total } = summarizeRetryStatistics([
      frame("DEGRADED_EVENT", { power: "FRANCE", reason: "ILLEGAL_ORDER" }, { calls: 3, failed: 0 }),
    ]);

    expect(total).toMatchObject({ retryCalls: 2, contentRetryCalls: 2, technicalRetryCalls: 0 });
  });

  it("excludes frames recorded before failed calls were measured", () => {
    const stats = summarizeRetryStatistics([
      orders("FRANCE", { calls: 3 }),
      orders("FRANCE", { calls: 1, failed: 0 }),
    ]);

    expect(stats.unmeasuredRequests).toBe(1);
    expect(stats.total).toMatchObject({ requests: 1, retryCalls: 0 });
  });

  it("reports nothing measured for a historical game", () => {
    const stats = summarizeRetryStatistics([orders("FRANCE", { calls: 2 })]);

    expect(stats.total.requests).toBe(0);
    expect(retryRate(stats.total)).toBeNull();
    expect(stats.byModel).toEqual([]);
    expect(stats.unmeasuredRequests).toBe(1);
  });

  it("ignores frames without token usage", () => {
    const stats = summarizeRetryStatistics([frame("BOARD_STATE", {})]);

    expect(stats.total.requests).toBe(0);
    expect(stats.unmeasuredRequests).toBe(0);
  });

  it("counts a negotiation turn once even though it writes several MESSAGE frames", () => {
    const message = (to: string) =>
      frame("MESSAGE", { from: "FRANCE", to, round: 1 }, { calls: 2, failed: 0 });

    const { total } = summarizeRetryStatistics([
      message("ENGLAND"),
      message("GERMANY"),
      frame("NEGOTIATION_READY", { power: "FRANCE", round: 1 }, { calls: 2, failed: 0 }),
    ]);

    expect(total).toMatchObject({ requests: 1, retryCalls: 1 });
  });

  it("counts a silent negotiation turn through its pass frame", () => {
    const { total } = summarizeRetryStatistics([
      frame("NEGOTIATION_PASS", { power: "RUSSIA", round: 1 }, { calls: 2, failed: 0 }),
    ]);

    expect(total).toMatchObject({ requests: 1, retryCalls: 1 });
  });

  it("keeps a READY-only later round and a pre-round READY frame as separate requests", () => {
    const { total } = summarizeRetryStatistics([
      frame("MESSAGE", { from: "FRANCE", to: "ENGLAND", round: 1 }, { calls: 2, failed: 0 }),
      frame("NEGOTIATION_READY", { power: "FRANCE", round: 2 }, { calls: 1, failed: 0 }),
      frame("NEGOTIATION_READY", { power: "FRANCE" }, { calls: 1, failed: 0 }),
    ]);

    expect(total).toMatchObject({ requests: 3, retryCalls: 1 });
  });

  it("groups by the model that served the request and by power", () => {
    const stats = summarizeRetryStatistics([
      orders("FRANCE", { calls: 2, failed: 0, modelId: "model-a" }),
      orders("GERMANY", { calls: 1, failed: 0, modelId: "model-a" }),
      orders("ITALY", { calls: 1, failed: 1, modelId: "model-b" }),
      orders("ITALY", { calls: 1, failed: 0 }),
    ]);

    expect(stats.byModel.map(({ key, requests, requestsWithRetry }) => [key, requests, requestsWithRetry]))
      .toEqual([
        ["model-a", 2, 1],
        ["model-b", 1, 1],
        [UNKNOWN_MODEL, 1, 0],
      ]);
    expect(stats.byPower.map(({ key, requests }) => [key, requests])).toEqual([
      ["ITALY", 2],
      ["FRANCE", 1],
      ["GERMANY", 1],
    ]);
    expect(retryRate(stats.total)).toBe(0.5);
  });

  it("attributes narrator requests to the NARRATOR actor", () => {
    const stats = summarizeRetryStatistics([
      frame("NARRATION", {}, { calls: 2, failed: 0, modelId: "model-n" }),
    ]);

    expect(stats.byPower[0]).toMatchObject({ key: "NARRATOR", retryCalls: 1 });
  });

  it("groups by provider and model so a shared modelId stays separate", () => {
    const stats = summarizeRetryStatistics([
      orders("FRANCE", { calls: 2, failed: 0, modelId: "gpt-oss:120b", provider: "ollama-cloud" }),
      orders("ITALY", { calls: 1, failed: 0, modelId: "gpt-oss:120b", provider: "huggingface" }),
      orders("GERMANY", { calls: 1, failed: 0, modelId: "gpt-oss:120b", provider: "huggingface" }),
    ]);

    expect(
      stats.byModel.map(({ key, provider, modelId, requests, retryCalls }) => [
        key,
        provider,
        modelId,
        requests,
        retryCalls,
      ]),
    ).toEqual([
      ["huggingface::gpt-oss:120b", "huggingface", "gpt-oss:120b", 2, 0],
      ["ollama-cloud::gpt-oss:120b", "ollama-cloud", "gpt-oss:120b", 1, 1],
    ]);
  });

  it("joins legacy usage to a provider group only when the catalog is unambiguous", () => {
    const catalog = [
      { provider: "bedrock-runtime", modelId: "unique", displayName: "U" },
      { provider: "ollama-cloud", modelId: "shared", displayName: "S1" },
      { provider: "huggingface", modelId: "shared", displayName: "S2" },
    ];
    const stats = summarizeRetryStatistics(
      [
        orders("FRANCE", { calls: 1, failed: 0, modelId: "unique" }),
        orders("ITALY", { calls: 1, failed: 0, modelId: "shared" }),
        orders("GERMANY", { calls: 1, failed: 0, modelId: "unique", provider: "bedrock-runtime" }),
      ],
      catalog,
    );

    expect(stats.byModel.map(({ key, requests }) => [key, requests])).toEqual([
      ["bedrock-runtime::unique", 2],
      ["shared", 1],
    ]);
    expect(stats.byModel[1].provider).toBeUndefined();
  });
});
