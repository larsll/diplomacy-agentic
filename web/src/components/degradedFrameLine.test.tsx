import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { Frame } from "../api";
import { degradeReasonLabel } from "../degradeReasons";
import { FrameLine } from "./replayParts";

function degraded(payload: Record<string, unknown>): Frame {
  return {
    sequence: "1",
    type: "DEGRADED_EVENT",
    phase: "1901-SPRING-MOVEMENT",
    timestamp: "2026-01-01T00:00:00Z",
    payload,
  };
}

describe("degraded frame line", () => {
  afterEach(() => {
    cleanup();
  });

  it("explains the reason code in plain language and keeps the detail", () => {
    const { container } = render(
      <FrameLine
        frame={degraded({
          power: "FRANCE",
          reason: "TIMEOUT",
          fallback: "HOLD",
          detail: "The model did not answer within the 90s call limit.",
        })}
      />
    );

    expect(container.textContent).toContain(
      "FRANCE degraded (TIMEOUT: the model did not answer in time) — fallback: HOLD: " +
        "The model did not answer within the 90s call limit."
    );
  });

  it("falls back to the raw code for an unknown reason", () => {
    expect(degradeReasonLabel("SOMETHING_NEW")).toBe("SOMETHING_NEW");
  });
});
