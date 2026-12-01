import type { PropertyFilterToken } from "@cloudscape-design/collection-hooks";
import { describe, expect, it } from "vitest";

import type { GameSummary } from "../api";
import { matchesQuery, matchesToken } from "./gamesFilter";

function game(overrides: Partial<GameSummary> = {}): GameSummary {
  return {
    gameId: "game-alpha",
    status: "COMPLETED",
    createdAt: "2026-09-01T12:00:00Z",
    createdBy: "alice",
    totalSpendUsd: 2.5,
    stats: { frameCount: 40, turnCount: 10, endReason: "Solo victory", endedAt: "2026-09-01T13:00:00Z" },
    ...overrides,
  };
}

function token(propertyKey: string | undefined, operator: string, value: unknown): PropertyFilterToken {
  return { propertyKey, operator, value } as PropertyFilterToken;
}

describe("matchesToken", () => {
  describe("free text", () => {
    it.each([
      ["game id", "ALPHA", true],
      ["status", "complet", true],
      ["created timestamp", "2026-09-01", true],
      ["end reason", "solo", true],
      ["creator (not searched)", "alice", false],
      ["nothing", "zzz", false],
    ])("matches %s case-insensitively: %s -> %s", (_label, text, expected) => {
      expect(matchesToken(game(), token(undefined, ":", text))).toBe(expected);
    });

    it("tolerates a game without stats", () => {
      expect(matchesToken(game({ stats: undefined }), token(undefined, ":", "solo"))).toBe(false);
      expect(matchesToken(game({ stats: undefined }), token(undefined, ":", "alpha"))).toBe(true);
    });
  });

  describe("status", () => {
    it.each([
      ["=", "COMPLETED", true],
      ["=", "FAILED", false],
      ["!=", "COMPLETED", false],
      ["!=", "FAILED", true],
      ["=", ["FAILED", "COMPLETED"], true],
      ["=", ["FAILED", "HUNG"], false],
      ["!=", ["FAILED", "COMPLETED"], false],
      ["!=", ["FAILED", "HUNG"], true],
    ])("status %s %j -> %s", (operator, value, expected) => {
      expect(matchesToken(game(), token("status", operator, value))).toBe(expected);
    });
  });

  describe("endReason", () => {
    it.each([
      [":", "solo", true],
      [":", "SOLO VICTORY", true],
      [":", "draw", false],
      ["=", "solo victory", true],
      ["=", "solo", false],
      ["!=", "draw", true],
      ["!=", "solo", false],
    ])("endReason %s %j -> %s", (operator, value, expected) => {
      expect(matchesToken(game(), token("endReason", operator, value))).toBe(expected);
    });

    it("treats a missing end reason as empty text", () => {
      const noStats = game({ stats: undefined });

      expect(matchesToken(noStats, token("endReason", ":", "solo"))).toBe(false);
      expect(matchesToken(noStats, token("endReason", "=", ""))).toBe(true);
    });
  });

  describe.each([
    ["turns", 10],
    ["frames", 40],
  ])("%s", (key, actual) => {
    it.each([
      ["=", actual, true],
      ["=", actual + 1, false],
      ["!=", actual, false],
      ["!=", actual + 1, true],
      [">", actual - 1, true],
      [">", actual, false],
      [">=", actual, true],
      [">=", actual + 1, false],
      ["<", actual + 1, true],
      ["<", actual, false],
      ["<=", actual, true],
      ["<=", actual - 1, false],
    ])(`${key} %s %s -> %s`, (operator, target, expected) => {
      expect(matchesToken(game(), token(key, operator, String(target)))).toBe(expected);
    });

    it("never matches a game without stats", () => {
      expect(matchesToken(game({ stats: undefined }), token(key, ">=", "0"))).toBe(false);
    });

    it("ignores a non-numeric value while the user is still typing", () => {
      expect(matchesToken(game(), token(key, ">", "abc"))).toBe(true);
    });
  });

  describe("spend", () => {
    it.each([
      ["=", "2.5", true],
      ["=", "2", false],
      ["!=", "2.5", false],
      [">", "2", true],
      [">", "2.5", false],
      [">=", "2.5", true],
      ["<", "3", true],
      ["<", "2.5", false],
      ["<=", "2.5", true],
      ["<=", "2", false],
    ])("spend %s %s -> %s", (operator, value, expected) => {
      expect(matchesToken(game(), token("spend", operator, value))).toBe(expected);
    });

    it("compares games without stats too, since spend is on the summary", () => {
      expect(matchesToken(game({ stats: undefined }), token("spend", ">", "1"))).toBe(true);
    });

    it("ignores a non-numeric value", () => {
      expect(matchesToken(game(), token("spend", ">", "abc"))).toBe(true);
    });
  });

  describe("createdAt", () => {
    it.each([
      [">", "2026-08-31T00:00:00Z", true],
      [">", "2026-09-01T12:00:00Z", false],
      [">=", "2026-09-01T12:00:00Z", true],
      ["<", "2026-09-02T00:00:00Z", true],
      ["<", "2026-09-01T12:00:00Z", false],
      ["<=", "2026-09-01T12:00:00Z", true],
      ["<=", "2026-08-31T00:00:00Z", false],
    ])("createdAt %s %s -> %s", (operator, value, expected) => {
      expect(matchesToken(game(), token("createdAt", operator, value))).toBe(expected);
    });

    it("ignores an unparsable date", () => {
      expect(matchesToken(game(), token("createdAt", ">", "not a date"))).toBe(true);
    });
  });

  it("does not exclude games for an unknown property", () => {
    expect(matchesToken(game(), token("mystery", "=", "x"))).toBe(true);
  });
});

describe("matchesQuery", () => {
  const failedOrHung = [token("status", "=", "FAILED"), token("status", "=", "HUNG")];

  it.each([
    ["and", false],
    ["or", true],
  ] as const)("joins tokens with %s", (operation, expected) => {
    const tokens = [token("status", "=", "COMPLETED"), token("turns", ">", 50)];
    expect(matchesQuery(game(), { tokens, operation })).toBe(expected);
  });

  it("matches a game when any of several statuses is allowed by 'or'", () => {
    expect(matchesQuery(game({ status: "HUNG" }), { tokens: failedOrHung, operation: "or" })).toBe(true);
    expect(matchesQuery(game({ status: "HUNG" }), { tokens: failedOrHung, operation: "and" })).toBe(false);
  });

  it("matches everything when there are no tokens", () => {
    expect(matchesQuery(game(), { tokens: [], operation: "or" })).toBe(true);
  });
});
