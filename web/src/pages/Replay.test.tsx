import { describe, expect, it } from "vitest";

import type { Frame } from "../api";
import { summarizeOrderStatistics } from "../replayStatistics";

function frame(type: string, phase: string, payload: unknown): Frame {
  return {
    sequence: "1",
    timestamp: "2026-09-23T00:00:00Z",
    type,
    phase,
    payload: payload as Record<string, unknown>,
  };
}

describe("summarizeOrderStatistics", () => {
  it("reports movement resolutions and excludes adjustment orders", () => {
    const statistics = summarizeOrderStatistics(
      [
        frame("RESOLUTION", "1901-SPRING-MOVEMENT", [
          { power: "FRANCE", type: "MOVE", result: "succeeded", classification: "OFFENSIVE", complexity: "LOW" },
          { power: "FRANCE", type: "HOLD", result: "held", classification: "DEFENSIVE", complexity: "LOW" },
          { power: "FRANCE", type: "MOVE", result: "bounced, holds at Belgium", classification: "OFFENSIVE", complexity: "MEDIUM" },
          { power: "FRANCE", type: "SUPPORT", result: "support cut", classification: "OFFENSIVE", complexity: "HIGH" },
          { power: "FRANCE", type: "BUILD", result: "succeeded", classification: "UNKNOWN", complexity: "LOW" },
        ]),
        frame("DEGRADED_EVENT", "1901-SPRING-MOVEMENT", {
          power: "FRANCE",
          rejected: [
            { order: { type: "MOVE", location: "Paris" } },
            { order: { type: "BUILD", location: "Paris" } },
          ],
        }),
        frame("DEGRADED_EVENT", "1901-WINTER-ADJUSTMENT", {
          power: "FRANCE",
          rejected: [{ order: { type: "BUILD", location: "Paris" } }],
        }),
      ],
      ["FRANCE"],
    );

    expect(statistics).toEqual([
      expect.objectContaining({
        power: "FRANCE",
        offensive: 3,
        defensive: 1,
        unknown: 0,
        lowComplexity: 2,
        mediumComplexity: 1,
        highComplexity: 1,
        moved: 1,
        held: 1,
        bounced: 1,
        supportCut: 1,
        invalid: 1,
        degraded: 1,
      }),
    ]);
  });
});