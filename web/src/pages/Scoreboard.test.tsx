import createWrapper from "@cloudscape-design/components/test-utils/dom";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { getFrames, type Frame } from "../api";
import Scoreboard from "./Scoreboard";

vi.mock("../api", async (importOriginal) => ({
  ...await importOriginal<typeof import("../api")>(),
  getFrames: vi.fn(),
}));

function frame(type: string, payload: Record<string, unknown>): Frame {
  return {
    sequence: "1",
    type,
    phase: "1901-SPRING-MOVEMENT",
    timestamp: "2026-09-23T00:00:00Z",
    payload,
  };
}

function renderScoreboard() {
  return render(
    <MemoryRouter initialEntries={["/games/game-1"]}>
      <Routes>
        <Route path="/games/:gameId" element={<Scoreboard />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("Scoreboard", () => {
  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("renders a per-phase supply-center table and current standings from BOARD_STATE frames", async () => {
    vi.mocked(getFrames).mockResolvedValue({
      frames: [
        frame("BOARD_STATE", {
          phase: "1901-SPRING-MOVEMENT",
          supplyCenters: { FRANCE: ["Paris"], ENGLAND: ["London", "Liverpool"] },
        }),
      ],
      nextCursor: undefined,
    });

    const { container } = renderScoreboard();

    // Wait for the "Supply centers by phase" table to populate, then scope column
    // assertions to it (the first table) since power names also appear in the
    // degraded table's header cells.
    await screen.findByText("1901-SPRING-MOVEMENT");
    const supplyTable = createWrapper(container).findAllTables()[0];
    const headers = supplyTable.findColumnHeaders().map((h) => h.getElement().textContent ?? "");
    expect(headers).toContain("Phase");
    expect(headers).toContain("FRANCE");
    expect(headers).toContain("ENGLAND");

    // Standings are ranked descending by center count: ENGLAND (2) before FRANCE (1).
    expect(screen.getByText(/Current standings/)).toBeInTheDocument();
    const standings = container.textContent ?? "";
    expect(standings.match(/ENGLAND: 2/g)).toHaveLength(1);
    expect(standings.match(/FRANCE: 1/g)).toHaveLength(1);
  });

  it("aggregates degraded events per power into one row each", async () => {
    vi.mocked(getFrames).mockResolvedValue({
      frames: [
        frame("DEGRADED_EVENT", { power: "FRANCE", reason: "ILLEGAL_ORDER" }),
        frame("DEGRADED_EVENT", { power: "FRANCE", reason: "ILLEGAL_ORDER" }),
        frame("DEGRADED_EVENT", { power: "GERMANY", reason: "TIMEOUT" }),
        frame("MODEL_ATTEMPT", {
          requestId: "recovered-request", invocationId: "initial",
          power: "FRANCE", modelId: "model-a", stage: "ORDERS",
        }),
        frame("MODEL_ATTEMPT", {
          requestId: "recovered-request", invocationId: "retry",
          power: "FRANCE", modelId: "model-a", stage: "ORDERS",
        }),
      ],
      nextCursor: undefined,
    });

    const { container } = renderScoreboard();

    // The degraded-events table (the last one) has exactly one row per power,
    // regardless of how many events that power accumulated (FRANCE had two).
    // Cloudscape mirrors heading text into an aria region, so match by index.
    await screen.findAllByText(/Rules compliance/);
    const degradedTable = createWrapper(container).findAllTables().at(-1)!;
    const rowCount = degradedTable.findRows().length;
    // Powers are sorted alphabetically: FRANCE is row 1, GERMANY is row 2.
    const powerColumn = Array.from({ length: rowCount }, (_, i) =>
      degradedTable.findBodyCell(i + 1, 1)?.getElement().textContent ?? "",
    );
    expect(powerColumn.filter((cell) => cell.includes("FRANCE"))).toHaveLength(1);
    expect(powerColumn.filter((cell) => cell.includes("GERMANY"))).toHaveLength(1);
    // FRANCE's two ILLEGAL_ORDER events are both reflected in its illegal-orders column.
    const franceRow = powerColumn.findIndex((cell) => cell.includes("FRANCE")) + 1;
    expect(degradedTable.findBodyCell(franceRow, 2)?.getElement().textContent).toBe("2");
  });

  it("shows an empty state for degraded events when none are recorded", async () => {
    vi.mocked(getFrames).mockResolvedValue({ frames: [], nextCursor: undefined });

    renderScoreboard();

    expect(await screen.findByText(/No degraded events recorded/)).toBeInTheDocument();
  });

  it("reads retry telemetry after the first 5,000 frames without truncating the game", async () => {
    vi.mocked(getFrames)
      .mockResolvedValueOnce({
        frames: Array.from({ length: 5000 }, () => frame("UNMEASURED", {})),
        nextCursor: "next",
      })
      .mockResolvedValueOnce({
        frames: [frame("MODEL_ATTEMPT", {
          requestId: "game-1:FRANCE:ORDERS", invocationId: "call-1",
          modelId: "observed-model", power: "FRANCE", stage: "ORDERS",
        })],
      });
    renderScoreboard();
    expect(await screen.findAllByText("observed-model")).toHaveLength(1);
    expect(getFrames).toHaveBeenNthCalledWith(2, "game-1", "next");
  });
});
