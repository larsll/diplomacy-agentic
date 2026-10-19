import { act, isValidElement, useEffect, type ComponentProps } from "react";
import { createRoot, type Root } from "react-dom/client";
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
  default: ({ board }: { board?: BoardPayload }) => (
    <div data-testid="map">{board?.phase}</div>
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
    powers: { FRANCE: { provider: "bedrock", modelId: "test-model", promptOverride: null } },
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
  let host: HTMLDivElement;
  let root: Root;
  let panelContent: SplitPanelContent | null;

  function PanelProbe() {
    const { panel } = useSplitPanel();
    useEffect(() => { panelContent = panel; }, [panel]);
    return null;
  }

  beforeEach(() => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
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
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.resetAllMocks();
  });

  async function render(frames: Frame[]) {
    vi.mocked(getFrames).mockResolvedValue({ frames });
    await act(async () => {
      root.render(
        <MemoryRouter initialEntries={["/games/live-test"]}>
          <SplitPanelProvider>
            <Routes>
              <Route path="/games/:gameId" element={<Replay />} />
            </Routes>
            <PanelProbe />
          </SplitPanelProvider>
        </MemoryRouter>,
      );
    });
  }

  function scoreProps() {
    const body = panelContent?.body;
    if (!isValidElement<ComponentProps<typeof ScoreStatisticsPanel>>(body)) {
      throw new Error("Expected Score and Statistics panel");
    }
    return body.props;
  }

  async function click(text: string) {
    const button = [...host.querySelectorAll("button")]
      .find((element) => element.textContent?.trim() === text);
    expect(button, `Button: ${text}`).toBeDefined();
    await act(async () => button!.click());
  }

  async function poll(frames: Frame[]) {
    vi.mocked(getFrames).mockResolvedValue({ frames });
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
  }

  it("waits for a slow poll before requesting more frames", async () => {
    const board = frame(1, SPRING, "BOARD_STATE", BOARD);
    const diary = frame(2, SPRING, "DIARY_ENTRY", {
      power: "FRANCE", summary: "A single diary entry",
    });
    await render([board]);
    let resolve!: (page: { frames: Frame[] }) => void;
    const pending = new Promise<{ frames: Frame[] }>((done) => { resolve = done; });
    vi.mocked(getFrames).mockReturnValueOnce(pending);

    await act(async () => { await vi.advanceTimersByTimeAsync(12000); });
    expect(getFrames).toHaveBeenCalledTimes(2);
    await act(async () => { resolve({ frames: [diary] }); });
    expect(host.textContent?.match(/A single diary entry/g)).toHaveLength(1);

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
    await render([board, diary]);
    await poll([diary, nextDiary]);
    await poll([diary, nextDiary]);

    expect(host.textContent?.match(/Repeated diary text/g)).toHaveLength(2);
    expect(scoreProps().phaseFrames).toEqual([board, diary, nextDiary]);
    expect(scoreProps().cumulativeFrames).toEqual([board, diary, nextDiary]);
  });

  it("ignores a pending response after live updates are paused", async () => {
    const board = frame(1, SPRING, "BOARD_STATE", BOARD);
    await render([board]);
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

    expect(host.textContent).not.toContain("Stale diary response");
    expect(scoreProps().cumulativeFrames).toEqual([board]);
  });

  it("shows polling failures and resumes polling after an error", async () => {
    await render([frame(1, SPRING, "BOARD_STATE", BOARD)]);
    vi.mocked(getFrames).mockRejectedValueOnce(new Error("Frames request failed"));
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    expect(host.textContent).toContain("Frames request failed");

    await poll([frame(2, SPRING, "DIARY_ENTRY", {
      power: "FRANCE", summary: "Diary after recovery",
    })]);
    expect(host.textContent).not.toContain("Frames request failed");
    expect(host.textContent?.match(/Diary after recovery/g)).toHaveLength(1);
  });

  it("puts a full-width map and activity in separate 4 + 8 cards", async () => {
    await render([frame(1, SPRING, "BOARD_STATE", BOARD)]);
    const wrapper = createWrapper(host);
    const cards = wrapper.findAllContainers();
    expect(cards.map((card) => card.findHeader()?.getElement().textContent))
      .toEqual([
        expect.stringContaining("1901 Spring"),
        "Current board",
        "Activity",
      ]);
    const grid = wrapper.findGrid()!;
    expect(grid.findColumn(1)!.getElement().parentElement?.className).toContain("colspan-4");
    expect(grid.findColumn(2)!.getElement().parentElement?.className).toContain("colspan-8");
    const map = cards[1].findContent().getElement().querySelector('[data-testid="map"]');
    expect(map).not.toBeNull();
    expect(cards[2].findContent().getElement().textContent).toContain("No frames.");
    for (let element = map?.parentElement; element && element !== host; element = element.parentElement) {
      expect(element.style.maxWidth).toBe("");
    }
  });

  it("shows narration once, only in the selected phase's Narrator tab", async () => {
    await render([
      frame(1, SPRING, "NARRATION", { overview: "Spring briefing" }),
      frame(2, FALL, "NARRATION", { overview: "Fall briefing" }),
    ]);
    const tabs = createWrapper(host).findTabs()!;
    expect(tabs.findTabLinkById("narrator")?.getElement().textContent).toBe("Narrator");
    expect(host.textContent?.match(/Fall briefing/g)).toHaveLength(1);
    expect(host.textContent).not.toContain("Spring briefing");
    await click("1901 Spring — Orders");
    expect(host.textContent?.match(/Spring briefing/g)).toHaveLength(1);
    expect(host.textContent).not.toContain("Fall briefing");
  });

  it("keeps narrator failures visible in the phase tab without an extra briefing", async () => {
    await render([frame(1, SPRING, "DEGRADED_EVENT", {
      stage: "NARRATION", reason: "TIMEOUT", fallback: "NONE",
    })]);
    expect(createWrapper(host).findTabs()!.findTabLinkById("narrator")).not.toBeNull();
    expect(host.textContent?.match(/degraded \(TIMEOUT\)/g)).toHaveLength(1);
    expect(host.textContent).not.toContain("no briefing is available");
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
    await render([...spring, ...fall]);
    expect(scoreProps()).toMatchObject({
      selectedPhase: FALL, board: fallBoard, phaseFrames: fall, cumulativeFrames: [...spring, ...fall],
    });

    await click("1901 Spring — Orders");
    expect(scoreProps()).toMatchObject({
      selectedPhase: SPRING, board: BOARD, phaseFrames: spring, cumulativeFrames: spring,
    });
    expect(host.querySelector('[data-testid="map"]')?.textContent).toBe(FALL);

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

  it("does not use future boards for a historical phase with no available board", async () => {
    await render([
      frame(1, SPRING, "NARRATION", { overview: "Opening briefing" }),
      frame(2, FALL, "BOARD_STATE", { ...BOARD, phase: FALL }),
    ]);
    expect(scoreProps().selectedPhase).toBe(FALL);
    await click("1901 Spring — Orders");
    expect(panelContent).toBeNull();
    await click("Follow live");
    expect(scoreProps().selectedPhase).toBe(FALL);
  });

  it("advances rendered current and completed steps as live frames arrive", async () => {
    await render([
      frame(1, SPRING, "BOARD_STATE", BOARD),
      frame(2, SPRING, "MESSAGE", { from: "FRANCE", to: "ENGLAND", body: "Hello" }),
    ]);
    function expectSteps(current: string, statuses: string[]) {
      const steps = createWrapper(host).findSteps()!;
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
    await render([]);
    expect(host.textContent).toContain("Waiting for the first phase to begin.");
    expect(host.textContent).toContain("No board yet.");
    expect(host.textContent).toContain("No frames yet.");
    expect(panelContent).toBeNull();
  });
});
