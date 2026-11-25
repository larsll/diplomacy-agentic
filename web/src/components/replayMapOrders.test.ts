import { describe, expect, it } from "vitest";

import type { Frame } from "../api";
import {
  adjustmentsForTab,
  dislodgedForTab,
  isSuccessfulOrder,
  ordersForTab,
  withRetreatingUnits,
} from "./replayMapOrders";
import type { BoardPayload } from "./replayMapSvg";

function frame(type: string, payload: unknown): Frame {
  return { sequence: "1", phase: "1901-SPRING-MOVEMENT", type, timestamp: "", payload } as Frame;
}

const SUBMITTED = frame("ORDER_SUBMITTED", {
  power: "FRANCE",
  orders: [
    { type: "MOVE", location: "Paris", destination: "Burgundy" },
    { type: "SUPPORT", location: "Marseilles", source: "Paris", destination: "Burgundy" },
    { type: "BUILD", location: "Brest" },
  ],
});

const RESOLUTION = frame("RESOLUTION", [
  { type: "MOVE", location: "Paris", destination: "Burgundy", power: "FRANCE", result: "succeeded" },
  { type: "MOVE", location: "Munich", destination: "Burgundy", power: "GERMANY", result: "bounced, holds at Munich" },
  { type: "SUPPORT", location: "Marseilles", source: "Paris", destination: "Burgundy", power: "FRANCE", result: "support cut" },
  { type: "CONVOY_TRANSPORT", location: "English Channel", source: "London", destination: "Belgium", power: "ENGLAND", result: "convoy succeeded" },
  { type: "HOLD", location: "Rome", power: "ITALY", result: "dislodged (retreat to: Venice)" },
  { type: "HOLD", location: "Berlin", power: "GERMANY", result: "held" },
]);

describe("ordersForTab", () => {
  it("returns every submitted drawable order on the Orders tab, tagged with the power", () => {
    const orders = ordersForTab("orders", [SUBMITTED, RESOLUTION]);
    expect(orders.map((order) => [order.power, order.type, order.location])).toEqual([
      ["FRANCE", "MOVE", "Paris"],
      ["FRANCE", "SUPPORT", "Marseilles"],
    ]);
  });

  it("includes the legal subset of a salvaged order sheet", () => {
    const salvage = frame("DEGRADED_EVENT", {
      power: "ITALY",
      fallback: "SALVAGE",
      orders: [{ type: "HOLD", location: "Rome" }],
    });
    const hold = frame("DEGRADED_EVENT", { power: "ITALY", fallback: "HOLD" });
    expect(ordersForTab("orders", [salvage, hold]).map((order) => order.power)).toEqual(["ITALY"]);
  });

  it("returns only orders that took effect on the Adjudication tab", () => {
    const orders = ordersForTab("cleanup", [SUBMITTED, RESOLUTION]);
    expect(orders.map((order) => [order.power, order.type, order.location])).toEqual([
      ["FRANCE", "MOVE", "Paris"],
      ["ENGLAND", "CONVOY_TRANSPORT", "English Channel"],
      ["GERMANY", "HOLD", "Berlin"],
    ]);
  });

  it("omits supports (given) for moves that bounced, but keeps supports for moves that succeeded or held units", () => {
    const resolution = frame("RESOLUTION", [
      { type: "MOVE", location: "Paris", destination: "Burgundy", power: "FRANCE", result: "bounced, holds at Paris" },
      { type: "SUPPORT", location: "Marseilles", source: "Paris", destination: "Burgundy", power: "FRANCE", result: "support given" },
      { type: "MOVE", location: "Kiel Coast", destination: "Denmark", power: "GERMANY", result: "succeeded" },
      { type: "SUPPORT", location: "Berlin", source: "Kiel", destination: "Denmark", power: "GERMANY", result: "support given" },
      { type: "SUPPORT", location: "Munich", source: "Berlin", destination: "Berlin", power: "GERMANY", result: "support given" },
    ]);

    expect(ordersForTab("cleanup", [resolution]).map((order) => [order.type, order.location])).toEqual([
      ["MOVE", "Kiel Coast"],
      ["SUPPORT", "Berlin"],
      ["SUPPORT", "Munich"],
    ]);
  });

  it("omits convoys for convoyed moves that failed", () => {
    const resolution = frame("RESOLUTION", [
      { type: "CONVOY_MOVE", location: "London", destination: "Belgium", power: "ENGLAND", result: "bounced, holds at London" },
      { type: "CONVOY_TRANSPORT", location: "North Sea", source: "London", destination: "Belgium", power: "ENGLAND", result: "convoy succeeded" },
      { type: "CONVOY_MOVE", location: "Liverpool", destination: "Norway", power: "ENGLAND", result: "succeeded" },
      { type: "CONVOY_TRANSPORT", location: "Norwegian Sea", source: "Liverpool", destination: "Norway", power: "ENGLAND", result: "convoy succeeded" },
    ]);

    expect(ordersForTab("cleanup", [resolution]).map((order) => [order.type, order.location])).toEqual([
      ["CONVOY_MOVE", "Liverpool"],
      ["CONVOY_TRANSPORT", "Norwegian Sea"],
    ]);
  });

  it("returns nothing for other tabs and malformed payloads", () => {
    expect(ordersForTab("diaries", [SUBMITTED, RESOLUTION])).toEqual([]);
    expect(ordersForTab(null, [SUBMITTED])).toEqual([]);
    expect(ordersForTab("orders", [frame("ORDER_SUBMITTED", { orders: [null, 3, { type: "MOVE" }] })])).toEqual([]);
    expect(ordersForTab("cleanup", [frame("RESOLUTION", { not: "a list" })])).toEqual([]);
  });
});

describe("dislodgedForTab", () => {
  it("lists dislodged units of any order type on the Adjudication tab only", () => {
    expect(dislodgedForTab("cleanup", [SUBMITTED, RESOLUTION])).toEqual([{ power: "ITALY", location: "Rome" }]);
    expect(dislodgedForTab("orders", [RESOLUTION])).toEqual([]);
    expect(dislodgedForTab(null, [RESOLUTION])).toEqual([]);
  });
});

describe("isSuccessfulOrder", () => {
  it.each([
    ["MOVE", "succeeded", true],
    ["MOVE", "bounced, holds at Paris", false],
    ["CONVOY_MOVE", "dislodged (retreat to: none - must disband)", false],
    ["RETREAT", "succeeded", true],
    ["RETREAT", "failed", false],
    ["SUPPORT", "support given", true],
    ["SUPPORT", "support cut", false],
    ["CONVOY_TRANSPORT", "convoy disrupted", false],
    ["HOLD", "held", true],
    ["MOVE", undefined, false],
  ])("%s with result %s -> %s", (type, result, expected) => {
    expect(isSuccessfulOrder({ type, result })).toBe(expected);
  });
});

describe("withRetreatingUnits", () => {
  it("adds units listed as dislodged back onto the board and reports them", () => {
    const board = {
      phase: "1901-FALL-RETREAT",
      units: [{ power: "GERMANY", type: "ARMY", location: "Paris" }],
      supplyCenters: {},
      dislodged: [{ power: "FRANCE", type: "ARMY", location: "Paris" }],
    } as unknown as BoardPayload;

    const result = withRetreatingUnits(board);

    expect(result.board.units.map((unit) => unit.power)).toEqual(["GERMANY", "FRANCE"]);
    expect(result.retreating).toEqual([{ power: "FRANCE", location: "Paris" }]);
  });

  it("leaves a board without dislodged units unchanged", () => {
    const board = { phase: "1901-SPRING-MOVEMENT", units: [], supplyCenters: {} } as unknown as BoardPayload;

    expect(withRetreatingUnits(board).retreating).toEqual([]);
  });
});

describe("adjustmentsForTab", () => {
  const submitted = frame("ORDER_SUBMITTED", {
    power: "GERMANY",
    orders: [
      { type: "BUILD", location: "Kiel Coast", unitType: "FLEET" },
      { type: "DISBAND", location: "Serbia" },
    ],
  });
  const resolution = frame("RESOLUTION", [
    { type: "BUILD", location: "Kiel Coast", unitType: "FLEET", power: "GERMANY", result: "succeeded" },
    { type: "BUILD", location: "Berlin", unitType: "ARMY", power: "GERMANY", result: "failed" },
    { type: "DISBAND", location: "Serbia", power: "TURKEY", result: "disbanded" },
    { type: "WAIVE", power: "GERMANY", result: "blocked, no unoccupied home supply center" },
  ]);

  it("collects carried-out builds and disbands on the adjudication tab and ignores waived builds", () => {
    expect(adjustmentsForTab("cleanup", [submitted, resolution])).toEqual({
      built: [{ power: "GERMANY", location: "Kiel Coast" }],
      builtUnits: [{ power: "GERMANY", location: "Kiel Coast", type: "FLEET" }],
      disbanded: [{ power: "TURKEY", location: "Serbia" }],
    });
  });

  it("collects the requested builds and disbands on the orders tab, owned by the submitting power", () => {
    expect(adjustmentsForTab("orders", [submitted, resolution])).toEqual({
      built: [{ power: "GERMANY", location: "Kiel Coast" }],
      builtUnits: [{ power: "GERMANY", location: "Kiel Coast", type: "FLEET" }],
      disbanded: [{ power: "GERMANY", location: "Serbia" }],
    });
  });

  it("marks nothing on other tabs", () => {
    expect(adjustmentsForTab(null, [submitted, resolution]).builtUnits).toEqual([]);
  });
});
