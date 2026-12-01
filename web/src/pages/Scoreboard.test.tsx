import createWrapper from "@cloudscape-design/components/test-utils/dom";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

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

function board(supplyCenters: Record<string, string[]>, phase = "1901-SPRING-MOVEMENT") {
  return frame("BOARD_STATE", { phase, units: [], supplyCenters });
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
  // RTL's auto-cleanup only registers when vitest `globals` is on, so unmount explicitly.
  afterEach(cleanup);

  beforeEach(() => {
    vi.resetAllMocks();
  });

  it("renders a per-phase supply-center table and current standings from BOARD_STATE frames", async () => {
    vi.mocked(getFrames).mockResolvedValue({
      frames: [
        frame("BOARD_STATE", {
          phase: "1901-SPRING-MOVEMENT",
          units: [],
          supplyCenters: { FRANCE: ["Paris"], ENGLAND: ["London", "Liverpool", "Edinburgh"] },
        }),
        frame("BOARD_STATE", {
          phase: "1901-FALL-MOVEMENT",
          units: [],
          supplyCenters: { FRANCE: ["Paris", "Brest", "Marseilles"], ENGLAND: ["London"] },
        }),
      ],
      nextCursor: undefined,
    });

    const { container } = renderScoreboard();

    // Scope assertions to the first table; power names also appear in other tables' headers.
    await screen.findByText("1901-FALL-MOVEMENT");
    const supplyTable = createWrapper(container).findAllTables()[0];
    const headers = supplyTable.findColumnHeaders().map((h) => h.getElement().textContent);
    // Power columns are alphabetical regardless of the order they appear in a frame.
    expect(headers).toEqual(["Phase", "ENGLAND", "FRANCE"]);
    const rows = supplyTable.findRows().map((row) =>
      row.findAll("td").map((cell) => cell.getElement().textContent),
    );
    expect(rows).toEqual([
      ["1901-SPRING-MOVEMENT", "3", "1"],
      ["1901-FALL-MOVEMENT", "1", "3"],
    ]);

    // Standings use the latest board and rank by centre count, not alphabetically:
    // FRANCE (3) leads ENGLAND (1), the reverse of both the column order and the first frame.
    expect(screen.getByText(/Current standings/)).toBeInTheDocument();
    expect(screen.getByText("FRANCE: 3 · ENGLAND: 1")).toBeInTheDocument();
  });

  it("aggregates degraded events per power into one row each", async () => {
    vi.mocked(getFrames).mockResolvedValue({
      frames: [
        board({ FRANCE: [], GERMANY: [] }),
        frame("DEGRADED_EVENT", { power: "FRANCE", reason: "ILLEGAL_ORDER" }),
        frame("DEGRADED_EVENT", { power: "FRANCE", reason: "ILLEGAL_ORDER" }),
        frame("DEGRADED_EVENT", { power: "GERMANY", reason: "TIMEOUT" }),
        frame("DEGRADED_EVENT", { power: "FRANCE", reason: "MALFORMED_OUTPUT" }),
        // An unknown reason is counted under "Other" rather than silently dropped.
        frame("DEGRADED_EVENT", { power: "GERMANY", reason: "SOMETHING_NEW" }),
        frame("DEGRADED_EVENT", { power: "GERMANY", reason: "PROVIDER_AUTH_FAILED" }),
      ],
      nextCursor: undefined,
    });

    const { container } = renderScoreboard();

    // Cloudscape mirrors heading text into an aria region, so wait on findAllByText.
    await screen.findAllByText(/Rules compliance/);
    const degradedTable = createWrapper(container).findAllTables()[1];
    await vi.waitFor(() => expect(degradedTable.findRows()).toHaveLength(2));
    const rows = degradedTable.findRows().map((row) =>
      row.findAll("td").map((cell) => cell.getElement().textContent),
    );
    // Row order is insertion order, so compare as a set: [power, illegal, malformed, timeouts, other].
    expect(rows).toHaveLength(2);
    expect(rows).toEqual(
      expect.arrayContaining([
        ["FRANCE", "2", "1", "0", "0"],
        ["GERMANY", "0", "0", "1", "2"],
      ]),
    );
  });

  it("loads every page of frames and uses all of them", async () => {
    vi.mocked(getFrames)
      .mockResolvedValueOnce({
        frames: [board({ FRANCE: [] }), frame("DEGRADED_EVENT", { power: "FRANCE", reason: "TIMEOUT" })],
        nextCursor: "c1",
      })
      .mockResolvedValueOnce({
        frames: [frame("DEGRADED_EVENT", { power: "FRANCE", reason: "TIMEOUT" })],
        nextCursor: undefined,
      });

    const { container } = renderScoreboard();

    const degradedTable = createWrapper(container).findAllTables()[1];
    await vi.waitFor(() => expect(degradedTable.findRows()).toHaveLength(1));
    expect(degradedTable.findBodyCell(1, 4)?.getElement().textContent).toBe("2");
    expect(vi.mocked(getFrames).mock.calls).toEqual([
      ["game-1", undefined],
      ["game-1", "c1"],
    ]);
  });

  it("keeps non-power actors and powers with no events out of the compliance table", async () => {
    vi.mocked(getFrames).mockResolvedValue({
      frames: [
        board({ ITALY: [], FRANCE: [] }),
        frame("DEGRADED_EVENT", { power: "ITALY", reason: "UNEXPECTED_ERROR", stage: "ORDERS" }),
        frame("DEGRADED_EVENT", { power: "ITALY", reason: "UNEXPECTED_ERROR", stage: "ORDERS" }),
        frame("DEGRADED_EVENT", { power: "NARRATOR", reason: "AGENT_BUSY", stage: "NARRATION" }),
      ],
      nextCursor: undefined,
    });

    const { container } = renderScoreboard();

    const degradedTable = createWrapper(container).findAllTables()[1];
    await vi.waitFor(() => expect(degradedTable.findRows()).toHaveLength(1));
    const cells = degradedTable.findRows()[0].findAll("td").map((cell) => cell.getElement().textContent);
    expect(cells).toEqual(["ITALY", "0", "0", "0", "2"]);
  });

  it("skips malformed BOARD_STATE frames instead of failing", async () => {
    vi.mocked(getFrames).mockResolvedValue({
      frames: [
        frame("BOARD_STATE", { phase: "1901-SPRING-MOVEMENT" }),
        board({ FRANCE: ["Paris"] }, "1901-FALL-MOVEMENT"),
      ],
      nextCursor: undefined,
    });

    renderScoreboard();

    expect(await screen.findByText("FRANCE: 1")).toBeInTheDocument();
  });

  it("shows an error when the frames cannot be loaded", async () => {
    vi.mocked(getFrames).mockRejectedValue(new Error("Service unavailable"));

    renderScoreboard();

    expect(await screen.findByText("Service unavailable")).toBeInTheDocument();
  });

  it("warns when the frame limit cuts the game short", async () => {
    vi.mocked(getFrames).mockImplementation(async () => ({
      frames: Array.from({ length: 5000 }, () => frame("NEGOTIATION_MESSAGE", {})),
      nextCursor: "more",
    }));

    renderScoreboard();

    expect(await screen.findByText("Frame limit reached")).toBeInTheDocument();
    expect(vi.mocked(getFrames)).toHaveBeenCalledTimes(4);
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
