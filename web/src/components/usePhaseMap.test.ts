import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Frame } from "../api";
import { usePhaseMap } from "./usePhaseMap";

const FRAMES: Frame[] = [
  {
    sequence: "1",
    phase: "1901-FALL-MOVEMENT",
    type: "ORDER_SUBMITTED",
    payload: { power: "FRANCE", orders: [{ type: "HOLD", location: "Paris" }] },
    timestamp: "2026-10-01T00:00:00Z",
  },
];

describe("usePhaseMap", () => {
  it("does not draw a new phase's orders for the tab reported by the previous phase", () => {
    const { result, rerender } = renderHook(
      ({ phase }) => usePhaseMap(null, FRAMES, phase),
      { initialProps: { phase: "1901-WINTER-ADJUSTMENT" } },
    );
    act(() => result.current.setActiveDetailTab("orders"));
    expect(result.current.orders).toHaveLength(1);

    rerender({ phase: "1901-FALL-MOVEMENT" });
    expect(result.current.orders).toEqual([]);

    act(() => result.current.setActiveDetailTab("orders"));
    expect(result.current.orders).toHaveLength(1);
  });
});
