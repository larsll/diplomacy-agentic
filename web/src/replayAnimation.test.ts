import { describe, expect, it } from "vitest";

import type { Frame } from "./api";
import { animationLabel, buildAnimationFrames } from "./replayAnimation";

function frame(sequence: number, type: string, phase: string, payload: unknown): Frame {
  return {
    sequence: String(sequence).padStart(5, "0"),
    type,
    phase,
    timestamp: "2026-01-01T00:00:00Z",
    payload: payload as Frame["payload"],
  };
}

function board(phase: string, location: string) {
  return {
    phase,
    units: [{ power: "FRANCE", type: "ARMY", location }],
    supplyCenters: { FRANCE: ["Paris"] },
  };
}

const SPRING = "1901-SPRING-MOVEMENT";
const FALL = "1901-FALL-MOVEMENT";
const WINTER = "1901-WINTER-ADJUSTMENT";

const FRAMES: Frame[] = [
  frame(1, "BOARD_STATE", SPRING, board(SPRING, "Paris")),
  frame(2, "MESSAGE", SPRING, { from: "FRANCE", to: "PUBLIC", body: "hi" }),
  frame(3, "ORDER_SUBMITTED", SPRING, {
    power: "FRANCE",
    orders: [{ type: "MOVE", location: "Paris", destination: "Burgundy" }],
  }),
  frame(4, "RESOLUTION", SPRING, [
    { type: "MOVE", location: "Paris", destination: "Burgundy", power: "FRANCE", result: "succeeded" },
  ]),
  frame(5, "BOARD_STATE", FALL, board(FALL, "Burgundy")),
  frame(6, "ORDER_SUBMITTED", FALL, {
    power: "FRANCE",
    orders: [{ type: "HOLD", location: "Burgundy" }],
  }),
  frame(7, "RESOLUTION", FALL, [{ type: "HOLD", location: "Burgundy", power: "FRANCE", result: "held" }]),
  frame(8, "BOARD_STATE", WINTER, board(WINTER, "Burgundy")),
];

describe("animationLabel", () => {
  it("reads year, phase, sub-phase", () => {
    expect(animationLabel(SPRING, "orders")).toBe("1901 | Spring | Movement | Orders");
    expect(animationLabel("1901-FALL-RETREAT", "adjudicated")).toBe("1901 | Fall | Retreats | Results");
    expect(animationLabel("1901-FALL-RETREAT", "result")).toBe("1901 | Fall | Retreats | Positions");
    expect(animationLabel(WINTER, "start")).toBe("1901 | Winter | Adjustments | Start");
    expect(animationLabel("not a phase", "start")).toBe("not a phase");
  });
});

describe("buildAnimationFrames", () => {
  it("builds start, orders, adjudicated and result pictures per phase without repeating boards", () => {
    const pictures = buildAnimationFrames(FRAMES);

    expect(pictures.map((picture) => picture.label)).toEqual([
      "1901 | Spring | Movement | Start",
      "1901 | Spring | Movement | Orders",
      "1901 | Spring | Movement | Results",
      "1901 | Spring | Movement | Positions",
      "1901 | Fall | Movement | Orders",
      "1901 | Fall | Movement | Results",
      "1901 | Fall | Movement | Positions",
    ]);
  });

  it("draws requested and successful orders on the starting board, and the result on the next board", () => {
    const [start, orders, adjudicated, result] = buildAnimationFrames(FRAMES);

    expect(start.orders).toEqual([]);
    expect(orders.orders.map((order) => order.type)).toEqual(["MOVE"]);
    expect(orders.board.units[0].location).toBe("Paris");
    expect(adjudicated.orders.map((order) => order.result)).toEqual(["succeeded"]);
    expect(result.orders).toEqual([]);
    expect(result.board.units[0].location).toBe("Burgundy");
  });

  it("draws builds and disbands in a single adjustment Results picture before the clean board", () => {
    const frames = [
      frame(1, "BOARD_STATE", WINTER, {
        ...board(WINTER, "Paris"),
        units: [{ power: "FRANCE", type: "ARMY", location: "Paris" }],
      }),
      frame(2, "RESOLUTION", WINTER, [
        { type: "BUILD", location: "Brest Coast", unitType: "FLEET", power: "FRANCE", result: "succeeded" },
        { type: "DISBAND", location: "Paris", power: "FRANCE", result: "disbanded" },
        { type: "WAIVE", power: "GERMANY", result: "blocked, no unoccupied home supply center" },
      ]),
      frame(3, "BOARD_STATE", "1902-SPRING-MOVEMENT", board("1902-SPRING-MOVEMENT", "Brest Coast")),
    ];

    const pictures = buildAnimationFrames(frames);

    expect(pictures.map((picture) => picture.label)).toEqual([
      "1901 | Winter | Adjustments | Start",
      "1901 | Winter | Adjustments | Results",
      "1901 | Winter | Adjustments | Positions",
    ]);
    expect(pictures[1].board.units.map((unit) => unit.location)).toEqual(["Paris", "Brest Coast"]);
    expect(pictures[1].adjustments).toEqual({
      built: [{ power: "FRANCE", location: "Brest Coast" }],
      disbanded: [{ power: "FRANCE", location: "Paris" }],
    });
    expect(pictures[2].adjustments).toBeUndefined();
  });

  it("skips steps with nothing to draw and the result of the last phase", () => {
    const winterOnly = [FRAMES[7]];
    expect(buildAnimationFrames(winterOnly).map((picture) => picture.label)).toEqual(["1901 | Winter | Adjustments | Start"]);
    expect(buildAnimationFrames([])).toEqual([]);
  });

  it("stripes units the engine dislodged in the adjudicated picture", () => {
    const frames = [
      frame(1, "BOARD_STATE", SPRING, board(SPRING, "Paris")),
      frame(2, "RESOLUTION", SPRING, [
        {
          type: "HOLD",
          location: "Paris",
          power: "FRANCE",
          result: "dislodged (retreat to: none - must disband)",
        },
      ]),
    ];

    const adjudicated = buildAnimationFrames(frames).find((picture) => picture.label.endsWith("Results"));

    expect(adjudicated?.orders).toEqual([]);
    expect(adjudicated?.dislodged).toEqual([{ power: "FRANCE", location: "Paris" }]);
  });

  it("draws units awaiting retreat, striped, in a single Retreats picture without Orders or Adjudicated", () => {
    const retreat = "1901-FALL-RETREAT";
    const retreatBoard = {
      phase: retreat,
      units: [{ power: "GERMANY", type: "ARMY", location: "Paris" }],
      supplyCenters: {},
      dislodged: [{ power: "FRANCE", type: "ARMY", location: "Paris", retreatOptions: ["Gascony"] }],
    };
    const frames = [
      frame(1, "BOARD_STATE", retreat, retreatBoard),
      frame(2, "ORDER_SUBMITTED", retreat, {
        power: "FRANCE",
        orders: [{ type: "RETREAT", location: "Paris", destination: "Gascony" }],
      }),
      frame(3, "RESOLUTION", retreat, [
        { type: "RETREAT", location: "Paris", destination: "Gascony", power: "FRANCE", result: "succeeded" },
      ]),
    ];

    const pictures = buildAnimationFrames(frames);
    const retreats = pictures[1];

    expect(pictures.map((picture) => picture.label)).toEqual(["1901 | Fall | Retreats | Start", "1901 | Fall | Retreats | Results"]);
    expect(retreats.orders.map((order) => order.type)).toEqual(["RETREAT"]);
    expect(retreats.board.units.map((unit) => unit.power)).toEqual(["GERMANY", "FRANCE"]);
    expect(retreats.dislodged).toEqual([{ power: "FRANCE", location: "Paris" }]);
  });

  it("keeps units awaiting retreat on the result picture of the movement phase", () => {
    const retreat = "1901-SPRING-RETREAT";
    const frames = [
      frame(1, "BOARD_STATE", SPRING, board(SPRING, "Paris")),
      frame(2, "BOARD_STATE", retreat, {
        phase: retreat,
        units: [{ power: "GERMANY", type: "ARMY", location: "Paris" }],
        supplyCenters: {},
        dislodged: [{ power: "FRANCE", type: "ARMY", location: "Paris", retreatOptions: [] }],
      }),
    ];

    const result = buildAnimationFrames(frames).find((picture) => picture.label.endsWith("Positions"));

    expect(result?.board.units.map((unit) => unit.power)).toEqual(["GERMANY", "FRANCE"]);
    expect(result?.dislodged).toEqual([{ power: "FRANCE", location: "Paris" }]);
  });
});
