import { describe, expect, it } from "vitest";
import type { Frame } from "./api";
import {
  aggregateTokenUsage,
  attachPhaselessFrames,
  buildSeasonSteps,
  calculateTokenUsageCost,
  formatCostUsd,
  tokenUsageCostForModel,
  groupByPhase,
  latestBoard,
  latestNarration,
  latestPhaseInfo,
  latestResolution,
  parsePhase,
  seasonInNegotiation,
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
      maxRounds: 3,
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
      "1901 Spring — Movement",
    );
    expect(parsePhase("1901-SPRING-RETREAT")?.label).toBe(
      "1901 Spring — Retreat",
    );
    expect(parsePhase("1901-WINTER-ADJUSTMENT")?.label).toBe(
      "1901 Winter — Adjustment",
    );
  });

  it("returns null for malformed phase strings", () => {
    expect(parsePhase("not-a-phase")).toBeNull();
    expect(parsePhase("1901-NEUTRAL-MOVEMENT")).toBeNull();
    expect(parsePhase("")).toBeNull();
  });
});

describe("aggregateTokenUsage", () => {
  it("deduplicates negotiation messages into actor turn and accumulated totals", () => {
    const usage = {
      modelCallCount: 1,
      inputTokens: 100,
      outputTokens: 20,
      cacheReadInputTokens: 50,
      cacheWriteInputTokens: 5,
    };
    const result = aggregateTokenUsage([
      frame({
        sequence: "1",
        phase: "1901-SPRING-MOVEMENT",
        type: "MESSAGE",
        payload: { from: "FRANCE", round: 1, tokenUsage: usage },
      }),
      frame({
        sequence: "2",
        phase: "1901-SPRING-MOVEMENT",
        type: "MESSAGE",
        payload: { from: "FRANCE", round: 1, tokenUsage: usage },
      }),
      frame({
        sequence: "3",
        phase: "1901-SPRING-MOVEMENT",
        type: "ORDER_SUBMITTED",
        payload: {
          power: "FRANCE",
          tokenUsage: {
            modelCallCount: 1,
            inputTokens: 40,
            outputTokens: 10,
            cacheReadInputTokens: 0,
            cacheWriteInputTokens: 0,
          },
        },
      }),
    ], "1901-SPRING-MOVEMENT", ["FRANCE", "GERMANY"]);

    expect(result).toEqual([
      {
        actor: "FRANCE",
        thisTurn: {
          modelCallCount: 2,
          inputTokens: 140,
          outputTokens: 30,
          cacheReadInputTokens: 50,
          cacheWriteInputTokens: 5,
        },
        accumulated: {
          modelCallCount: 2,
          inputTokens: 140,
          outputTokens: 30,
          cacheReadInputTokens: 50,
          cacheWriteInputTokens: 5,
        },
      },
      { actor: "GERMANY", thisTurn: { modelCallCount: 0, inputTokens: 0, outputTokens: 0, cacheReadInputTokens: 0, cacheWriteInputTokens: 0 }, accumulated: { modelCallCount: 0, inputTokens: 0, outputTokens: 0, cacheReadInputTokens: 0, cacheWriteInputTokens: 0 } },
      { actor: "NARRATOR", thisTurn: { modelCallCount: 0, inputTokens: 0, outputTokens: 0, cacheReadInputTokens: 0, cacheWriteInputTokens: 0 }, accumulated: { modelCallCount: 0, inputTokens: 0, outputTokens: 0, cacheReadInputTokens: 0, cacheWriteInputTokens: 0 } },
      {
        actor: "TOTAL",
        thisTurn: {
          modelCallCount: 2,
          inputTokens: 140,
          outputTokens: 30,
          cacheReadInputTokens: 50,
          cacheWriteInputTokens: 5,
        },
        accumulated: {
          modelCallCount: 2,
          inputTokens: 140,
          outputTokens: 30,
          cacheReadInputTokens: 50,
          cacheWriteInputTokens: 5,
        },
      },
    ]);
  });

  it("keeps earlier narrator usage out of this-turn totals", () => {
    const result = aggregateTokenUsage(
      [
        frame({
          sequence: "1",
          phase: "1901-SPRING-MOVEMENT",
          type: "NARRATION",
          payload: {
            tokenUsage: {
              modelCallCount: 1,
              inputTokens: 20,
              outputTokens: 5,
              cacheReadInputTokens: 10,
              cacheWriteInputTokens: 0,
            },
          },
        }),
        frame({
          sequence: "2",
          phase: "1901-FALL-MOVEMENT",
          type: "ORDER_SUBMITTED",
          payload: {
            power: "FRANCE",
            tokenUsage: {
              modelCallCount: 1,
              inputTokens: 30,
              outputTokens: 6,
              cacheReadInputTokens: 0,
              cacheWriteInputTokens: 0,
            },
          },
        }),
      ],
      "1901-FALL-MOVEMENT",
      ["FRANCE"],
    );

    expect(result.find((row) => row.actor === "NARRATOR")).toEqual({
      actor: "NARRATOR",
      thisTurn: {
        modelCallCount: 0,
        inputTokens: 0,
        outputTokens: 0,
        cacheReadInputTokens: 0,
        cacheWriteInputTokens: 0,
      },
      accumulated: {
        modelCallCount: 1,
        inputTokens: 20,
        outputTokens: 5,
        cacheReadInputTokens: 10,
        cacheWriteInputTokens: 0,
      },
    });
    expect(result.find((row) => row.actor === "TOTAL")?.accumulated.inputTokens).toBe(50);
  });
});

describe("calculateTokenUsageCost", () => {
  it("prices only uncached input at the normal input rate", () => {
    expect(
      calculateTokenUsageCost(
        {
          modelCallCount: 1,
          inputTokens: 1_000,
          outputTokens: 500,
          cacheReadInputTokens: 100,
          cacheWriteInputTokens: 25,
        },
        { inputPricePer1k: 0.00105, outputPricePer1k: 0.0042 },
      ),
    ).toBeCloseTo(0.00315);
  });
});

describe("tokenUsageCostForModel", () => {
  const usage = {
    modelCallCount: 1,
    inputTokens: 1_000,
    outputTokens: 1_000,
    cacheReadInputTokens: 0,
    cacheWriteInputTokens: 0,
  };
  const catalog = [
    { provider: "huggingface", modelId: "shared", displayName: "HF", inputPricePer1k: 1, outputPricePer1k: 2 },
    { provider: "ollama-cloud", modelId: "shared", displayName: "OC", billing: "subscription" as const },
    { provider: "bedrock-runtime", modelId: "solo", displayName: "Solo", inputPricePer1k: 3, outputPricePer1k: 4 },
  ];

  it("prices colliding modelIds by their own provider", () => {
    expect(
      tokenUsageCostForModel(catalog, { provider: "huggingface", modelId: "shared" }, usage),
    ).toEqual({ costUsd: 3, subscription: false });
  });

  it("returns an unknown cost for subscription billing, never zero", () => {
    expect(
      tokenUsageCostForModel(catalog, { provider: "ollama-cloud", modelId: "shared" }, usage),
    ).toEqual({ costUsd: null, subscription: true });
  });

  it("prices a legacy modelId-only reference only when unambiguous", () => {
    expect(tokenUsageCostForModel(catalog, { modelId: "solo" }, usage).costUsd).toBe(7);
    expect(tokenUsageCostForModel(catalog, { modelId: "shared" }, usage).costUsd).toBeNull();
    expect(tokenUsageCostForModel(catalog, undefined, usage).costUsd).toBeNull();
  });
});

describe("formatCostUsd", () => {
  it("renders unknown costs as n/a and known costs in USD", () => {
    expect(formatCostUsd(null)).toBe("n/a");
    expect(formatCostUsd(undefined)).toBe("n/a");
    expect(formatCostUsd(0)).toBe("$0.0000");
    expect(formatCostUsd(1.5)).toBe("$1.5000");
  });
});

describe("latestPhaseInfo", () => {
  it("returns the most recent parseable phase, newest first", () => {
    const frames: Frame[] = [
      frame({ sequence: "1", phase: "1901-SPRING-MOVEMENT", type: "NARRATION" }),
      frame({ sequence: "2", phase: "1901-SPRING-MOVEMENT", type: "BOARD_STATE" }),
    ];
    expect(latestPhaseInfo(frames)?.label).toBe("1901 Spring — Movement");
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

  it("shows only adjustments as the winter step", () => {
    const steps = buildSeasonSteps(parsePhase("1901-WINTER-ADJUSTMENT")!);
    expect(steps.map((s) => [s.label, s.status])).toEqual([
      ["Adjustments", "current"],
    ]);
  });

  it("keeps the bar on Negotiate while the season is still in negotiation", () => {
    const steps = buildSeasonSteps(parsePhase("1901-SPRING-MOVEMENT")!, true);
    expect(steps.map((s) => [s.label, s.status])).toEqual([
      ["Negotiate", "current"],
      ["Orders", "pending"],
      ["Retreats", "pending"],
    ]);
  });

  it("advances to Orders once negotiation is over", () => {
    const steps = buildSeasonSteps(parsePhase("1901-SPRING-MOVEMENT")!, false);
    expect(steps.map((s) => [s.label, s.status])).toEqual([
      ["Negotiate", "completed"],
      ["Orders", "current"],
      ["Retreats", "pending"],
    ]);
  });

  it("surfaces the active negotiation round on the Negotiate step", () => {
    const steps = buildSeasonSteps(parsePhase("1901-SPRING-NEGOTIATION-R2", 3)!);
    const negotiate = steps.find((s) => s.label === "Negotiate")!;
    expect(negotiate.status).toBe("current");
    expect(negotiate.details).toBe("Round 2 of 3");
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

describe("seasonInNegotiation", () => {
  it("is true while the season has messages but no orders yet", () => {
    const frames: Frame[] = [
      frame({ sequence: "1", phase: "1901-SPRING-MOVEMENT", type: "NARRATION" }),
      frame({ sequence: "2", phase: "1901-SPRING-MOVEMENT", type: "MESSAGE" }),
    ];
    expect(seasonInNegotiation(frames, parsePhase("1901-SPRING-MOVEMENT")!)).toBe(
      true,
    );
  });

  it("keeps negotiating after an opening board snapshot", () => {
    const frames: Frame[] = [
      frame({
        sequence: "1",
        phase: "1901-SPRING-MOVEMENT",
        type: "BOARD_STATE",
        payload: BOARD,
      }),
      frame({ sequence: "2", phase: "1901-SPRING-MOVEMENT", type: "MESSAGE" }),
    ];
    expect(seasonInNegotiation(frames, parsePhase("1901-SPRING-MOVEMENT")!)).toBe(
      true,
    );
  });

  it.each(["BOARD_STATE", "DIARY_ENTRY", "NARRATION", "NEGOTIATION_READY"])(
    "starts on negotiation for opening %s frames",
    (type) => {
      expect(seasonInNegotiation(
        [frame({ sequence: "1", phase: BOARD.phase, type })],
        parsePhase(BOARD.phase)!,
      )).toBe(true);
    },
  );

  it.each(["ORDER_SUBMITTED", "RESOLUTION"])(
    "advances past negotiation after %s",
    (type) => {
      expect(seasonInNegotiation([
        frame({ sequence: "1", phase: BOARD.phase, type: "MESSAGE" }),
        frame({ sequence: "2", phase: BOARD.phase, type }),
      ], parsePhase(BOARD.phase)!)).toBe(false);
    },
  );

  it("is false when no negotiation activity has been observed", () => {
    const frames: Frame[] = [
      frame({
        sequence: "1",
        phase: "1901-SPRING-MOVEMENT",
        type: "ORDER_SUBMITTED",
      }),
    ];
    expect(seasonInNegotiation(frames, parsePhase("1901-SPRING-MOVEMENT")!)).toBe(
      false,
    );
  });

  it("only considers frames in the same season", () => {
    const frames: Frame[] = [
      frame({ sequence: "1", phase: "1901-SUMMER-MOVEMENT", type: "MESSAGE" }),
      frame({ sequence: "2", phase: "1901-SPRING-MOVEMENT", type: "ORDER_SUBMITTED" }),
    ];
    expect(seasonInNegotiation(frames, parsePhase("1901-SPRING-MOVEMENT")!)).toBe(
      false,
    );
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
    expect(groups[0].label).toBe("1901 Spring — Movement");
    expect(groups[1].frameCount).toBe(1);
  });

  it("falls back to the raw phase string for an unparseable label", () => {
    const frames: Frame[] = [
      frame({ sequence: "1", phase: "weird-phase", type: "MESSAGE" }),
    ];
    expect(groupByPhase(frames)[0].label).toBe("weird-phase");
  });
});

describe("attachPhaselessFrames", () => {
  const f = (sequence: string, phase: string, type = "BOARD_STATE") => frame({ sequence, phase, type });

  it("joins a frame without a game phase to the last real phase before it", () => {
    const frames = [f("1", "1901-SPRING-MOVEMENT"), f("2", "1901-FALL-MOVEMENT"), f("3", "N/A", "ABORTED")];

    const result = attachPhaselessFrames(frames);

    expect(result.map((item) => item.phase)).toEqual([
      "1901-SPRING-MOVEMENT",
      "1901-FALL-MOVEMENT",
      "1901-FALL-MOVEMENT",
    ]);
    expect(result[2]).toMatchObject({ sequence: "3", type: "ABORTED" });
    // The input frames are never mutated.
    expect(frames[2].phase).toBe("N/A");
  });

  it("leaves leading phaseless frames alone and returns the same array when nothing changes", () => {
    const leading = [f("1", "N/A", "ABORTED")];
    expect(attachPhaselessFrames(leading)).toEqual(leading);

    const normal = [f("1", "1901-SPRING-MOVEMENT")];
    expect(attachPhaselessFrames(normal)).toBe(normal);
  });
});
