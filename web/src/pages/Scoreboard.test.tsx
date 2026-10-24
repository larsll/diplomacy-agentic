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
      ],
      nextCursor: undefined,
    });

    const { container } = renderScoreboard();

    // The degraded-events table (the last one) has exactly one row per power,
    // regardless of how many events that power accumulated (FRANCE had two).
    // Cloudscape mirrors heading text into an aria region, so match by index.
    await screen.findAllByText(/Rules compliance/);
    const degradedTable = createWrapper(container).findAllTables()[1];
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

  it("shows retry statistics per model from outcome-frame token usage", async () => {
    const usage = (modelCallCount: number, failedCallCount?: number) => ({
      tokenUsage: {
        modelCallCount,
        inputTokens: 1,
        outputTokens: 1,
        cacheReadInputTokens: 0,
        cacheWriteInputTokens: 0,
        modelId: "model-a",
        ...(failedCallCount === undefined ? {} : { failedCallCount }),
      },
    });
    vi.mocked(getFrames).mockResolvedValue({
      frames: [
        { ...frame("ORDER_SUBMITTED", { power: "FRANCE", ...usage(1, 0) }), sequence: "1" },
        { ...frame("ORDER_SUBMITTED", { power: "FRANCE", ...usage(3, 0) }), sequence: "2" },
      ],
      nextCursor: undefined,
    });

    const { container } = renderScoreboard();

    await screen.findAllByText(/Model call retries/);
    const retryTable = createWrapper(container).findAllTables()[2];
    await vi.waitFor(() => expect(retryTable.findRows()).toHaveLength(1));
    const cells = [1, 2, 3, 4, 5, 6, 7].map(
      (column) => retryTable.findBodyCell(1, column)?.getElement().textContent,
    );
    // model, requests, extra retry calls, requests needing a retry, rate, content, technical
    expect(cells).toEqual(["model-a", "2", "2", "1", "50.0%", "2", "0"]);
  });
});
