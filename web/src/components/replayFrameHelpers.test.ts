import { describe, expect, it } from "vitest";

import type { Frame } from "../api";
import { detailPositions, formatOrder, stepDetail, tabForFrame } from "./replayFrameHelpers";

describe("formatOrder", () => {
  it("renders well-formed movement and support orders as before", () => {
    expect(formatOrder({ type: "HOLD", location: "London Coast" })).toBe("HOLD London Coast");
    expect(
      formatOrder({ type: "MOVE", location: "Liverpool", destination: "Paris" }),
    ).toBe("MOVE Liverpool -> Paris");
    expect(
      formatOrder({
        type: "SUPPORT",
        location: "London",
        source: "Edinburgh",
        destination: "Edinburgh",
      }),
    ).toBe("London SUPPORT HOLD Edinburgh");
  });

  it("renders BUILD orders with the unit type", () => {
    expect(formatOrder({ type: "BUILD", location: "Berlin", unitType: "ARMY" })).toBe(
      "BUILD ARMY Berlin",
    );
  });

  it("renders a WAIVE outcome without a location", () => {
    expect(formatOrder({ type: "WAIVE", count: 2 })).toBe("WAIVE 2 build(s)");
  });

  it("never emits 'undefined' for a missing type and keeps the available fields", () => {
    // Issue #71: a salvaged order that omitted "type" (location + destination only).
    const text = formatOrder({ location: "Budapest", destination: "Trieste" });
    expect(text).not.toContain("undefined");
    // The malformed field is named and the provided fields are retained for debugging.
    expect(text).toContain("missing type");
    expect(text).toContain("Budapest");
    expect(text).toContain("Trieste");
  });

  it("still avoids 'undefined' when a location is missing", () => {
    expect(formatOrder({ type: "HOLD", destination: "Paris" })).not.toContain("undefined");
  });
});

describe("tabForFrame", () => {
  const frame = (type: string): Frame =>
    ({ type, phase: "1901-SPRING-MOVEMENT", payload: {} }) as unknown as Frame;

  it("keeps model-attempt telemetry out of every tab", () => {
    expect(tabForFrame(frame("MODEL_ATTEMPT"))).toBeNull();
  });

  it("still routes unknown frame types to adjudication", () => {
    expect(tabForFrame(frame("RESOLUTION"))).toBe("cleanup");
  });
});

describe("stepping through detail tabs", () => {
  const frame = (phase: string, type: string): Frame => ({
    sequence: "1",
    timestamp: "2026-09-23T00:00:00Z",
    type,
    phase,
    payload: {},
  });
  const FRAMES = [
    frame("1901-SPRING-MOVEMENT", "NARRATION"),
    frame("1901-SPRING-MOVEMENT", "ORDER_SUBMITTED"),
    frame("1901-SPRING-MOVEMENT", "ORDER_RESOLVED"),
    frame("1901-SPRING-MOVEMENT", "BOARD_STATE"),
    frame("1901-FALL-MOVEMENT", "DIARY_ENTRY"),
    frame("1901-FALL-MOVEMENT", "NARRATION"),
  ];
  const positions = detailPositions(FRAMES);

  it("lists only tabs that have frames, in display order, phase by phase", () => {
    expect(positions.map((p) => `${p.phase}:${p.tab}`)).toEqual([
      "1901-SPRING-MOVEMENT:narrator",
      "1901-SPRING-MOVEMENT:orders",
      "1901-SPRING-MOVEMENT:cleanup",
      "1901-FALL-MOVEMENT:diaries",
      "1901-FALL-MOVEMENT:narrator",
    ]);
  });

  it("runs from the last tab of a phase into the first tab of the next, and back", () => {
    const last = { phase: "1901-SPRING-MOVEMENT", tab: "cleanup" } as const;
    expect(stepDetail(positions, last, 1)).toEqual({ phase: "1901-FALL-MOVEMENT", tab: "diaries" });
    const first = { phase: "1901-FALL-MOVEMENT", tab: "diaries" } as const;
    expect(stepDetail(positions, first, -1)).toEqual(last);
  });

  it("stops at the ends of the game", () => {
    expect(stepDetail(positions, { phase: "1901-SPRING-MOVEMENT", tab: "narrator" }, -1)).toBeNull();
    expect(stepDetail(positions, { phase: "1901-FALL-MOVEMENT", tab: "narrator" }, 1)).toBeNull();
  });
});
