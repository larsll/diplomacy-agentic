import { act, isValidElement, useEffect, type ComponentProps } from "react";
import { cleanup, render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import createWrapper from "@cloudscape-design/components/test-utils/dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getConfig, getFrames, getGame, type Frame, type GameDetail } from "../api";
import type { BoardPayload } from "../components/replayMapSvg";
import type ScoreStatisticsPanel from "../components/scoreStatisticsPanel";
import { SplitPanelProvider } from "../SplitPanelProvider";
import { useSplitPanel, type SplitPanelContent } from "../splitPanelContext";
import Replay from "./Replay";

vi.mock("../api", async (importOriginal) => ({
  ...await importOriginal<typeof import("../api")>(),
  getConfig: vi.fn(),
  getFrames: vi.fn(),
  getGame: vi.fn(),
}));

vi.mock("../components/ReplayMap", () => ({
  default: ({ board, orders = [] }: { board?: BoardPayload; orders?: unknown[] }) => (
    <div data-testid="map" data-orders={orders.length}>{board?.phase}</div>
  ),
}));

const SPRING = "1901-SPRING-MOVEMENT";
const FALL = "1901-FALL-MOVEMENT";
const BOARD: BoardPayload = {
  phase: SPRING,
  units: [{ power: "FRANCE", type: "ARMY", location: "Paris" }],
  supplyCenters: { FRANCE: ["Paris"] },
};
const GAME: GameDetail = {
  gameId: "live-test",
  status: "RUNNING",
  createdAt: "2026-10-01T00:00:00Z",
  createdBy: "test",
  totalSpendUsd: 0,
  resolvedConfig: {
    map: "standard",
    powers: { FRANCE: { provider: "bedrock", modelId: "test-model", additionalInstructions: null } },
    timing: {
      maxNegotiationRounds: 3,
      maxMessagesPerAgentPerRound: 4,
      orderRetryLimit: 2,
      modelCallTimeoutSeconds: 90,
      maxGameTurns: 10,
    },
    budget: { maxSpendUsd: 5 },
    promptVersion: "v1",
  },
};

function frame(sequence: number, phase: string, type: string, payload: Frame["payload"] = {}): Frame {
  return { sequence: String(sequence), phase, type, payload, timestamp: GAME.createdAt };
}

describe("live replay", () => {
  let container: HTMLElement;
  let panelContent: SplitPanelContent | null;
  let user: ReturnType<typeof userEvent.setup>;

  function PanelProbe() {
    const { panel } = useSplitPanel();
    useEffect(() => { panelContent = panel; }, [panel]);
    return null;
  }

  beforeEach(() => {
    vi.stubGlobal("matchMedia", vi.fn().mockImplementation(() => ({
      matches: false,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })));
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    vi.mocked(getGame).mockResolvedValue(GAME);
    vi.mocked(getConfig).mockResolvedValue({ defaultConfig: GAME.resolvedConfig, modelCatalog: [] });
    panelContent = null;
    user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.resetAllMocks();
  });

  async function renderView(frames: Frame[]) {
    vi.mocked(getFrames).mockResolvedValue({ frames });
    const result = await act(async () =>
      render(
        <MemoryRouter initialEntries={["/games/live-test"]}>
          <SplitPanelProvider>
            <Routes>
              <Route path="/games/:gameId" element={<Replay />} />
            </Routes>
            <PanelProbe />
          </SplitPanelProvider>
        </MemoryRouter>,
      ),
    );
    container = result.container;
  }

  function scoreProps() {
    const body = panelContent?.body;
    if (!isValidElement<ComponentProps<typeof ScoreStatisticsPanel>>(body)) {
      throw new Error("Expected Score and Statistics panel");
    }
    return body.props;
  }

  async function click(text: string) {
    const button = [...container.querySelectorAll("button")]
      .find((element) => element.textContent?.trim() === text);
    expect(button, `Button: ${text}`).toBeDefined();
    await user.click(button!);
  }

  async function poll(frames: Frame[]) {
    vi.mocked(getFrames).mockResolvedValue({ frames });
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
  }

  it("starts loading frames without waiting for the game detail", async () => {
    vi.mocked(getGame).mockReturnValue(new Promise(() => {}));
    await renderView([frame(1, SPRING, "BOARD_STATE", BOARD)]);
    expect(getFrames).toHaveBeenCalledTimes(1);
  });

  it("shows the first page while later pages load, then resumes polling", async () => {
    const board = frame(1, SPRING, "BOARD_STATE", BOARD);
    const diary = frame(2, SPRING, "DIARY_ENTRY", { power: "FRANCE", summary: "Second page diary" });
    let resolveSecond!: (page: { frames: Frame[] }) => void;
    vi.mocked(getFrames)
      .mockResolvedValueOnce({ frames: [board], nextCursor: "next" })
      .mockReturnValueOnce(new Promise((done) => { resolveSecond = done; }));
    await act(async () => {
      render(
        <MemoryRouter initialEntries={["/games/live-test"]}>
          <SplitPanelProvider>
            <Routes>
              <Route path="/games/:gameId" element={<Replay />} />
            </Routes>
          </SplitPanelProvider>
        </MemoryRouter>,
      );
    });

    expect(getFrames).toHaveBeenCalledTimes(2);
    expect(getFrames).toHaveBeenLastCalledWith("live-test", "next");
    expect(document.body.textContent).toContain("Loading frames (1 so far)");

    // No live poll while the initial load is still in flight.
    await act(async () => { await vi.advanceTimersByTimeAsync(12000); });
    expect(getFrames).toHaveBeenCalledTimes(2);

    vi.mocked(getFrames).mockResolvedValue({ frames: [] });
    await act(async () => { resolveSecond({ frames: [diary] }); });
    expect(document.body.textContent).not.toContain("Loading frames");
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    expect(getFrames).toHaveBeenCalledTimes(3);
  });

  it("waits for a slow poll before requesting more frames", async () => {
    const board = frame(1, SPRING, "BOARD_STATE", BOARD);
    const diary = frame(2, SPRING, "DIARY_ENTRY", {
      power: "FRANCE", summary: "A single diary entry",
    });
    await renderView([board]);
    let resolve!: (page: { frames: Frame[] }) => void;
    const pending = new Promise<{ frames: Frame[] }>((done) => { resolve = done; });
    vi.mocked(getFrames).mockReturnValueOnce(pending);

    await act(async () => { await vi.advanceTimersByTimeAsync(12000); });
    expect(getFrames).toHaveBeenCalledTimes(2);
    await act(async () => { resolve({ frames: [diary] }); });
    expect(container.textContent?.match(/A single diary entry/g)).toHaveLength(1);

    await poll([]);
    expect(getFrames).toHaveBeenCalledTimes(3);
    expect(scoreProps().cumulativeFrames).toEqual([board, diary]);
  });

  it("merges repeated frame IDs once without discarding distinct diary entries", async () => {
    const board = frame(1, SPRING, "BOARD_STATE", BOARD);
    const diary = frame(2, SPRING, "DIARY_ENTRY", {
      power: "FRANCE", summary: "Repeated diary text",
    });
    const nextDiary = frame(3, SPRING, "DIARY_ENTRY", diary.payload);
    await renderView([board, diary]);
    await poll([diary, nextDiary]);
    await poll([diary, nextDiary]);

    expect(container.textContent?.match(/Repeated diary text/g)).toHaveLength(2);
    expect(scoreProps().phaseFrames).toEqual([board, diary, nextDiary]);
    expect(scoreProps().cumulativeFrames).toEqual([board, diary, nextDiary]);
  });

  it("ignores a pending response after live updates are paused", async () => {
    const board = frame(1, SPRING, "BOARD_STATE", BOARD);
    await renderView([board]);
    let resolve!: (page: { frames: Frame[] }) => void;
    const pending = new Promise<{ frames: Frame[] }>((done) => { resolve = done; });
    vi.mocked(getFrames).mockReturnValueOnce(pending);
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    await click("Pause live updates");
    await act(async () => {
      resolve({ frames: [frame(2, FALL, "DIARY_ENTRY", {
        power: "FRANCE", summary: "Stale diary response",
      })] });
    });

    expect(container.textContent).not.toContain("Stale diary response");
    expect(scoreProps().cumulativeFrames).toEqual([board]);
  });

  it("shows polling failures and resumes polling after an error", async () => {
    await renderView([frame(1, SPRING, "BOARD_STATE", BOARD)]);
    vi.mocked(getFrames).mockRejectedValueOnce(new Error("Frames request failed"));
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    expect(container.textContent).toContain("Frames request failed");

    await poll([frame(2, SPRING, "DIARY_ENTRY", {
      power: "FRANCE", summary: "Diary after recovery",
    })]);
    expect(container.textContent).not.toContain("Frames request failed");
    expect(container.textContent?.match(/Diary after recovery/g)).toHaveLength(1);
  });

  it("puts a full-width map and activity in separate cards that stack on narrow screens", async () => {
    await renderView([frame(1, SPRING, "BOARD_STATE", BOARD)]);
    const wrapper = createWrapper(container);
    const cards = wrapper.findAllContainers();
    expect(cards.map((card) => card.findHeader()?.getElement().textContent))
      .toEqual([
        expect.stringContaining("1901 Spring"),
        "Current board",
        "Activity",
      ]);
    const grid = wrapper.findGrid()!;
    // jsdom has no width, so the grid renders its narrowest (stacked) layout.
    expect(grid.findColumn(1)!.getElement().parentElement?.className).toContain("colspan-12");
    expect(grid.findColumn(2)!.getElement().parentElement?.className).toContain("colspan-12");
    const map = cards[1].findContent().getElement().querySelector('[data-testid="map"]');
    expect(map).not.toBeNull();
    expect(cards[2].findContent().getElement().textContent).toContain("No frames.");
    for (let element = map?.parentElement; element && element !== container; element = element.parentElement) {
      expect(element.style.maxWidth).toBe("");
    }
  });

  it("shows narration once, only in the selected phase's Narrator tab", async () => {
    await renderView([
      frame(1, SPRING, "NARRATION", { overview: "Spring briefing" }),
      frame(2, FALL, "NARRATION", { overview: "Fall briefing" }),
    ]);
    const tabs = createWrapper(container).findTabs()!;
    expect(tabs.findTabLinkById("narrator")?.getElement().textContent).toBe("Narrator");
    expect(container.textContent?.match(/Fall briefing/g)).toHaveLength(1);
    expect(container.textContent).not.toContain("Spring briefing");
    await click("1901 Spring — Movement");
    expect(container.textContent?.match(/Spring briefing/g)).toHaveLength(1);
    expect(container.textContent).not.toContain("Fall briefing");
  });

  it("keeps narrator failures visible in the phase tab without an extra briefing", async () => {
    await renderView([frame(1, SPRING, "DEGRADED_EVENT", {
      stage: "NARRATION", reason: "TIMEOUT", fallback: "NONE",
    })]);
    expect(createWrapper(container).findTabs()!.findTabLinkById("narrator")).not.toBeNull();
    expect(container.textContent?.match(/degraded \(TIMEOUT:/g)).toHaveLength(1);
    expect(container.textContent).not.toContain("no briefing is available");
  });

  it("shows a negotiation failure that has no round next to round-tagged messages", async () => {
    await renderView([
      frame(1, SPRING, "MESSAGE", { from: "FRANCE", to: "ITALY", body: "Hello", round: 1 }),
      frame(2, SPRING, "DEGRADED_EVENT", {
        stage: "NEGOTIATION", power: "ENGLAND", reason: "MALFORMED_OUTPUT", fallback: "SKIP",
      }),
    ]);
    expect(container.textContent).toContain("Round 1");
    expect(container.textContent?.match(/degraded \(MALFORMED_OUTPUT:/g)).toHaveLength(1);
  });

  it("bounds historical score and statistics to the expanded phase and follows live again", async () => {
    const spring = [
      frame(1, SPRING, "BOARD_STATE", BOARD),
      frame(2, SPRING, "ORDER_SUBMITTED", { power: "FRANCE", orders: [] }),
    ];
    const fallBoard = { ...BOARD, phase: FALL, supplyCenters: { FRANCE: ["Paris", "Belgium"] } };
    const fall = [
      frame(3, FALL, "BOARD_STATE", fallBoard),
      frame(4, FALL, "NARRATION", { overview: "Fall briefing" }),
    ];
    await renderView([...spring, ...fall]);
    expect(scoreProps()).toMatchObject({
      selectedPhase: FALL, board: fallBoard, phaseFrames: fall, cumulativeFrames: [...spring, ...fall],
    });

    await click("1901 Spring — Movement");
    expect(scoreProps()).toMatchObject({
      selectedPhase: SPRING, board: BOARD, phaseFrames: spring, cumulativeFrames: spring,
    });
    expect(container.querySelector('[data-testid="map"]')?.textContent).toBe(SPRING);

    const winter = frame(5, "1901-WINTER-ADJUSTMENT", "NARRATION", { overview: "Winter briefing" });
    await poll([winter]);
    expect(scoreProps().selectedPhase).toBe(SPRING);
    expect(scoreProps().cumulativeFrames).toEqual(spring);

    await click("Follow live");
    expect(scoreProps()).toMatchObject({
      selectedPhase: winter.phase,
      board: fallBoard,
      phaseFrames: [winter],
      cumulativeFrames: [...spring, ...fall, winter],
    });
    const usage = frame(6, winter.phase, "NEGOTIATION_READY", { power: "FRANCE" });
    await poll([usage]);
    expect(scoreProps().phaseFrames).toEqual([winter, usage]);
    expect(scoreProps().cumulativeFrames).toEqual([...spring, ...fall, winter, usage]);
    await click("Pause live updates");
    expect(scoreProps().selectedPhase).toBe(winter.phase);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("draws the selected phase's board and order arrows on the map", async () => {
    const move = { type: "MOVE", location: "Paris", destination: "Burgundy" };
    await renderView([
      frame(1, SPRING, "BOARD_STATE", BOARD),
      frame(2, SPRING, "ORDER_SUBMITTED", { power: "FRANCE", orders: [move] }),
      frame(3, FALL, "BOARD_STATE", { ...BOARD, phase: FALL }),
      frame(4, FALL, "ORDER_SUBMITTED", { power: "FRANCE", orders: [move, { type: "HOLD", location: "Paris" }] }),
    ]);
    const map = () => container.querySelector('[data-testid="map"]');
    expect(map()?.textContent).toBe(FALL);
    expect(map()?.getAttribute("data-orders")).toBe("2");

    await click("1901 Spring — Movement");
    expect(map()?.textContent).toBe(SPRING);
    expect(map()?.getAttribute("data-orders")).toBe("1");
  });

  it("does not use future boards for a historical phase with no available board", async () => {
    await renderView([
      frame(1, SPRING, "NARRATION", { overview: "Opening briefing" }),
      frame(2, FALL, "BOARD_STATE", { ...BOARD, phase: FALL }),
    ]);
    expect(scoreProps().selectedPhase).toBe(FALL);
    await click("1901 Spring — Movement");
    expect(panelContent).toBeNull();
    await click("Follow live");
    expect(scoreProps().selectedPhase).toBe(FALL);
  });

  it("advances rendered current and completed steps as live frames arrive", async () => {
    await renderView([
      frame(1, SPRING, "BOARD_STATE", BOARD),
      frame(2, SPRING, "MESSAGE", { from: "FRANCE", to: "ENGLAND", body: "Hello" }),
    ]);
    function expectSteps(current: string, statuses: string[]) {
      const steps = createWrapper(container).findSteps()!;
      expect(steps.getElement().querySelector('[aria-current="step"]')?.textContent).toBe(current);
      expect(steps.findItems().map((item) =>
        item.getElement().querySelector('[role="img"]')?.getAttribute("aria-label"),
      )).toEqual(statuses);
    }
    expectSteps("Negotiate", ["current", "pending", "pending"]);
    await poll([frame(3, SPRING, "ORDER_SUBMITTED", { power: "FRANCE", orders: [] })]);
    expectSteps("Orders", ["completed", "current", "pending"]);
    await poll([frame(4, "1901-SPRING-RETREAT", "BOARD_STATE", BOARD)]);
    expectSteps("Retreats", ["completed", "completed", "current"]);
    await poll([frame(5, "1901-WINTER-ADJUSTMENT", "BOARD_STATE", BOARD)]);
    expectSteps("Adjustments", ["current"]);
    await poll([frame(6, "1902-SPRING-MOVEMENT", "NARRATION", { overview: "New year" })]);
    expectSteps("Negotiate", ["current", "pending", "pending"]);
  });

  it("renders explicit waiting states before any frames arrive", async () => {
    await renderView([]);
    expect(container.textContent).toContain("Waiting for the first phase to begin.");
    expect(container.textContent).toContain("No board yet.");
    expect(container.textContent).toContain("No frames yet.");
    expect(panelContent).toBeNull();
  });
});
