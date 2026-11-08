import { describe, expect, it } from "vitest";

import type { Frame } from "../api";
import { dislodgedForTab, isSuccessfulOrder, ordersForTab } from "./replayMapOrders";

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
