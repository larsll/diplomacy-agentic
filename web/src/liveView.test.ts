import { describe, expect, it } from "vitest";
import type { Frame } from "./api";
import {
  buildSeasonSteps,
  groupByPhase,
  latestBoard,
  latestNarration,
  latestPhaseInfo,
  latestResolution,
  parsePhase,
} from "./liveView";
import type { BoardPayload } from "./components/replayMapSvg";

const BOARD: BoardPayload = {
  phase: "1901-SPRING-MOVEMENT",
  units: [
    { power: "AUSTRIA", type: "ARMY", location: "Vienna" },
    { power: "FRANCE", type: "ARMY", location: "Paris" },
  ],
  supplyCenters: { AUSTRIA: ["Vienna"], FRANCE: ["Paris"] },
};

function frame(
  overrides: Partial<Frame> & { sequence: string; phase: string; type: string },
): Frame {
  return {
    timestamp: "2024-01-01T00:00:00Z",
    payload: {},
    ...overrides,
  };
}

describe("parsePhase", () => {
  it("parses a negotiation round with a round bound", () => {
    const info = parsePhase("1901-SPRING-NEGOTIATION-R2", 3);
    expect(info).toEqual({
      year: 1901,
      season: "SPRING",
      step: "NEGOTIATION",
      round: 2,
      label: "1901 Spring — Negotiation, round 2 of 3",
    });
  });

  it("parses a negotiation round without a bound", () => {
    const info = parsePhase("1902-FALL-NEGOTIATION-R1");
    expect(info?.round).toBe(1);
    expect(info?.label).toBe("1902 Fall — Negotiation, round 1");
  });

  it("maps MOVEMENT/RETREAT/ADJUSTMENT to readable step labels", () => {
    expect(parsePhase("1901-SPRING-MOVEMENT")?.label).toBe(
      "1901 Spring — Orders",
    );
    expect(parsePhase("1901-SPRING-RETREAT")?.label).toBe(
      "1901 Spring — Retreats",
    );
    expect(parsePhase("1901-WINTER-ADJUSTMENT")?.label).toBe(
      "1901 Winter — Adjustments",
    );
  });

  it("returns null for malformed phase strings", () => {
    expect(parsePhase("not-a-phase")).toBeNull();
    expect(parsePhase("1901-NEUTRAL-MOVEMENT")).toBeNull();
    expect(parsePhase("")).toBeNull();
  });
});

describe("latestPhaseInfo", () => {
  it("returns the most recent parseable phase, newest first", () => {
    const frames: Frame[] = [
      frame({ sequence: "1", phase: "1901-SPRING-MOVEMENT", type: "NARRATION" }),
      frame({ sequence: "2", phase: "1901-SPRING-MOVEMENT", type: "BOARD_STATE" }),
    ];
    expect(latestPhaseInfo(frames)?.label).toBe("1901 Spring — Orders");
  });

  it("returns null when there are no frames", () => {
    expect(latestPhaseInfo([])).toBeNull();
  });
});

describe("buildSeasonSteps", () => {
  it("marks the current movement season step and its predecessors", () => {
    const steps = buildSeasonSteps(parsePhase("1901-SPRING-RETREAT")!);
    expect(steps.map((s) => [s.label, s.status])).toEqual([
      ["Negotiate", "completed"],
      ["Orders", "completed"],
      ["Retreats", "current"],
    ]);
  });

  it("shows winter steps with adjustments current and diary/standings pending", () => {
    const steps = buildSeasonSteps(parsePhase("1901-WINTER-ADJUSTMENT")!);
    expect(steps.map((s) => [s.label, s.status])).toEqual([
      ["Adjustments", "current"],
      ["Diary", "pending"],
      ["Standings", "pending"],
    ]);
  });

  it("maps statuses to Cloudscape status indicator types", () => {
    const steps = buildSeasonSteps(parsePhase("1901-SPRING-MOVEMENT")!);
    expect(steps.map((s) => s.statusType)).toEqual([
      "success",
      "in-progress",
      "not-started",
    ]);
  });
});

describe("latestBoard", () => {
  it("returns the last valid board state", () => {
    const frames: Frame[] = [
      frame({
        sequence: "1",
        phase: "1901-SPRING-MOVEMENT",
        type: "BOARD_STATE",
        payload: { phase: "bad", units: null, supplyCenters: null },
      }),
      frame({
        sequence: "2",
        phase: "1901-SPRING-MOVEMENT",
        type: "BOARD_STATE",
        payload: BOARD,
      }),
    ];
    const board = latestBoard(frames);
    expect(board?.board).toEqual(BOARD);
    expect(board?.sequence).toBe("2");
  });

  it("returns null when no valid board exists (never invents positions)", () => {
    const frames: Frame[] = [
      frame({
        sequence: "1",
        phase: "1901-SPRING-MOVEMENT",
        type: "BOARD_STATE",
        payload: { phase: "1901-SPRING-MOVEMENT", units: [] },
      }),
    ];
    expect(latestBoard(frames)).toBeNull();
  });
});

describe("latestNarration", () => {
  it("returns the most recent narration frame", () => {
    const frames: Frame[] = [
      frame({ sequence: "1", phase: "1901-SPRING-MOVEMENT", type: "NARRATION", payload: { overview: "first" } }),
      frame({ sequence: "2", phase: "1901-SPRING-MOVEMENT", type: "MESSAGE" }),
      frame({ sequence: "3", phase: "1901-SPRING-MOVEMENT", type: "NARRATION", payload: { overview: "second" } }),
    ];
    expect(latestNarration(frames)?.frame.payload).toEqual({ overview: "second" });
  });

  it("returns null when there is no narration", () => {
    expect(latestNarration([])).toBeNull();
  });
});

describe("latestResolution", () => {
  it("pairs a resolution with the board written after it", () => {
    const frames: Frame[] = [
      frame({
        sequence: "1",
        phase: "1901-SPRING-MOVEMENT",
        type: "RESOLUTION",
        // RESOLUTION frames carry an order-outcomes array (see FrameLine).
        payload: [
          { power: "AUSTRIA", type: "ARMY", location: "Vienna", result: "SUCCESS" },
        ] as unknown as Record<string, unknown>,
      }),
      frame({
        sequence: "2",
        phase: "1901-SPRING-MOVEMENT",
        type: "BOARD_STATE",
        payload: BOARD,
      }),
    ];
    const ref = latestResolution(frames);
    expect(ref?.frame.sequence).toBe("1");
    expect(ref?.boardAfter?.board).toEqual(BOARD);
  });

  it("returns null when there is no resolution", () => {
    expect(latestResolution([])).toBeNull();
  });
});

describe("groupByPhase", () => {
  it("groups frames chronologically and tracks per-phase facts", () => {
    const frames: Frame[] = [
      frame({ sequence: "1", phase: "1901-SPRING-MOVEMENT", type: "NARRATION" }),
      frame({ sequence: "2", phase: "1901-SPRING-MOVEMENT", type: "DEGRADED_EVENT" }),
      frame({ sequence: "3", phase: "1901-SPRING-MOVEMENT", type: "DEGRADED_EVENT" }),
      frame({ sequence: "4", phase: "1901-SPRING-MOVEMENT", type: "BOARD_STATE", payload: BOARD }),
      frame({ sequence: "5", phase: "1901-FALL-MOVEMENT", type: "MESSAGE" }),
    ];
    const groups = groupByPhase(frames, 3);
    expect(groups.map((g) => g.phase)).toEqual([
      "1901-SPRING-MOVEMENT",
      "1901-FALL-MOVEMENT",
    ]);
    expect(groups[0].frameCount).toBe(4);
    expect(groups[0].degraded).toBe(2);
    expect(groups[0].hasNarration).toBe(true);
    expect(groups[0].board).toEqual(BOARD);
    expect(groups[0].label).toBe("1901 Spring — Orders");
    expect(groups[1].frameCount).toBe(1);
  });

  it("falls back to the raw phase string for an unparseable label", () => {
    const frames: Frame[] = [
      frame({ sequence: "1", phase: "weird-phase", type: "MESSAGE" }),
    ];
    expect(groupByPhase(frames)[0].label).toBe("weird-phase");
  });
});
