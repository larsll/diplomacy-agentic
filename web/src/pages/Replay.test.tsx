import { isValidElement, useEffect, type ComponentProps } from "react";
import { act, cleanup, render } from "@testing-library/react";
import createWrapper from "@cloudscape-design/components/test-utils/dom";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  abortGame,
  frameCursorAfter,
  getConfig,
  getFrames,
  getGame,
  type Frame,
  type GameDetail,
} from "../api";
import { getUserRole } from "../auth";
import * as frameLoader from "../frameLoader";
import type { BoardPayload } from "../components/replayMapSvg";
import type ScoreStatisticsPanel from "../components/scoreStatisticsPanel";
import { summarizeOrderStatistics } from "../replayStatistics";
import { SplitPanelProvider } from "../SplitPanelProvider";
import { useSplitPanel, type SplitPanelContent } from "../splitPanelContext";
import Replay from "./Replay";

vi.mock("../api", async (importOriginal) => ({
  ...await importOriginal<typeof import("../api")>(),
  abortGame: vi.fn(),
  getConfig: vi.fn(),
  getFrames: vi.fn(),
  getGame: vi.fn(),
}));

vi.mock("../frameLoader", async (importOriginal) => ({
  ...await importOriginal<typeof import("../frameLoader")>(),
  loadFrames: vi.fn(),
}));

vi.mock("../auth", async (importOriginal) => ({
  ...await importOriginal<typeof import("../auth")>(),
  getUserRole: vi.fn(() => "creator"),
}));

vi.mock("../components/ReplayMap", () => ({
  default: ({ board, orders = [] }: { board?: BoardPayload; orders?: unknown[] }) => (
    <div data-testid="map" data-orders={orders.length}>{board?.phase}</div>
  ),
}));

function frame(type: string, phase: string, payload: unknown): Frame {
  return {
    sequence: "1",
    timestamp: "2026-09-23T00:00:00Z",
    type,
    phase,
    payload: payload as Record<string, unknown>,
  };
}

describe("summarizeOrderStatistics", () => {
  it("reports movement resolutions and excludes adjustment orders", () => {
    const statistics = summarizeOrderStatistics(
      [
        frame("RESOLUTION", "1901-SPRING-MOVEMENT", [
          { power: "FRANCE", type: "MOVE", result: "succeeded", classification: "OFFENSIVE", complexity: "LOW" },
          { power: "FRANCE", type: "HOLD", result: "held", classification: "DEFENSIVE", complexity: "LOW" },
          { power: "FRANCE", type: "MOVE", result: "bounced, holds at Belgium", classification: "OFFENSIVE", complexity: "MEDIUM" },
          { power: "FRANCE", type: "SUPPORT", result: "support cut", classification: "OFFENSIVE", complexity: "HIGH" },
          { power: "FRANCE", type: "BUILD", result: "succeeded", classification: "UNKNOWN", complexity: "LOW" },
        ]),
        frame("DEGRADED_EVENT", "1901-SPRING-MOVEMENT", {
          power: "FRANCE",
          stage: "ORDERS",
          rejected: [
            { order: { type: "MOVE", location: "Paris" } },
            { order: { type: "BUILD", location: "Paris" } },
          ],
        }),
        frame("DEGRADED_EVENT", "1901-WINTER-ADJUSTMENT", {
          power: "FRANCE",
          stage: "BUILDS",
          rejected: [{ order: { type: "BUILD", location: "Paris" } }],
        }),
        // Diary, negotiation and narration failures are not order failures.
        frame("DEGRADED_EVENT", "1901-SPRING-MOVEMENT", { power: "FRANCE", stage: "DIARY" }),
        frame("DEGRADED_EVENT", "1901-SPRING-MOVEMENT", { power: "FRANCE", stage: "NEGOTIATION" }),
        frame("DEGRADED_EVENT", "1901-SPRING-MOVEMENT", { power: "FRANCE" }),
      ],
      ["FRANCE"],
    );

    expect(statistics).toEqual([
      expect.objectContaining({
        power: "FRANCE",
        offensive: 3,
        defensive: 1,
        unknown: 0,
        lowComplexity: 2,
        mediumComplexity: 1,
        highComplexity: 1,
        moved: 1,
        held: 1,
        bounced: 1,
        supportCut: 1,
        invalid: 1,
        degraded: 2,
      }),
    ]);
  });

  it("classifies every remaining result and tolerates malformed entries", () => {
    const outcome = (power: unknown, result: string, extra: Record<string, unknown> = {}) => ({
      power,
      type: "MOVE",
      result,
      classification: "OFFENSIVE",
      complexity: "LOW",
      ...extra,
    });
    const statistics = summarizeOrderStatistics(
      [
        frame("RESOLUTION", "1901-SPRING-MOVEMENT", [
          outcome("FRANCE", "dislodged by an attack from Munich"),
          outcome("FRANCE", "support given", { classification: "DEFENSIVE" }),
          outcome("FRANCE", "convoy succeeded", { classification: "UNKNOWN", complexity: "MEDIUM" }),
          outcome("FRANCE", "convoy disrupted"),
          outcome("FRANCE", "something unexpected"),
          outcome("FRANCE", undefined as unknown as string),
          // Entries that are not objects or that name no power are ignored.
          null,
          "FRANCE",
          outcome(undefined, "succeeded"),
          // A power that is not in the game's list still gets its own row.
          outcome("GERMANY", "succeeded"),
        ]),
        // A non-array resolution payload is ignored.
        frame("RESOLUTION", "1901-FALL-MOVEMENT", { power: "FRANCE", result: "succeeded" }),
        frame("DEGRADED_EVENT", "1901-FALL-RETREATS", { power: "FRANCE", stage: "RETREATS" }),
        frame("DEGRADED_EVENT", "1901-FALL-MOVEMENT", { power: undefined, stage: "ORDERS" }),
        // A non-power actor never gets a row, even on an order stage.
        frame("DEGRADED_EVENT", "1901-FALL-MOVEMENT", { power: "NARRATOR", stage: "ORDERS" }),
      ],
      ["ITALY", "FRANCE"],
    );

    expect(statistics.map((row) => row.power)).toEqual(["FRANCE", "GERMANY", "ITALY"]);
    expect(statistics[0]).toEqual({
      power: "FRANCE",
      offensive: 4,
      defensive: 1,
      unknown: 1,
      lowComplexity: 5,
      mediumComplexity: 1,
      highComplexity: 0,
      moved: 0,
      held: 0,
      bounced: 0,
      dislodged: 1,
      supportGiven: 1,
      supportCut: 0,
      convoySucceeded: 1,
      convoyDisrupted: 1,
      other: 2,
      invalid: 0,
      // Only order-stage degrades (ORDERS, RETREATS, BUILDS) count.
      degraded: 1,
    });
    expect(statistics[1]).toMatchObject({ power: "GERMANY", moved: 1, offensive: 1 });
    expect(statistics[2]).toMatchObject({ power: "ITALY", offensive: 0, moved: 0 });
  });
});

const SPRING = "1901-SPRING-MOVEMENT";
const FALL = "1901-FALL-MOVEMENT";
const GAME: GameDetail = {
  gameId: "game-1",
  status: "COMPLETED",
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

function board(phase: string): BoardPayload {
  return {
    phase,
    units: [{ power: "FRANCE", type: "ARMY", location: "Paris" }],
    supplyCenters: { FRANCE: ["Paris"] },
  };
}

function seq(sequence: number, phase: string, type: string, payload: unknown = {}): Frame {
  return { ...frame(type, phase, payload), sequence: String(sequence).padStart(8, "0") };
}

const realLoadFrames = (await vi.importActual<typeof import("../frameLoader")>("../frameLoader")).loadFrames;

describe("Replay page", () => {
  let panelContent: SplitPanelContent | null;
  let container: HTMLElement;
  let user: ReturnType<typeof userEvent.setup>;

  function PanelProbe() {
    const { panel } = useSplitPanel();
    useEffect(() => { panelContent = panel; }, [panel]);
    return null;
  }

  // Shell renders the turn list published by the page into the left navigation.
  function NavigationProbe() {
    const { navigationContent } = useSplitPanel();
    return <nav>{navigationContent?.header}{navigationContent?.body}</nav>;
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
    vi.mocked(getUserRole).mockReturnValue("creator");
    // Everything but the truncation test uses the real pager, driven through the mocked API.
    vi.mocked(frameLoader.loadFrames).mockImplementation(realLoadFrames);
    panelContent = null;
    user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.resetAllMocks();
  });

  async function renderPage() {
    const result = await act(async () =>
      render(
        <MemoryRouter initialEntries={["/games/game-1"]}>
          <SplitPanelProvider>
            <Routes>
              <Route path="/games/:gameId" element={<Replay />} />
            </Routes>
            <PanelProbe />
            <NavigationProbe />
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

  const mapText = () => container.querySelector('[data-testid="map"]')?.textContent;
  const heading = () => container.querySelector("h1")?.textContent ?? "";
  const button = (name: string) =>
    [...container.querySelectorAll("button")].find(
      (element) => (element.textContent?.trim() || element.getAttribute("aria-label")) === name,
    );

  async function advance(ms: number) {
    await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
  }

  describe("finished game", () => {
    const FRAMES = [
      seq(1, SPRING, "BOARD_STATE", board(SPRING)),
      seq(2, FALL, "BOARD_STATE", board(FALL)),
    ];

    beforeEach(() => {
      vi.mocked(getFrames).mockResolvedValue({ frames: FRAMES });
    });

    it("keeps thinking levels in the configuration modal, not the main screen", async () => {
      vi.mocked(getGame).mockResolvedValue({
        ...GAME,
        resolvedConfig: {
          ...GAME.resolvedConfig,
          powers: {
            FRANCE: { ...GAME.resolvedConfig.powers.FRANCE, reasoningLevel: "high" },
          },
        },
      });
      await renderPage();
      expect(container).not.toHaveTextContent("FRANCE: high");
      await user.click(button("Game configuration")!);
      expect(document.body).toHaveTextContent("Thinking: high");
    });

    it("opens on the last turn and lets the viewer step back to an earlier board", async () => {
      await renderPage();

      expect(heading()).toContain(`Game game-1 — ${FALL}`);
      expect(heading()).toContain("COMPLETED");
      expect(mapText()).toBe(FALL);
      expect(scoreProps().selectedPhase).toBe(FALL);
      expect(scoreProps().cumulativeFrames).toEqual(FRAMES);

      await user.click(button("Previous turn")!);

      expect(heading()).toContain(`Game game-1 — ${SPRING}`);
      expect(mapText()).toBe(SPRING);
      expect(scoreProps().selectedPhase).toBe(SPRING);
      // Statistics are bounded to the selected turn, not the whole game.
      expect(scoreProps().cumulativeFrames).toEqual([FRAMES[0]]);
    });

    it("steps through detail tabs across phases", async () => {
      vi.mocked(getFrames).mockResolvedValue({
        frames: [
          seq(1, SPRING, "NARRATION", { overview: "Spring briefing" }),
          seq(2, SPRING, "BOARD_STATE", board(SPRING)),
          seq(3, FALL, "NARRATION", { overview: "Fall briefing" }),
          seq(4, FALL, "BOARD_STATE", board(FALL)),
        ],
      });
      await renderPage();
      expect(heading()).toContain(FALL);
      expect(button("Next tab")!.hasAttribute("disabled")).toBe(true);

      await user.click(button("Previous tab")!);
      expect(heading()).toContain(SPRING);
      expect(button("Previous tab")!.hasAttribute("disabled")).toBe(true);

      await user.click(button("Next tab")!);
      expect(heading()).toContain(FALL);
    });

    it("steps with the arrow keys, except while a control owns them", async () => {
      vi.mocked(getFrames).mockResolvedValue({
        frames: [
          seq(1, SPRING, "NARRATION", { overview: "Spring briefing" }),
          seq(2, SPRING, "BOARD_STATE", board(SPRING)),
          seq(3, FALL, "NARRATION", { overview: "Fall briefing" }),
          seq(4, FALL, "BOARD_STATE", board(FALL)),
        ],
      });
      await renderPage();
      expect(heading()).toContain(FALL);

      await user.keyboard("{ArrowUp}");
      expect(heading()).toContain(SPRING);
      await user.keyboard("{ArrowDown}");
      expect(heading()).toContain(FALL);
      await user.keyboard("{ArrowLeft}");
      expect(heading()).toContain(SPRING);
      await user.keyboard("{ArrowRight}");
      expect(heading()).toContain(FALL);

      const input = document.createElement("input");
      document.body.appendChild(input);
      input.focus();
      await user.keyboard("{ArrowUp}");
      input.remove();
      expect(heading()).toContain(FALL);
    });

    it("lets the viewer collapse and reopen the map", async () => {
      await renderPage();
      const section = createWrapper(container).findExpandableSection()!;
      expect(section.getElement().textContent).toContain("Map");
      expect(section.findExpandedContent()).not.toBeNull();

      await user.click(section.findHeader().getElement());
      expect(section.findExpandedContent()).toBeNull();

      await user.click(section.findHeader().getElement());
      expect(section.findExpandedContent()).not.toBeNull();
    });

    it("does not poll and offers no abort for a finished game", async () => {
      await renderPage();
      await advance(20000);

      expect(getFrames).toHaveBeenCalledTimes(1);
      expect(getGame).toHaveBeenCalledTimes(1);
      expect(button("Abort game")).toBeUndefined();
    });

    it("loads every page before it settles on the last turn", async () => {
      vi.mocked(getFrames)
        .mockResolvedValueOnce({ frames: [FRAMES[0]], nextCursor: "c1" })
        .mockResolvedValueOnce({ frames: [FRAMES[1]], nextCursor: undefined });

      await renderPage();

      expect(vi.mocked(getFrames).mock.calls).toEqual([
        ["game-1", undefined],
        ["game-1", "c1"],
      ]);
      expect(heading()).toContain(FALL);
      expect(scoreProps().cumulativeFrames).toEqual(FRAMES);
      expect(container.textContent).not.toContain("Loading frames");
    });

    it("keeps the pages that loaded and shows the error when a later page fails", async () => {
      vi.mocked(getFrames)
        .mockResolvedValueOnce({ frames: [FRAMES[0]], nextCursor: "c1" })
        .mockRejectedValueOnce(new Error("Frames unavailable"));

      await renderPage();

      expect(container.textContent).toContain("Frames unavailable");
      expect(mapText()).toBe(SPRING);
      expect(container.textContent).not.toContain("Loading frames");
    });

    it("shows the error instead of the page when the game cannot be loaded", async () => {
      vi.mocked(getGame).mockRejectedValue(new Error("Game not found"));

      await renderPage();

      expect(container.textContent).toContain("Game not found");
      expect(heading()).toBe("");
    });

    it("hides the abort button from viewers while the game is running", async () => {
      vi.mocked(getGame).mockResolvedValue({ ...GAME, status: "RUNNING" });
      vi.mocked(getUserRole).mockReturnValue("viewer");

      await renderPage();

      expect(heading()).toContain("RUNNING");
      expect(button("Abort game")).toBeUndefined();
      expect(button("Game configuration")).toBeDefined();
    });
  });

  describe("running game", () => {
    const FIRST = seq(1, SPRING, "BOARD_STATE", board(SPRING));

    beforeEach(() => {
      vi.mocked(getGame).mockResolvedValue({ ...GAME, status: "RUNNING" });
      vi.mocked(getFrames).mockResolvedValue({ frames: [FIRST] });
    });

    it("polls from the cursor after the last loaded frame", async () => {
      await renderPage();
      vi.mocked(getFrames).mockResolvedValue({ frames: [] });

      await advance(4000);

      expect(getFrames).toHaveBeenLastCalledWith("game-1", frameCursorAfter("game-1", FIRST.sequence));
    });

    it("switches to the finished-game view and stops polling when the game completes", async () => {
      await renderPage();
      expect(button("Abort game")).toBeDefined();
      expect(container.querySelector("nav")?.textContent).not.toContain("Turns");

      const last = seq(2, FALL, "BOARD_STATE", board(FALL));
      vi.mocked(getFrames).mockResolvedValue({ frames: [last] });
      vi.mocked(getGame).mockResolvedValue({ ...GAME, status: "COMPLETED" });
      await advance(4000);

      expect(heading()).toContain("COMPLETED");
      expect(container.querySelector("nav")?.textContent).toContain("Turns");
      expect(button("Abort game")).toBeUndefined();
      expect(mapText()).toBe(FALL);

      const calls = vi.mocked(getFrames).mock.calls.length;
      await advance(20000);
      expect(getFrames).toHaveBeenCalledTimes(calls);
    });

    it("aborts the game, then shows the server's final status and frames", async () => {
      vi.mocked(abortGame).mockResolvedValue({ gameId: "game-1", status: "ABORTED" });
      await renderPage();
      // The abort frame carries the placeholder phase "N/A", not a game phase.
      const aborted = seq(2, "N/A", "ABORTED");
      vi.mocked(getGame).mockResolvedValue({ ...GAME, status: "ABORTED" });
      vi.mocked(getFrames).mockResolvedValue({ frames: [aborted] });

      await user.click(button("Abort game")!);

      expect(abortGame).toHaveBeenCalledWith("game-1");
      expect(getFrames).toHaveBeenLastCalledWith("game-1", frameCursorAfter("game-1", FIRST.sequence));
      expect(heading()).toContain("ABORTED");
      expect(button("Abort game")).toBeUndefined();
      // The abort frame joins the last real turn, so the board is still shown.
      expect(heading()).toContain(SPRING);
      expect(heading()).not.toContain("N/A");
      expect(mapText()).toBe(SPRING);
      expect(scoreProps().selectedPhase).toBe(SPRING);
    });

    it("shows the error and keeps the game running when the abort fails", async () => {
      vi.mocked(abortGame).mockRejectedValue(new Error("Forbidden"));
      await renderPage();
      vi.mocked(getFrames).mockResolvedValue({ frames: [] });

      await user.click(button("Abort game")!);

      expect(container.textContent).toContain("Forbidden");
      expect(heading()).toContain("RUNNING");
      expect(button("Abort game")).toBeDefined();
    });

    it("picks up the real status when the abort loses a race with the game ending", async () => {
      vi.mocked(abortGame).mockRejectedValue(new Error("Game is not running"));
      await renderPage();
      vi.mocked(getGame).mockResolvedValue({ ...GAME, status: "COMPLETED" });
      vi.mocked(getFrames).mockResolvedValue({ frames: [seq(2, FALL, "BOARD_STATE", board(FALL))] });

      await user.click(button("Abort game")!);

      expect(container.textContent).toContain("Game is not running");
      expect(heading()).toContain("COMPLETED");
      expect(mapText()).toBe(FALL);
    });

    it("drains every page written since the last poll before it reports the game finished", async () => {
      await renderPage();
      const second = seq(2, FALL, "BOARD_STATE", board(FALL));
      const third = seq(3, FALL, "GAME_END");
      vi.mocked(getGame).mockResolvedValue({ ...GAME, status: "COMPLETED" });
      vi.mocked(getFrames)
        .mockResolvedValueOnce({ frames: [second], nextCursor: "more" })
        .mockResolvedValueOnce({ frames: [third] });

      await advance(4000);

      expect(vi.mocked(getFrames).mock.calls.slice(-2)).toEqual([
        ["game-1", frameCursorAfter("game-1", FIRST.sequence)],
        ["game-1", "more"],
      ]);
      expect(heading()).toContain("COMPLETED");
      expect(scoreProps().cumulativeFrames).toEqual([FIRST, second, third]);
    });

    it("reads the status before the frames so a finished status never lacks its frames", async () => {
      await renderPage();
      const order: string[] = [];
      vi.mocked(getGame).mockImplementation(async () => {
        order.push("game");
        return { ...GAME, status: "RUNNING" };
      });
      vi.mocked(getFrames).mockImplementation(async () => {
        order.push("frames");
        return { frames: [] };
      });

      await advance(4000);

      expect(order).toEqual(["game", "frames"]);
    });
  });

  describe("long games", () => {
    it("loads far beyond five pages", async () => {
      vi.mocked(getGame).mockResolvedValue(GAME);
      let page = 0;
      vi.mocked(getFrames).mockImplementation(async () => {
        page += 1;
        return {
          frames: [seq(page, page === 12 ? FALL : SPRING, "BOARD_STATE", board(page === 12 ? FALL : SPRING))],
          nextCursor: page < 12 ? `c${page}` : undefined,
        };
      });

      await renderPage();

      expect(getFrames).toHaveBeenCalledTimes(12);
      expect(mapText()).toBe(FALL);
      expect(container.textContent).not.toContain("Frame limit reached");
    });

    it("says so when the frame limit cuts the game short", async () => {
      vi.mocked(getGame).mockResolvedValue(GAME);
      vi.mocked(frameLoader.loadFrames).mockImplementation(async (_gameId, options) => {
        const frames = [seq(1, SPRING, "BOARD_STATE", board(SPRING))];
        options?.onPage?.(frames);
        return { frames, truncated: true };
      });

      await renderPage();

      expect(container.textContent).toContain("Frame limit reached");
      expect(mapText()).toBe(SPRING);
    });
  });
});
